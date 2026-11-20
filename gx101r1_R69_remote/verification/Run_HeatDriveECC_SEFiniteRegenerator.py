"""Fixed-clock SE heat recovery with a separately integrated sealed glycol stock."""
import argparse
import copy
from pathlib import Path
from types import SimpleNamespace
import time
import traceback

import numpy as np

from HeatDriveECC_ProgrammedReservoir import CompiledCaloric
from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Reference_HeatDriveECC_CompensatedBS3 import compensated_add
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_PhaseDoseReference import DT, boundary, qualify
from Run_HeatDriveECC_SEColdHoldBridge import MeteredEvolution, MeteredKernel, TRACE_COLUMNS, WEIGHTS
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, verify_protected


ARMS = {'reference': [1, 2], 'charge_only': [2], 'charge_and_recover': [1, 2]}
CYCLES = 4
OBSERVATION_COLUMNS = (*TRACE_COLUMNS[:14], 'internal_store_transfer_cumulative_J', 'store_usable_energy_J',
                       'store_temperature_K')
ENERGY_TOL_J = 1e-8
STOCK_TOL_J = 1e-9


def sizing_basis(model, old, old_review, threshold):
    c, n, fluid = model.c, model.n, model.fluids['SE']
    mat = c['materials']['SE']
    original = old['arms']['clocked_control']['runs'][1]['cycle_evidence']
    windows = [r for r in old_review['windows']['clocked_control'] if r['step_s'] == .0005]
    if len(original) != 2 or [w['cycle'] for w in windows] != [1, 2]:
        raise ValueError('Require both independent fixed-clock C1/C2 sizing witnesses')
    heat, hot_limits, cold_nodes = [], [], []
    cold_goal = mat['T_As_K']+(mat['T_Ms_K']-mat['T_As_K'])*threshold
    for cycle, w in zip(original, windows, strict=True):
        first, cold = [cycle['stages'][i]['endpoint_phase_state'] for i in (0, 2)]
        want = np.maximum(first['SE_node_phase'], 1.-threshold)
        stress = compatibility(np.asarray(first['SMA_node_phase']), want, c['geometry'], c['materials'])['sigma_r_Pa']
        hot_screen = mat['T_As_K']+(mat['T_Ms_K']-mat['T_As_K'])*want+stress/mat['C_M_Pa_per_K']
        hot_limits.append(float(hot_screen.min()))
        phase = np.asarray(cold['SE_node_phase'])
        delta = np.maximum(phase-threshold, 0.)
        sensible = np.where(delta > 0., np.maximum(cold_goal-np.asarray(cold['SE_node_temperature_K']), 0.), 0.)
        per_node = model.capacities['SE']*sensible+(c['solid_mass_kg']['SE']/n)*mat['Delta_h_J_per_kg']*delta
        cold_nodes.append(float(per_node.max()))
        terms = w['phase_route']
        hot_need = sum(terms[k] for k in ('hot_sensible_rejection_at_frozen_SMA_and_target_phase_J',
                                         'hot_extra_forward_latent_J'))
        cold_need = sum(terms[k] for k in ('cold_sensible_input_at_zero_stress_J', 'cold_extra_reverse_latent_J'))
        if abs(cold_need-per_node.sum()) > 1e-10:
            raise ValueError('Storage sizing is not consistent with the independent cold solid-only budget')
        heat.append(dict(cycle=w['cycle'], hot_solid_J=hot_need, cold_solid_J=cold_need,
                         hottest_allowed_target_temperature_min_K=float(hot_screen.min()),
                         maximum_one_cold_node_solid_J=cold_nodes[-1]))
    design_J = max(max(row['hot_solid_J'], row['cold_solid_J']) for row in heat)
    ambient = c['ambient_K']
    upper_hot = min(hot_limits)
    high = (ambient+upper_hot)/2.
    width = c['kinetics']['drive_width_r_Pa']
    smoothing_K = width/mat['C_A_Pa_per_K']
    charge_approach, discharge_approach = upper_hot-high, ambient-cold_goal-smoothing_K
    if min(design_J, charge_approach, discharge_approach, max(cold_nodes)) <= 0.:
        raise ValueError('No positive passive temperature approach for the single preregistered design')
    h0, h1, h2 = fluid.enthalpy([ambient, high, ambient+smoothing_K])
    mass = design_J/(h1-h0)
    return dict(initial_temperature_K=ambient, upper_temperature_K=high, sealed_fluid_mass_kg=float(mass),
        sealed_reference_volume_m3=float(mass/fluid.rho), usable_capacity_J=design_J, initial_usable_energy_J=0.,
        smooth_capacity_band_J=float(mass*(h2-h0)), upper_hot_target_K=upper_hot,
        charge_conductance_total_W_K=design_J/(c['stage_durations_s'][0]*charge_approach),
        discharge_conductance_per_node_W_K=max(cold_nodes)/(c['stage_durations_s'][2]*discharge_approach),
        lower_discharge_design_approach_K=discharge_approach, charge_design_approach_K=charge_approach,
        discharge_drive_width_Pa=width, ambient_leak_W_K=0., thermal_property='SE glycol enthalpy table',
        sizing_source_cycles=heat)


class SealedStock:
    def __init__(self, model, design, threshold):
        self.c = model.c
        self.n = model.n
        self.fluid = model.fluids['SE']
        self.design, self.threshold = design, threshold
        self.cap = design['usable_capacity_J']
        self.band = design['smooth_capacity_band_J']
        self.h0 = float(self.fluid.enthalpy(design['initial_temperature_K']))
        if not 0. < self.band < self.cap:
            raise ValueError('Require a physically bounded positive thermal stock and a smaller switch band')

    def temperature(self, usable_J):
        return float(self.fluid.temperature(self.h0+usable_J/self.design['sealed_fluid_mass_kg']))

    def solid_rates(self, usable_J, solid_K, xa, xr, stage, arm):
        if not -STOCK_TOL_J <= usable_J <= self.cap+STOCK_TOL_J:
            raise ValueError('Storage coordinate left the preregistered domain; no reset or projection')
        if arm not in ARMS or stage not in (1, 2, 3, 4):
            raise ValueError('Unknown thermal contact or arm')
        if arm == 'reference' or stage in (2, 4) or (arm == 'charge_only' and stage == 3):
            return np.zeros(self.n), 0., 0.
        stock_K = self.temperature(usable_J)
        if stage == 1:
            space = min(1., max(0., self.cap-usable_J)/self.band)
            q = -(self.design['charge_conductance_total_W_K']/self.n)*space*np.maximum(solid_K-stock_K, 0.)
        else:
            credit = min(1., max(0., usable_J)/self.band)
            mat = self.c['materials']['SE']
            sr = compatibility(xa, xr, self.c['geometry'], self.c['materials'])['sigma_r_Pa']
            surface = mat['T_As_K']+(mat['T_Ms_K']-mat['T_As_K'])*xr
            drive = mat['C_A_Pa_per_K']*(solid_K-surface)-sr
            need = (xr > self.threshold)*np.clip(1.-drive/self.design['discharge_drive_width_Pa'], 0., 1.)
            q = self.design['discharge_conductance_per_node_W_K']*credit*need*np.maximum(stock_K-solid_K, 0.)
        entropy_W_K = float(np.dot(q, 1./solid_K-1./stock_K))
        return q, -float(q.sum()), entropy_W_K


class StockModel:
    """The additional inventory is not part of the already qualified 150-state DLL ABI."""
    def __init__(self, base):
        self.base = base
        self.slices, self.c, self.capacities = base.slices, base.c, base.capacities

    def initial_state(self):
        return np.r_[self.base.initial_state(), 0.]

    def balance(self, y, initial):
        result = self.base.balance(y[:-1], initial[:-1])
        result['net_energy_residual_J'] += float(y[-1]-initial[-1])
        return result

    def unpack(self, y):
        return self.base.unpack(y[:-1])

    def evaluate(self, y, stage):
        return self.base.evaluate(y[:-1], stage)


class StockKernel(MeteredKernel):
    def __init__(self, evaluator, model, steps, cp, stock, arm):
        super().__init__(evaluator, model, steps, cp, bridge=None)
        self.stock, self.arm = stock, arm
        self.xa, self.xr = model.slices['phase_a'], model.slices['phase_r']
        self.capacity = model.capacities['SE']
        self.node_rates = np.empty((steps, 3, model.n))

    def evaluate(self, y, stage, rate):
        base = y[:-1]
        d = super().evaluate(base, stage, rate)
        q, s, entropy = self.stock.solid_rates(y[-1], 303.15+base[self.solid]/self.capacity,
                                               base[self.xa], base[self.xr], stage, self.arm)
        i, j = divmod(self.count-1, 3)
        self.node_rates[i, j] = q
        self.rates[i, j, 4:] = abs(s), entropy
        d[self.solid] += q
        return np.r_[d, s]


class StockEvolution(MeteredEvolution):
    def __init__(self, model, kernel, steps, threshold, spec):
        super().__init__(model, kernel, steps, threshold, spec)
        self.nodes = np.zeros(kernel.stock.n)
        self.node_remainder = np.zeros_like(self.nodes)
        self.max_range = [float(self.y[-1])]*2

    def advance(self, stage, flow):
        super().advance(stage, flow)
        u = float(self.y[-1])
        if not -STOCK_TOL_J <= u <= self.kernel.stock.cap+STOCK_TOL_J:
            raise ValueError('An accepted storage state is outside its energy domain')
        self.max_range = [min(u, self.max_range[0]), max(u, self.max_range[1])]
        inc = DT/self.subdivisions*np.einsum('sir,i->r', self.kernel.node_rates, WEIGHTS)
        self.nodes, self.node_remainder = compensated_add(self.nodes, inc, self.node_remainder)

    def observe(self, stage, flow, dose, edge=False):
        count = len(self.observations)
        super().observe(stage, flow, dose, edge)
        if len(self.observations) != count:
            self.observations[-1].extend([self.y[-1], self.kernel.stock.temperature(self.y[-1])])

    def marker(self):
        return self.snapshot(), float(self.y[-1]), self.nodes.copy()

    def report_energy(self, mark):
        mark_chex, old_U, old_node = mark
        external = self.ledger_since(mark_chex)
        external.pop('bridge_absolute_transfer_J')
        internal_entropy = external.pop('bridge_entropy_J_K')
        node_gain = self.nodes-old_node
        in_J, out_J = -float(node_gain.clip(max=0.).sum()), float(node_gain.clip(min=0.).sum())
        # At a stage sign is unique; for a full cycle same-node transfers can cancel.
        u = float(self.y[-1])
        residual = u-old_U+float(node_gain.sum())
        if abs(residual) > ENERGY_TOL_J or internal_entropy < -1e-12:
            raise ValueError('SE stock debit/credit is not equal and opposite to the solid faces')
        return external, dict(start_usable_J=old_U, final_usable_J=u, net_change_J=u-old_U,
            final_temperature_K=self.kernel.stock.temperature(u), source_sink_residual_J=residual,
            net_heat_into_SE_each_cell_J=node_gain.tolist(), net_outgoing_solid_heat_J=in_J,
            net_incoming_solid_heat_J=out_J, thermal_contact_entropy_J_K=internal_entropy)


def run_fixed(model, evaluator, design, steps, cp, threshold, protocol, profiles, arm):
    k = StockKernel(evaluator, model, steps, cp, SealedStock(model, design, threshold), arm)
    state = StockEvolution(StockModel(model), k, steps, threshold, protocol)
    cycles = []
    for cycle in range(1, CYCLES+1):
        state.cycle = cycle
        entry = state.marker()
        stages = []
        for stage in (1, 2, 3, 4):
            start = state.marker()
            v = state.stage_run(stage, profiles.get(stage), live=False)
            v['cold_boundary_ledger'], v['stock'] = state.report_energy(start)
            q_in, q_out = (v['stock'][k] for k in ('net_outgoing_solid_heat_J', 'net_incoming_solid_heat_J'))
            if ((q_in > ENERGY_TOL_J and (stage != 1 or arm == 'reference'))
                    or (q_out > ENERGY_TOL_J and (stage != 3 or arm != 'charge_and_recover'))
                    or (stage in (2, 4) and not v['dose_complete'])):
                raise ValueError('Observed heat moved outside its isolated stage or a useful dose failed')
            stages.append(v)
        boundary_review, stock = state.report_energy(entry)
        stock.update(charged_J=stages[0]['stock']['net_outgoing_solid_heat_J'],
                     recovered_J=stages[2]['stock']['net_incoming_solid_heat_J'])
        if abs(stock['net_change_J']-stock['charged_J']+stock['recovered_J']) > ENERGY_TOL_J:
            raise ValueError('The cycle stock did not conserve charge minus recovered heat')
        phase = all(s['phase_ready'] for s in stages[::2]) and all(
            s['maximum_phase_residual_during_blow'] <= threshold for s in stages[1::2])
        cycles.append(dict(cycle=cycle, stages=stages, jointly_phase_and_dose_ready=phase,
                           cold_boundary_ledger=boundary_review, stock=stock))
    return dict(thermal_subdivisions=steps, cycle_evidence=cycles, numerical=state.maxima,
                actual_store_energy_range_J=state.max_range), np.asarray(state.observations)


def fixed_comparison(arms, old):
    baseline, changed = (arms[k] for k in ('reference', 'charge_and_recover'))
    for steps, both in enumerate(baseline):
        history = old['arms']['clocked_control']['runs'][steps]['cycle_evidence']
        for v, h in zip(both['cycle_evidence'][:2], history, strict=True):
            previous = {k: a for k, a in h['cold_boundary_ledger'].items() if not k.startswith('bridge_')}
            if v['cold_boundary_ledger'] != previous:
                raise ValueError('The isolated stock changed the historical reference cold budget')
            for j in (0, 2):
                if v['stages'][j]['endpoint_phase_state'] != h['stages'][j]['endpoint_phase_state']:
                    raise ValueError('The inactive new stock changed the actual pilot endpoint fields')
    outcomes = []
    for i in range(CYCLES):
        pairs = [r['cycle_evidence'][i] for r in (*baseline, *changed)]
        p3 = dict(reference=pairs[1]['stages'][2]['worst_node_phase_residual_at_end'],
                  recovered=pairs[3]['stages'][2]['worst_node_phase_residual_at_end'])
        p1 = dict(reference=pairs[1]['stages'][0]['worst_node_phase_residual_at_end'],
                  recovered=pairs[3]['stages'][0]['worst_node_phase_residual_at_end'])
        metrics = {}
        for key in ('external_reservoir_heat_into_machine_J', 'cold_blow_advective_enthalpy_gain_J',
                    'Eq10_full_window_mean_W'):
            b0, b1, s0, s1 = [p['cold_boundary_ledger'][key] for p in pairs]
            delta = s1-b1
            uncertainty = abs(b1-b0)+abs(s1-s0)
            metrics[key] = dict(reference_fine=b1, recovered_fine=s1, difference_fine=delta,
                two_arm_sum_absolute_refinement=uncertainty,
                trend='increase' if delta>uncertainty else 'decrease' if delta < -uncertainty else 'unresolved')
        outcomes.append(dict(cycle=i+1, hot_hold_residual=p1, cold_hold_residual=p3, duty=metrics,
            fine_regenerator_stock=pairs[3]['stock'], jointly_ready_at_both_resolutions=all(
                p['jointly_phase_and_dose_ready'] for p in pairs[2:])))
    return outcomes


def main(a):
    spec_ref = info(a.plan, a.plan_sha256)
    spec = record(spec_ref)
    if (spec['schema'] != 'ecc_SE_finite_regenerator_v1' or spec['arms'] != ARMS or spec['cycles'] != CYCLES
            or spec['initial_usable_energy_J'] != 0. or spec['ambient_leak_W_K'] != 0.
            or spec['pressure_or_native_qualification_claims']):
        raise ValueError('Require the bounded sealed-stock plan, no practice preload')
    review_ref = dict(spec['bridge_readback'], path=str(REPO/spec['bridge_readback']['path']))
    old, review = record(spec['bridge_execution']), record(review_ref)
    old_plan = record(old['plan'])
    p = old_plan['pilot_plan']
    protocol, _, dll, keep, cold, profiles, limit, contact = boundary(SimpleNamespace(
        plan=REPO/p['path'], plan_sha256=p['sha256']))
    if (review['execution']['sha256'] != spec['bridge_execution']['sha256'] or not old['collection_complete']
            or old['mainline_recovery_allowed'] or old['unresolved_event_arms'] or review['production_restore_allowed']):
        raise ValueError('The complete previous bridge is a sizing witness, not a resume source')
    for r in (spec_ref, spec['bridge_execution'], review_ref, old['plan']):
        keep[r['path']] = r['sha256']
    contract = copy.deepcopy(cold)
    contract['active_thermal_gate_G_W_K']['SMA'] = contact['native_contact']
    model = reconstruct(contract)
    evaluator = CompiledCaloric(model, dll['path'])
    identity = qualify(model, evaluator, profiles)
    design = sizing_basis(model, old, review, limit)
    cp = old['cp_reference_J_kgK']
    producer = commit()
    sources = [info(Path(__file__)), *old['sources'], info(Path(__file__).with_name(
        'Reference_HeatDriveECC_CaloricCoupling.py'))]
    for r in sources:
        check_producer(Path(r['path']).name, producer, r['sha256'])
    a.output.mkdir()
    t0 = time.perf_counter()
    out = dict(schema='ecc_SE_finite_regenerator_execution_v1', producer=producer, sources=sources,
        plan=spec_ref, design=design, rhs_base_identity=identity, results={}, completed=False,
        fixed_cold_K=cold['cold_reservoir_K'], specific_heat_reference_J_kgK=cp, SE_solid_mass_kg=cold['solid_mass_kg']['SE'],
        recovered_original_state=False, no_native_pressure_or_pump_solved=True,
        production_recovery_allowed=False, Table4_eligible=False, source_profiles={str(k): p[1] for k, p in profiles.items()})
    traces = {}
    try:
        for arm, steps in ARMS.items():
            out['results'][arm] = []
            for sub in steps:
                run, trace = run_fixed(model, evaluator, design, sub, cp, limit, protocol, profiles, arm)
                out['results'][arm].append(run)
                traces[f'{arm}_{sub}'] = trace
        compare = fixed_comparison(out['results'], old)
        raw = a.output/'bounded_observations.npz'
        with raw.open('xb') as stream:
            np.savez_compressed(stream, **traces)
        out.update(completed=True, prior_two_fixed_reference_cycles_bit_exact=True, bounded_observation=info(raw),
            observation_columns=OBSERVATION_COLUMNS, same_window_comparison=compare, elapsed_s=time.perf_counter()-t0,
            warm_C3_C4_jointly_ready_and_no_resolved_duty_loss=all(
                r['jointly_ready_at_both_resolutions'] and all(
                    r['duty'][k]['trend']=='increase' for k in ('external_reservoir_heat_into_machine_J',
                                                               'cold_blow_advective_enthalpy_gain_J'))
                for r in compare[2:]), operating_point_saved=False, full_step_history_retained=False)
        verify_protected(keep)
        answer = a.output/'finite_regenerator_execution.json'
        write(answer, out)
        print('FINITE_REGENERATOR_EXECUTION_SHA256='+info(answer)['sha256'])
    except Exception:
        out['failure'] = traceback.format_exc()
        write(a.output/'FAILED_DO_NOT_RESUME.json', out)
        raise


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, required=True)
    cli.add_argument('--plan-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
