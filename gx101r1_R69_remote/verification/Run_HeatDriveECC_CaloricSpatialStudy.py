"""Cold-start grid/flux discrimination at one fixed Tc, not a production run."""
import argparse
import copy
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, read_checkpoint, write_checkpoint
from HeatDriveECC_CaloricCycleObservation import phase_difference
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric, ReservoirProgram, SUPPORTED_GRIDS
from Prepare_HeatDriveECC_CaloricBoundaryPoint import cold_role
from Reference_HeatDriveECC_ConservativeTransport import advective_faces
from Review_HeatDriveECC_CurrentCaloric import temperatures
from Run_HeatDriveECC_CaloricBoundaryPoint import thermal_pair_pass
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write
from Run_HeatDriveECC_ProgrammedCycle import independently_initialized, programmed_cycle
from Run_HeatDriveECC_ReservoirBracket import (C101, ROOT, EXTRA_SOURCES, aggregate,
    mass_clock_comparison, saved_profile, verified)


PLAN = Path(__file__).with_name('caloric_spatial_plan_20261118.json')
RECOVERY = Path(__file__).with_name('caloric_spatial_recovery_20261118.json')
C186 = ROOT/'outputs_storage_audit/programmed_reservoir_20261118/C186_thermal_near_zero_freeze.json'
RHS_NAMES = ('rhs_energy_W', 'rhs_phase_per_s', 'rhs_mass_kg_s')


def spatial_contract(base, cells, order, tc):
    if (base['nodes'] != 21 or base['advection_order'] != 1 or cells not in SUPPORTED_GRIDS
            or order not in (1, 2) or base['cold_boundary_mode'] != 'fixed_reservoir_temperature'):
        raise ValueError('Require the registered fixed-Tc cold reference and a registered grid/flux pair')
    c = copy.deepcopy(base)
    c.update(nodes=cells, advection_order=order, cold_reservoir_K=tc)
    init = c['initial']
    def uniform(items):
        if len(items) != 21 or any(value != items[0] for value in items):
            raise ValueError('Only uniform declared cold initial fields may be remeshed')
        return [items[0]]*cells
    init['fluid_T_K']['bed_a'] = uniform(init['fluid_T_K']['bed_a'])
    uniform(init['fluid_T_K']['bed_r'])
    init['fluid_T_K']['bed_r'] = [tc]*cells
    init['fluid_T_K']['chex'] = [tc]
    init['buffer_T_K'][2] = tc
    init['bus_T_K'][2:4] = [tc, tc]
    for name in ('solid_a_T_K', 'solid_r_T_K', 'phase_a', 'phase_r'):
        init[name] = uniform(init[name])
    for group, material in (('bed_a', 'SMA'), ('bed_r', 'SE')):
        c['fluid_components'][group]['nodes'] = cells
        c['active_thermal_gate_G_W_K'][material] *= 21/cells
    mapping = []
    for row in c['native_storage_mapping']:
        group, cell = row['reference_group'], row['reference_cell']
        if cells != 21 and group in ('bed_a', 'bed_r', 'solid_a', 'solid_r'):
            if cell != 0:
                continue
            values = init['fluid_T_K'][group] if group.startswith('bed_') else init[group+'_T_K']
            for i, t in enumerate(values):
                mapping.append(dict(reference_group=group, reference_cell=i, temperature_target_K=t,
                    coordinate_id=f'diagnostic/{group}/{i}', native_equivalence_claimed=False))
        else:
            if cold_role(group, cell): row['temperature_target_K'] = tc
            mapping.append(row)
    c['native_storage_mapping'] = mapping
    c['spatial_diagnostic'] = dict(cold_start=True, warm_mapping_allowed=False,
        bed_fluid_inventory_scheme='donor_cell' if order == 1 else 'MC_limited_enthalpy_faces',
        accessory_inventory_scheme='one_cell_mixed', per_cell_gate_scaled_from_cells=21,
        native_storage_coordinate_equivalence_claimed=False)
    model = reconstruct(c)
    initial_t = temperatures(model, model.unpack(model.initial_state()))
    if len(initial_t) != 4*cells+13 or np.max(abs(initial_t-[r['temperature_target_K'] for r in mapping])) > 1e-10:
        raise ValueError('Cold temperature coordinate contract mismatch')
    return c


class PythonEvaluator:
    def __init__(self, model):
        self.model = model

    def evaluate(self, y, stage, rate):
        if rate != 0.: raise ValueError('This comparison is at fixed Tc')
        d, p, mech = self.model.evaluate(y, stage)
        power = d[self.model.slices['ledgers']][5:7].sum()
        self.audit = np.asarray([mech['force_residual_N'], mech['displacement_residual_m'], power,
            min(p['xa'].min(), p['xr'].min()), max(p['xa'].max(), p['xr'].max())])
        return d


def manufactured_state(model):
    """Exercise both slopes, limiter activations and reversals in the valid domain."""
    x = (np.arange(model.n)+.5)/model.n
    wave = np.sin(8*np.pi*x)+.4*np.where(x < .5, 1., -1.)
    s = model.slices; y = model.initial_state()
    for suffix, material in (('a', 'SMA'), ('r', 'SE')):
        g = 'bed_'+suffix
        y[s[g]] = model.masses[g]*model.fluids[material].enthalpy(306+14*x+4*wave)
        y[s['solid_'+suffix]] = model.capacities[material]*(3+25*x-2*wave)
        y[s['phase_'+suffix]] = .08+.84*x
    return y


def cold_face_residual(model, y, derivative, stage):
    p, s, c = model.unpack(y), model.slices, model.c
    mr = c['mass_flow_kg_s']['SE']
    inlet = p['buffer_h'][1]
    face = advective_faces(p['h']['bed_r'], mr, inlet, inlet, order=c['advection_order'], limiter='MC')[-1]
    want = mr*p['h']['chex'][0]-face if stage == 4 else 0.
    leak = c['chex_leak_UA_W_K']*(c['ambient_K']-p['bus_T'][2])
    got = (derivative[s['cold_reservoir_heat']][0]+derivative[s['ledgers']][7]+leak
        -derivative[s['chex']][0]-derivative[s['bus_E']][2])
    return float(got-want)


def rhs_errors(model, first, second):
    s = model.slices; d = abs(first-second)
    phase = slice(s['phase_a'].start, s['phase_r'].stop)
    mass = s['buffer_mass_change']
    energy = np.r_[d[:phase.start], d[phase.stop:mass.start], d[mass.stop:]]
    return dict(zip(RHS_NAMES, map(float, (energy.max(), d[phase].max(), d[mass].max()))))


def require_budgets(actual, limits):
    if any(not np.isfinite(v) or v > limits[k] for k, v in actual.items()):
        raise ValueError('Qualified numerical comparison failed: '+str(actual))


def preflight(plan, base, models, dll, freeze):
    old = Path(plan['historical_dll']); raw = Path(plan['C186_runtime_observation'])
    if sha256(old) != freeze['exact_DLL_sha256'] or sha256(raw) != freeze['fixed_hold_programmes']['C186']['raw_sha256']:
        raise ValueError('Historical evidence changed; no legacy parity claim')
    legacy = reconstruct(base)
    a, b = (CompiledCaloric(legacy, path) for path in (old, dll))
    with np.load(raw, allow_pickle=False) as data:
        grid = observed_cycle(legacy, data['time_s'], data['diagnostic_coordinates_NOT_OP'], 1860.)
    peak = dict.fromkeys(RHS_NAMES, 0.)
    for y in grid:
        for stage in (1, 2, 3, 4):
            for k, v in rhs_errors(legacy, a.evaluate(y, stage, 0.), b.evaluate(y, stage, 0.)).items():
                peak[k] = max(peak[k], v)
    require_budgets(peak, plan['qualification'])
    arms = {}
    for name, model in models.items():
        kernel, ref = CompiledCaloric(model, dll), PythonEvaluator(model)
        peak_ref = dict.fromkeys((*RHS_NAMES, 'cold_face_CV_W'), 0.)
        for y in (model.initial_state(), manufactured_state(model)):
            for stage in (1, 2, 3, 4):
                got = kernel.evaluate(y, stage, 0.)
                errors = rhs_errors(model, ref.evaluate(y, stage, 0.), got)
                errors['cold_face_CV_W'] = abs(cold_face_residual(model, y, got, stage))
                for k, v in errors.items(): peak_ref[k] = max(peak_ref[k], v)
        require_budgets(peak_ref, plan['qualification']); arms[name] = peak_ref
    return dict(legacy_C186_rhs_pairs=len(grid)*4, legacy_max_errors=peak,
        C186_observation_read_only=True, independent_8_rhs_checks_per_arm=arms)


def certify_reference(output, model, program, state, compiled, trace, row, plan, reference_factory=PythonEvaluator):
    _, raw, ref_trace, ref = programmed_cycle(model, reference_factory(model), program, state, plan['nominal_SE_cp_J_kgK'])
    def grid(data):
        return observed_cycle(model, data['time_s'], data['diagnostic_coordinates_NOT_OP'], 10.)
    delta = observed_drift(model, grid(raw), grid(compiled))
    phase = phase_difference(ref_trace, trace, count=2*model.n)
    mass = mass_clock_comparison(model, state, raw, compiled)
    metrics = (np.array(row['integrated_metrics_Gauss5'])-ref['integrated_metrics_Gauss5'])/10.
    errors = dict(cycle_temperature_K=delta['same_phase_temperature_max_K'],
        cycle_continuous_phase=phase['max_phase_difference'], cycle_mean_each_metric_absolute=float(abs(metrics).max()))
    recorded = dict(errors=errors, sampled=delta, continuous_phase=phase, mass_clock=mass,
        metric_differences=metrics.tolist(), Python_wall_s=ref['wall_seconds'], compiled_wall_s=row['wall_seconds'],
        Python_rhs_evaluations=ref['local_RHS_calls'], compiled_rhs_evaluations=row['local_RHS_calls'],
        reference_observation=saved_profile(output, 'independent_Python_C1_NOT_OP.npz', raw),
        compiled_observation=saved_profile(output, 'compiled_C1_NOT_OP.npz', compiled))
    write(output/'independent_C1_comparison.json', recorded)
    require_budgets(errors, plan['qualification'])
    if max(*mass['own_actual_clock_mass_max_error_kg'], mass['pair_residual_after_accounting_for_clock_kg']) > 1e-15:
        raise ValueError('Finest-grid C1 original per-clock mass parity failed')
    return recorded


def signed_mass_error(model, data, start, prior):
    phase_a, blow_a, phase_r, blow_r = model.c['stage_durations_s']
    flow = model.c['mass_flow_kg_s']['SE']; s = model.slices['buffer_mass_change']
    t = data['time_s']-start
    shift = flow*(np.clip(t-phase_a, 0., blow_a)-np.clip(t-phase_a-blow_a-phase_r, 0., blow_r))
    expected = prior[s]+shift[:, None]*[1., -1.]
    return float(np.max(abs(data['diagnostic_coordinates_NOT_OP'][:, s]-expected)))


def verify_arm_history(rows, count, period):
    if len(rows) != count or any(row['cycle'] != i or row['time_s'] != i*period
            or row['actual_start_time_s'] != (i-1)*period
            or not row['all_stage_state_and_low_parts_continuous']
            or not row['independent_saved_budget']['saved_phase_bounds_pass']
            or row['actual_signed_buffer_mass_max_error_kg'] > 1e-15 for i, row in enumerate(rows, 1)):
        raise ValueError('Original complete-cycle journal is incomplete or failed a numerical budget')


def load_interrupted_spatial(models, plan, plan_sha, build_sha, provenance):
    seal = read(RECOVERY); root = Path(seal['source'])
    pre = verified(root/'preflight.json', seal['preflight_sha256'])
    obsolete = {Path(__file__).name, RECOVERY.name}
    if (pre['execution_commit'] != seal['source_commit'] or pre['runtime'] != provenance['runtime']
            or pre['plan_sha256'] != plan_sha or pre['build_sha256'] != build_sha
            or any(pre['source_sha256'].get(k) != v for k, v in provenance['source_sha256'].items() if k not in obsolete)
            or (root/'spatial_execution.json').exists() or list(root.glob('FAILED*.json'))):
        raise ValueError('Recovery requires the same successful preflight, exact physical/numerical code and interrupted source')
    completed, restart, record = {}, {}, {}
    for label in ('completed_arm', 'recover_arm'):
        spec = seal[label]; name = spec['name']; path = root/name; model = models[name]
        ident = verified(path/'arm_contract.json', spec['contract_sha256'])
        if (ident['source_sha256'] != pre['source_sha256'] or ident['execution_commit'] != pre['execution_commit']
                or ident['compiled_build_sha256'] != build_sha or ident['plan_sha256'] != plan_sha
                or not ident['fresh_C0_no_warm_state_import'] or ident['production_recovery_allowed']
                or verified(path/'cold_contract.json', ident['cold_contract_sha256']) != model.c
                or list(path.glob('FAILED*.json')) or list(path.glob('REJECTED*.json')) or list(path.glob('*.pending'))):
            raise ValueError('Wrong arm identity, failure disposition or pending publication')
        journal = path/'cycles.jsonl'
        if sha256(journal) != spec['journal_sha256']: raise ValueError('Arm journal hash changed')
        rows = [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines()]
        verify_arm_history(rows, spec['cycles'], sum(model.c['stage_durations_s']))
        cp = rows[-1]['latest_checkpoint']; expected_path = path/'latest_cycle_checkpoint.npz'
        if Path(cp['path']).resolve() != expected_path.resolve() or cp['sha256'] != spec['checkpoint_sha256']:
            raise ValueError('Journal and approved checkpoint identity differ')
        state, metadata = read_checkpoint(expected_path, model, spec['contract_sha256'], cp['sha256'])
        if (state['completed_cycles'] != spec['cycles'] or state['time_s'] != rows[-1]['time_s']
                or metadata['origin'] != dict(role='same_arm_only_NOT_OP', arm=name, plan_sha256=plan_sha)
                or state['accepted_steps'] != sum(r['local_accepted_steps'] for r in rows)
                or state['RHS_evaluations'] != sum(r['local_RHS_calls'] for r in rows)):
            raise ValueError('Original checkpoint does not agree with the accepted-cycle history')
        if label == 'completed_arm':
            done = verified(path/'arm_execution.json', spec['execution_sha256'])
            reference = verified(path/'independent_C1_comparison.json', spec['independent_C1_sha256'])
            require_budgets(reference['errors'], plan['qualification'])
            n = plan['metric_cycles']; tail = rows[-n:]
            if (done['latest_checkpoint'] != cp or done['last_cycle'] != rows[-1]
                    or done['independent_first_cycle_qualification'] != reference or not done['thermal_periodic_ten_cycle_subset']
                    or not all(thermal_pair_pass(r['sampled_drift'], r['phase_interpolant_comparison']) for r in tail)
                    or done['metric_window']['cycles'] != [tail[0]['cycle'], tail[-1]['cycle']]):
                raise ValueError('Original independent finest-grid comparison is not complete')
            for file in (reference['reference_observation'], reference['compiled_observation'], done['bounded_observations']):
                if sha256(Path(file['path'])) != file['sha256']: raise ValueError('Finest-grid evidence changed')
            with np.load(done['bounded_observations']['path'], allow_pickle=False) as saved:
                np.testing.assert_array_equal(saved['diagnostic_coordinates_NOT_OP'][-1], state['state'])
            completed[name] = done
        else:
            if (path/'arm_execution.json').exists() or rows[-1]['consecutive_passing_thermal_pairs'] != 0:
                raise ValueError('Do not restart an already completed or differently scoped arm')
            restart[name] = (state, cp)
        record[name] = dict(**spec, checkpoint=cp, original_actual_cycle=state['completed_cycles'],
            exact_contract_and_complete_state_verified=True)
    return completed, restart, dict(**seal, verified_arms=record, recovery_plan_sha256=sha256(RECOVERY),
        no_reset_or_warm_mapping=True, new_pair_observation_starts_without_prior_dense_trace=True)


def arm(output, model, dll, build_sha, plan, plan_sha, provenance, qualify, recovery=None, *,
        factory=CompiledCaloric, reference_factory=PythonEvaluator):
    output.mkdir()
    contract = output/'cold_contract.json'; write(contract, model.c)
    program = ReservoirProgram(0., 10., plan['fixed_Tc_K'], plan['fixed_Tc_K'], model.bus_capacity[2])
    identity = output/'arm_contract.json'
    source = None if recovery is None else recovery[1]
    write(identity, dict(**provenance, cold_contract_sha256=sha256(contract), plan_sha256=plan_sha,
        compiled_build_sha256=build_sha, fresh_C0_no_warm_state_import=recovery is None,
        same_arm_inherited_checkpoint=source, production_recovery_allowed=False))
    contract_sha = sha256(identity)
    kernel = factory(model, dll)
    state = independently_initialized(model) if recovery is None else recovery[0]
    entry = state['time_s']; entry_cycle = state['completed_cycles']
    latest, comparison, previous = None, None, None
    rows, rolling = [], []
    stage_ends = [(entry, 4 if entry else 1, state['state'])]; endpoints = {entry: state['state']}
    start_wall = time.perf_counter(); streak = 0; periodic = False
    try:
        with (output/'cycles.jsonl').open('x', encoding='utf-8') as journal:
            for i in range(entry_cycle+1, plan['max_completed_cycles_per_arm']+1):
                advanced, raw, trace, row = programmed_cycle(model, kernel, program, state, plan['nominal_SE_cp_J_kgK'])
                if i == 1 and qualify:
                    comparison = certify_reference(output, model, program, state, raw, trace, row, plan, reference_factory)
                error = signed_mass_error(model, raw, state['time_s'], state['state'])
                if error > 1e-15: raise ValueError('Original signed buffer mass integral failed at actual clocks')
                grid = observed_cycle(model, raw['time_s'], raw['diagnostic_coordinates_NOT_OP'], row['time_s'])
                drift = observed_drift(model, previous[0], grid) if previous else None
                dense = phase_difference(previous[1], trace, count=2*model.n) if previous else None
                passed = thermal_pair_pass(drift, dense)
                streak = streak+1 if passed else 0
                previous = (grid, trace)
                row.update(sampled_drift=drift, phase_interpolant_comparison=dense,
                    thermal_periodic_pair_pass=passed, consecutive_passing_thermal_pairs=streak,
                    actual_signed_buffer_mass_max_error_kg=error)
                ends = [(float(t), int(j), y.copy()) for t, j, y in zip(raw['time_s'], raw['completed_stage'], raw['diagnostic_coordinates_NOT_OP'])
                    if t-row['time_s'] in (-6.5, -5., -1.5, 0.)]
                if len(ends) != 4: raise ValueError('Expected four actual stage endpoints')
                origin = dict(role='same_arm_only_NOT_OP', arm=output.name, plan_sha256=plan_sha)
                if source: origin['same_arm_recovery_checkpoint_sha256'] = source['sha256']
                latest = write_checkpoint(output/'latest_cycle_checkpoint.npz', model, contract_sha, advanced,
                    origin, latest['sha256'] if latest else None)
                row['latest_checkpoint'] = latest
                journal.write(json.dumps(row, allow_nan=False)+'\n'); journal.flush()
                state = advanced; endpoints[state['time_s']] = state['state']
                rows.append(row); stage_ends.extend(ends); rolling = (rolling+[raw])[-2:]
                periodic = i >= plan['min_completed_cycles'] and streak >= plan['consecutive_thermal_pairs_required']
                if periodic: break
        tail = {t: (stage, y) for t, stage, y in stage_ends}
        for raw in rolling:
            for t, stage, y in zip(raw['time_s'], raw['completed_stage'], raw['diagnostic_coordinates_NOT_OP']):
                tail.setdefault(float(t), (stage, y))
        t = sorted(tail)
        saved = saved_profile(output, 'stage_ends_and_final_two_cycles_NOT_OP.npz',
            dict(time_s=t, completed_stage=[tail[v][0] for v in t], diagnostic_coordinates_NOT_OP=np.array([tail[v][1] for v in t])))
        restored, _ = read_checkpoint(Path(latest['path']), model, contract_sha, latest['sha256'])
        for key in ('state', 'summation_remainder'): np.testing.assert_array_equal(restored[key], state[key])
        window = aggregate(model, program, rows[-plan['metric_cycles']:], endpoints) if periodic else None
        result = dict(collection_complete=True, cells=model.n, advection_order=model.c['advection_order'],
            completed_cycles=state['completed_cycles'], time_s=state['time_s'], last_cycle=rows[-1],
            entry_cycle=entry_cycle, new_cycles_this_process=len(rows), same_arm_inherited_checkpoint=source,
            cold_contract_sha256=sha256(contract), arm_contract_sha256=contract_sha, metric_window=window,
            thermal_periodic_ten_cycle_subset=periodic, independent_first_cycle_qualification=comparison,
            checkpoint_actual_roundtrip=True, latest_checkpoint=latest, bounded_observations=saved,
            full_engineering_qualification=False, Table4_reproduction_claim=False,
            total_shortened_steps=sum(r['shortened_observation_step_count'] for r in rows),
            wall_seconds=time.perf_counter()-start_wall)
        write(output/'arm_execution.json', result)
        if not periodic:
            write(output/'REJECTED_NOT_PERIODIC_DO_NOT_PROPAGATE.json', dict(reason='Registered cycle bound reached', last_checkpoint=latest))
        return result
    except Exception:
        write(output/'FAILED_SPATIAL_ARM_DO_NOT_PROPAGATE.json', dict(traceback=traceback.format_exc(),
            last_budget_verified_checkpoint=latest, propagation_allowed=False))
        raise


def run(output, build_path, build_sha, recover_r1=False):
    provenance = execution_provenance(extra=(*EXTRA_SOURCES, Path(__file__).name, PLAN.name,
        'Run_HeatDriveECC_ReservoirBracket.py', 'Prepare_HeatDriveECC_CaloricBoundaryPoint.py', RECOVERY.name))
    plan = read(PLAN); plan_sha = sha256(PLAN)
    freeze = verified(C186, plan['C186_freeze_sha256'])
    if plan['fixed_Tc_K'] != freeze['fixed_hold_programmes']['C186']['cold_reservoir_K']:
        raise ValueError('Do not change the fixed comparison temperature')
    base = verified(C101/'ambient_Tc_contract.json', plan['ambient_contract_sha256'])
    b = verified(build_path, build_sha); dll = Path(b['dll'])
    if (b['schema'] != 'heatdrive_ecc_caloric_msvc_build_v1' or sha256(dll) != b['dll_sha256']
            or b['source_sha256'] != provenance['source_sha256']['HeatDriveECC_CaloricKernel.cpp']):
        raise ValueError('Compiled build and committed execution bytes differ')
    models = {name: reconstruct(spatial_contract(base, cells, order, plan['fixed_Tc_K'])) for name, cells, order in plan['arms']}
    output.mkdir()
    start = time.perf_counter(); completed = {}; failures = {}
    try:
        recovery, restart = None, {}
        if recover_r1:
            completed, restart, recovery = load_interrupted_spatial(models, plan, plan_sha, build_sha, provenance)
            write(output/'C48_recovery_clearance.json', recovery)
        proof = preflight(plan, base, models, dll, freeze)
        write(output/'preflight.json', dict(**provenance, plan_sha256=plan_sha, build_sha256=build_sha, **proof))
        for name, model in models.items():
            if name in completed: continue
            try:
                completed[name] = arm(output/name, model, dll, build_sha, plan, plan_sha, provenance, name == 'mc84', restart.get(name))
            except Exception as error:
                failures[name] = str(error)
                if name == 'mc84' and not (output/name/'independent_C1_comparison.json').is_file():
                    raise
                if name == 'mc84' and not (output/name/'cycles.jsonl').stat().st_size:
                    raise
    except Exception:
        write(output/'FAILED_SPATIAL_STUDY_DO_NOT_PROPAGATE.json', dict(traceback=traceback.format_exc(), failures=failures))
        raise
    result = dict(schema='heatdrive_ecc_fixed_Tc_spatial_execution_v1', **provenance, plan_sha256=plan_sha,
        build_sha256=build_sha, compiled_dll_sha256=b['dll_sha256'], fixed_Tc_K=plan['fixed_Tc_K'],
        all_arms_thermal_periodic=not failures and all(r['thermal_periodic_ten_cycle_subset'] for r in completed.values()),
        arms=completed, failures=failures, physical_boundary_and_constitutive_law_changed_between_arms=False,
        imported_any_OP_or_other_arm_state=False, resumed_exact_same_arm_state=bool(restart),
        recovery_clearance_sha256=sha256(output/'C48_recovery_clearance.json') if recovery else None,
        engineering_pressure_pump_and_Table4_qualified=False,
        full_goal_completed=False, wall_seconds=time.perf_counter()-start)
    destination = output/'spatial_execution.json'; write(destination, result)
    print(json.dumps(dict(path=str(destination), sha256=sha256(destination),
        cases={k: dict(cycles=v['completed_cycles'], held_thermal=v['thermal_periodic_ten_cycle_subset']) for k, v in completed.items()},
        failures=failures, wall_seconds=result['wall_seconds'])))
    return 0 if result['all_arms_thermal_periodic'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--build-sha256', required=True)
    parser.add_argument('--recover-r1', action='store_true')
    options = parser.parse_args()
    raise SystemExit(run(options.output, options.build, options.build_sha256, options.recover_r1))
