"""Advance the same physical state with an explicit time-dependent cold source."""
from dataclasses import asdict
import time

import numpy as np

from HeatDriveECC_CaloricCheckpoint import validate_state
from HeatDriveECC_CaloricCycleObservation import CycleObserver, metric_integrals
from HeatDriveECC_CaloricPeriodicity import observed_cycle
from Reference_HeatDriveECC_CompensatedBS3 import CompensatedBS3
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Run_HeatDriveECC_CaloricBoundaryPoint import saved_budget


BUDGET_KEYS = ('net_energy_residual_J', 'SE_mass_residual_kg', 'mechanical_exchange_residual_J',
    'force_residual_N', 'displacement_residual_m', 'instantaneous_mechanical_residual_W')


def independently_initialized(model):
    atol = np.full(model.size, 1e-10)
    for name in ('phase_a', 'phase_r'): atol[model.slices[name]] = 1e-11
    atol[model.slices['buffer_mass_change']] = 1e-13
    return dict(completed_cycles=0, time_s=0., state=model.initial_state(), summation_remainder=np.zeros(model.size),
        accepted_steps=0, RHS_evaluations=0, maximum_online_numerical_residuals=dict.fromkeys(BUDGET_KEYS, 0.),
        phase_range_all_accepted_steps=[0., 1.], numerical_policy=dict(rtol=1e-8, max_step_s=.005, atol_by_coordinate=atol.tolist()))


class InterpolatedPhaseError(ValueError):
    def __init__(self, evidence):
        super().__init__('The sampled BS3 interpolant left the original phase interval')
        self.evidence = evidence


def observation_step(solver, sample, phase, shorten_on_violation):
    candidate = sample is not None and sample-solver.t <= solver.max_step
    if candidate:
        # The proposed step is not yet published to any observer or checkpoint.
        fields = ('t', 'y', 't_old', 'y_old', 'f', 'h_abs', 'h_previous', 'compensation', 'status')
        before = {name: getattr(solver, name) for name in fields}
    message = solver.step()
    if solver.status == 'failed': raise RuntimeError(str(message))
    dense = solver.dense_output()
    if not candidate or not sample < solver.t: return dense, None
    phase_values = dense(sample)[phase]
    index = int(np.argmax(np.maximum(-phase_values, phase_values-1.)))
    value = float(phase_values[index])
    if -1e-10 <= value <= 1+1e-10: return dense, None
    event = dict(sample_s=float(sample), attempted_left_s=before['t'], attempted_right_s=solver.t,
        zero_based_combined_phase_index=index, interpolated_phase=value,
        attempted_left_phase=float(before['y'][phase][index]), attempted_right_phase=float(solver.y[phase][index]),
        attempted_stage_rates_per_s=solver.K[:, phase][:, index].tolist())
    if not shorten_on_violation: raise InterpolatedPhaseError(event)
    for name, prior in before.items(): setattr(solver, name, prior)
    stage_end = solver.t_bound; solver.t_bound = sample
    try:
        message = solver.step()
    finally:
        solver.t_bound = stage_end
    if solver.status == 'failed': raise RuntimeError(str(message))
    if solver.status == 'finished' and solver.t < stage_end: solver.status = 'running'
    if not before['t'] < solver.t <= sample:
        raise ValueError('Shortened BS3 proposal did not advance to or toward its actual observation bound')
    event.update(shortened_accepted_right_s=solver.t, actual_sample_state_landed=bool(solver.t == sample),
        no_interpolated_state_published=True, retained_RHS_count_includes_abandoned_proposal=True)
    return solver.dense_output(), event


class AcceptedBudgets:
    def __init__(self, model, resume, program):
        self.s = s = model.slices
        self.cold = model.initial_state(); self.cold_energy = independent_energy(model, self.cold)
        self.weights = np.zeros(model.size)
        for name in (*model.components, 'solid_a', 'solid_r', 'buffer_H', 'bus_E', 'water_chambers'):
            self.weights[s[name]] = 1.
        for material, phase in (('SMA', 'phase_a'), ('SE', 'phase_r')):
            self.weights[s[phase]] = -model.c['solid_mass_kg'][material]*model.c['materials'][material]['Delta_h_J_per_kg']/model.n
        self.weights[s['ledgers'].start:s['ledgers'].start+3] = -1.
        self.weights[s['cold_reservoir_heat']] = -1.
        self.peak = resume['maximum_online_numerical_residuals'].copy()
        self.phase = resume['phase_range_all_accepted_steps'].copy()
        self.program = program
        self.bus_index = s['bus_E'].start+2
        self.max_program_error = 0.

    def observe(self, clock, y, diagnostics):
        s = self.s; ledgers = y[s['ledgers']]
        energy = float(np.dot(self.weights, y-self.cold))
        mass = float(y[s['buffer_mass_change']].sum())
        measured = (energy, mass, ledgers[5]+ledgers[6], *diagnostics[:3])
        if abs(energy) > 1e-8 or abs(mass) > 1e-15 or not np.isfinite(measured).all():
            raise ValueError('Original accepted numerical energy/mass budgets failed')
        for k, v in zip(BUDGET_KEYS, measured): self.peak[k] = max(self.peak[k], abs(float(v)))
        self.phase[0] = min(self.phase[0], float(diagnostics[3])); self.phase[1] = max(self.phase[1], float(diagnostics[4]))
        expected = self.program.C_J_K*(self.program.temperature(clock)-303.15)
        error = abs(float(y[self.bus_index])-expected)
        if error > 1e-8:
            raise ValueError('The integrated cold inventory did not follow the analytic program; no reset applied')
        self.max_program_error = max(self.max_program_error, error)


def programmed_cycle(model, kernel, program, resume, cp, *, shorten_on_violation=True):
    """One actual cycle with BS3 settings and remainders unchanged; no state projection."""
    if resume['completed_cycles'] == 0:
        declared = independently_initialized(model)
        for key in declared:
            if key in ('state', 'summation_remainder'):
                np.testing.assert_array_equal(resume[key], declared[key])
            elif resume[key] != declared[key]:
                raise ValueError('Invalid independent initialization: '+key)
    else:
        validate_state(model, resume)
    c, s = model.c, model.slices
    if program.C_J_K != model.bus_capacity[2]: raise ValueError('Cold heat capacity changed')
    start = float(resume['time_s']); duration = sum(c['stage_durations_s'])
    y = resume['state'].copy(); remainder = resume['summation_remainder'].copy()
    inherited_bits = np.array_equal(y, resume['state']) and np.array_equal(remainder, resume['summation_remainder'])
    if not inherited_bits: raise ValueError('The source checkpoint changed at program entry')
    control = resume['numerical_policy']; elapsed = time.perf_counter()
    budget = AcceptedBudgets(model, resume, program)
    # Check the inherited accepted physical point, not a newly assigned bus temperature.
    kernel.evaluate(y, 4, program.rate(start)); budget.observe(start, y, kernel.audit)
    observer = CycleObserver(model, start); clocks = [start]; rows = [y.copy()]; stages = [4 if start else 1]
    accepted, evaluations = resume['accepted_steps'], resume['RHS_evaluations']
    stage_continuity = []; phase = slice(s['phase_a'].start, s['phase_r'].stop); shortened = []
    for stage, span in enumerate(c['stage_durations_s'], 1):
        end = start+span; source = y.copy(); source_low = remainder.copy()
        solver = CompensatedBS3(lambda t, value: kernel.evaluate(value, stage, program.rate(t)),
            start, y, end, max_step=control['max_step_s'], rtol=control['rtol'], atol=control['atol_by_coordinate'], compensation=remainder)
        continuous = np.array_equal(solver.y, source) and np.array_equal(solver.compensation, source_low)
        if not continuous: raise ValueError('Stage restart altered the accepted coordinates or compensation')
        stage_continuity.append(continuous)
        samples = start+.05*np.arange(1, int(round(span/.05)))
        sample = 0
        while solver.status == 'running':
            left = solver.t; requested_sample = samples[sample] if sample < len(samples) else None
            try:
                dense, event = observation_step(solver, requested_sample, phase, shorten_on_violation)
            except InterpolatedPhaseError as error:
                error.evidence.update(cycle=resume['completed_cycles']+1, stage=stage)
                raise
            if event is not None: shortened.append(dict(stage=stage, **event))
            # BS3 ends on its accepted candidate RHS (the cached diagnostic is for that same state).
            budget.observe(solver.t, solver.y, kernel.audit)
            observer.observe(stage, left, solver.t, dense)
            accepted += 1
            while sample < len(samples) and samples[sample] <= solver.t:
                value = solver.y.copy() if samples[sample] == solver.t else dense(samples[sample])
                model.unpack(value)
                clocks.append(samples[sample]); rows.append(value); stages.append(stage)
                sample += 1
        if solver.t != end or sample != len(samples): raise ValueError('Missing stage endpoint or actual observation')
        evaluations += solver.nfev+solver.initial_control_nfev
        y = solver.y.copy(); remainder = solver.compensation.copy()
        clocks.append(end); rows.append(y.copy()); stages.append(stage); start = end
    terminal = dict(completed_cycles=resume['completed_cycles']+1, time_s=start, state=y,
        summation_remainder=remainder, accepted_steps=accepted, RHS_evaluations=evaluations,
        maximum_online_numerical_residuals=budget.peak, phase_range_all_accepted_steps=budget.phase, numerical_policy=control)
    validate_state(model, terminal)
    data = dict(time_s=np.asarray(clocks), diagnostic_coordinates_NOT_OP=np.asarray(rows), completed_stage=np.asarray(stages))
    grid = observed_cycle(model, data['time_s'], data['diagnostic_coordinates_NOT_OP'], start)
    trace = observer.finish(duration)
    gauss5 = metric_integrals(model, trace, cp, 5)
    result = dict(cycle=terminal['completed_cycles'], time_s=start, actual_start_time_s=float(resume['time_s']),
        local_accepted_steps=accepted-resume['accepted_steps'], local_RHS_calls=evaluations-resume['RHS_evaluations'],
        initial_physical_and_low_parts_preserved=inherited_bits, all_stage_state_and_low_parts_continuous=all(stage_continuity),
        shortened_observation_step_count=len(shortened), first_shortened_observation_step=shortened[0] if shortened else None,
        cold_program=asdict(program), max_accepted_cold_program_error_J=budget.max_program_error,
        independent_saved_budget=saved_budget(model, grid, budget.cold_energy),
        original_numerical_residuals=budget.peak.copy(),
        integrated_metrics_Gauss3=metric_integrals(model, trace, cp, 3).tolist(), integrated_metrics_Gauss5=gauss5.tolist(),
        cold_bus_energy_change_J=float(y[s['bus_E']][2]-resume['state'][s['bus_E']][2]),
        signed_external_cold_program_heat_J=float((y-resume['state'])[s['cold_reservoir_heat']][0]),
        wall_seconds=time.perf_counter()-elapsed)
    return terminal, data, trace, result


def cold_endpoint(model, program, first, last, start, stop, caloric_advective_J):
    s, c = model.slices, model.c
    delta = last-first
    reaction = float(delta[s['cold_reservoir_heat']][0]); sensor = float(delta[s['ledgers']][7])
    leak = float(c['chex_leak_UA_W_K']*(c['ambient_K']*(stop-start)-program.temperature_integral(start, stop)))
    storage = float(delta[s['chex']].sum()); bus = float(delta[s['bus_E']][2])
    advective = reaction+sensor+leak-storage-bus
    return dict(external_cold_program_heat_J=reaction, sensor_link_heat_J=sensor, declared_leak_J=leak,
        CHEX_fluid_storage_change_J=storage, cold_bus_storage_change_J=bus,
        endpoint_derived_advective_J=advective, metric_advective_J=float(caloric_advective_J),
        metric_minus_endpoint_advective_J=float(caloric_advective_J-advective),
        SHEX_net_heat_J=float(delta[s['ledgers']][0]), pump_electricity_or_full_system_COP_qualified=False)
