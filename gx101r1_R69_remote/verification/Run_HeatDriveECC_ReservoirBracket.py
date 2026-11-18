"""Qualify acceleration, then test an actual same-family outlet-lift sign bracket."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, read_checkpoint, write_checkpoint
from HeatDriveECC_CaloricCycleObservation import CycleObserver, metric_integrals, phase_difference
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric, ReservoirProgram
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Run_HeatDriveECC_CaloricBoundaryPoint import saved_budget, thermal_pair_pass
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write
from Run_HeatDriveECC_ProgrammedCycle import InterpolatedPhaseError, cold_endpoint, programmed_cycle


ROOT = Path(__file__).resolve().parents[1]
C101 = ROOT/'outputs_storage_audit/caloric_ambient_boundary_20261117'
FREEZE = C101/'C101_thermal_reference_freeze.json'
FREEZE_SHA = 'A18082E2D4077570E8068A63954692038ED0DC5420EB47742A9191F9EBEF968F'
PLAN = ROOT/'outputs_storage_audit/programmed_reservoir_20261118/numerical_and_boundary_plan.json'
ORIGINAL_C102 = Path('<local-path>')
ORIGINAL_C102_SHA = {
    'preflight.json': 'A0F78A824E5E8D19E3B0039427D62AB31FF9D840FAE9F593337976B9D6F12CCD',
    'qualification/constant_C102_qualification.json': 'F35D8E22B34B3B4B5EBD9309B925F68C11075DE3BF8920E5E191DF6F49114100',
    'FAILED_PROGRAMME_DO_NOT_PROPAGATE.json': '60457C3E8B5750B43969CCDBD6B70907359E771A9E8143C7BC4FFAAEF73428A0'}
INTERRUPTED = ORIGINAL_C102.with_name('se21_programmed_reservoir_bracket_20261118_r2')
INTERRUPTED_SHA = {
    'preflight.json': 'C9F0FED7C5DB10602AB02F3756840CC63ACB4BE4EC8D6A08161C40B8C4B5727D',
    'qualification/constant_C102_clock_scope_review.json': '9DA652BA43A49C0B235B6F0F32DBAB68019616E54247BF1D76CD813E53A053C1',
    'first_trial/program_contract.json': 'AE590F515B4F08DA6AF6BEA7AF156076E414F0845B58012770D10A420A36CD7E',
    'first_trial/cycles.jsonl': '9E3C6A022F90144ED11AA08A777123DE3A4B136C3AEAA813A65268E7D169A8DB',
    'first_trial/FAILED_PROGRAM_DO_NOT_PROPAGATE.json': '69ADE13F0395836482B239A2368D922DE78906819073D2E6A6DC1E94629B3C78',
    'FAILED_PROGRAMME_DO_NOT_PROPAGATE.json': 'E43F46D996B4B1712BE9FF9DFADBA832663AE4E137254EBC05A3FB55CF3EF400'}
EXTRA_SOURCES = (Path(__file__).name, 'HeatDriveECC_CaloricKernel.cpp', 'Build_HeatDriveECC_CaloricKernel.ps1',
    'HeatDriveECC_ProgrammedReservoir.py', 'HeatDriveECC_CaloricCycleObservation.py', 'Run_HeatDriveECC_ProgrammedCycle.py',
    'HeatDriveECC_CaloricPeriodicity.py', 'Run_HeatDriveECC_CaloricBoundaryPoint.py',
    'Review_HeatDriveECC_CurrentCaloric.py', 'Run_HeatDriveECC_MechanicalMatrix.py')


def verified(path, digest):
    if sha256(path) != digest: raise ValueError('Evidence hash changed: '+str(path))
    return read(path)


def load_source():
    f = verified(FREEZE, FREEZE_SHA)
    if f['completed_cycles'] != 101 or f['full_goal_completed'] or f['Table4_reproduction_claim']:
        raise ValueError('Require the frozen bounded C101 reference only')
    model = reconstruct(verified(C101/f['contract_relative_path'], f['contract_sha256']))
    source = C101/f['checkpoint_backup_relative_path']
    state, _ = read_checkpoint(source, model, f['contract_sha256'], f['checkpoint_sha256'])
    old = verified(C101/f['execution_archive_relative_path'], f['execution_sha256'])
    if state['time_s'] != 1010. or not old['thermal_periodic_ten_cycle_subset']:
        raise ValueError('C101 source does not have the registered clock/window')
    for key in ('accepted_steps', 'RHS_evaluations'):
        if state[key] != old['result'][key]: raise ValueError('The source count history changed')
    raw = Path(f['raw_runtime_path'])
    if sha256(raw) != f['raw_sha256']: raise ValueError('Frozen bounded C101 observation changed')
    with np.load(raw, allow_pickle=False) as data:
        grid = observed_cycle(model, data['time_s'], data['diagnostic_coordinates_NOT_OP'], 1010.)
    np.testing.assert_array_equal(grid[-1], state['state'])
    return f, model, state, old, grid


def verify_rhs(model, kernel, grid, rise, limits):
    groups = model.slices
    phase = slice(groups['phase_a'].start, groups['phase_r'].stop)
    en = np.r_[np.arange(phase.start), np.arange(phase.stop, groups['buffer_mass_change'].start),
        np.arange(groups['buffer_mass_change'].stop, model.size)]
    maxima = dict(energy_W=0., phase_per_s=0., mass_kg_s=0., programmed_cold_pair_W=0.)
    for i, y in enumerate(grid):
        for stage in (1, 2, 3, 4):
            clock = rise.start_s+i/20.
            plain = model.evaluate(y, stage)[0]
            wanted = rise.evaluate_reference(model, y, stage, clock)[0]
            actual = kernel.evaluate(y, stage, rise.rate(clock))
            diff = abs(wanted-actual)
            maxima['energy_W'] = max(maxima['energy_W'], float(diff[en].max()))
            maxima['phase_per_s'] = max(maxima['phase_per_s'], float(diff[phase].max()))
            maxima['mass_kg_s'] = max(maxima['mass_kg_s'], float(diff[groups['buffer_mass_change']].max()))
            delta = wanted-plain
            indices = [groups['bus_E'].start+2, groups['cold_reservoir_heat'].start]
            maxima['programmed_cold_pair_W'] = max(maxima['programmed_cold_pair_W'], float(abs(delta[indices]-rise.rate(clock)).max()))
            delta[indices] = 0.
            if delta.any(): raise ValueError('Temperature program changed a non-cold-boundary derivative')
    if any(not np.isfinite(value) or value > limits[key] for key, value in maxima.items()):
        raise ValueError('Compiled or programmed equation parity failed: '+str(maxima))
    return maxima


def saved_profile(root, name, data):
    path = root/name
    if path.exists(): raise FileExistsError('Never replace bounded evidence')
    np.savez_compressed(path, **data)
    return dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(path))


def mass_clock_comparison(model, state, first, second):
    """Test the prescribed mass integral at each actual observation clock."""
    clock = state['time_s']; end = clock+sum(model.c['stage_durations_s'])
    phase_a, blow_a, phase_b, blow_b = model.c['stage_durations_s']
    flow = model.c['mass_flow_kg_s']['SE']; s = model.slices['buffer_mass_change']
    clocks, masses, expectations = [], [], []
    for data in (first, second):
        t = observed_cycle(model, data['time_s'], data['time_s'][:, None], end)[:, 0]
        grid = observed_cycle(model, data['time_s'], data['diagnostic_coordinates_NOT_OP'], end)
        clock_in_cycle = t-clock
        on_a = np.clip(clock_in_cycle-phase_a, 0., blow_a)
        on_b = np.clip(clock_in_cycle-(phase_a+blow_a+phase_b), 0., blow_b)
        clocks.append(t); masses.append(grid[:, s])
        expectations.append(state['state'][s]+flow*(on_a-on_b)[:, None]*np.array([1., -1.]))
    unadjusted = masses[1]-masses[0]; clock_only = expectations[1]-expectations[0]
    errors = [a-b for a, b in zip(masses, expectations)]
    point = np.unravel_index(abs(unadjusted).argmax(), unadjusted.shape)
    return dict(max_actual_clock_difference_s=float(abs(clocks[1]-clocks[0]).max()),
        worst_unadjusted_mass_difference_kg=float(unadjusted[point]),
        independent_analytic_clock_difference_at_worst_kg=float(clock_only[point]),
        actual_reference_and_compiled_time_at_worst_s=[float(t[point[0]]) for t in clocks],
        own_actual_clock_mass_max_error_kg=[float(abs(error).max()) for error in errors],
        pair_residual_after_accounting_for_clock_kg=float(abs(errors[1]-errors[0]).max()),
        immutable_original_samples_and_timestamps=True, original_mass_budget_kg=1e-15)


def qualification_pass(report, clock, limits):
    comp = report['comparison']
    return (comp['sampled']['same_phase_temperature_max_K'] <= limits['sampled_temperature_K']
        and max(clock['own_actual_clock_mass_max_error_kg']) <= clock['original_mass_budget_kg']
        and clock['pair_residual_after_accounting_for_clock_kg'] <= clock['original_mass_budget_kg']
        and comp['full_phase']['max_phase_difference'] <= limits['full_paired_phase_fraction']
        and max(map(abs, comp['mean_metric_differences'])) <= limits['each_averaged_metric_absolute'])


def qualify(output, model, kernel, state, grid, cp, rise, plan):
    output.mkdir()
    comparison_budgets = plan['qualification']
    rhs = verify_rhs(model, kernel, grid, rise, comparison_budgets['same_state_RHS_max'])
    observer = CycleObserver(model, state['time_s']); reference_boundary = []
    def sink(cycle, stage, left, right, dense):
        observer.observe(stage, left, right, dense)
    start = time.perf_counter()
    reference, run = simulate(model, 102, .005, 1e-8, step_sink=sink, resume=state,
        cycle_sink=lambda row: reference_boundary.append(row) or False, rolling_samples=True)
    reference_trace = observer.finish(10.)
    reference_metric = metric_integrals(model, reference_trace, cp, 5)
    reference_wall = time.perf_counter()-start
    raw_ref = saved_profile(output, 'frozen_reference_C102_NOT_OP.npz', reference)
    constant = ReservoirProgram(rise.start_s, rise.stop_s, rise.initial_K, rise.initial_K, rise.C_J_K)
    terminal, native, trace, observation = programmed_cycle(model, kernel, constant, state, cp)
    raw_native = saved_profile(output, 'compiled_constant_C102_NOT_OP.npz', native)
    grid_ref = observed_cycle(model, reference['time_s'], reference['diagnostic_coordinates_NOT_OP'], 1020.)
    grid_new = observed_cycle(model, native['time_s'], native['diagnostic_coordinates_NOT_OP'], 1020.)
    np.testing.assert_array_equal(grid_ref[0], grid_new[0])
    sampled = observed_drift(model, grid_ref, grid_new); sampled.pop('sampled_thermal_periodic_subset_pass')
    full_phase = phase_difference(reference_trace, trace)
    metric_diff = (np.asarray(observation['integrated_metrics_Gauss5'])-reference_metric)/10.
    np.testing.assert_array_equal(terminal['state'][model.slices['bus_E']][2], state['state'][model.slices['bus_E']][2])
    clock = mass_clock_comparison(model, state, reference, native)
    # Keep the independent Python source law check distinct from finite arithmetic in the compiled evaluator.
    for stage, clock in enumerate((1011., 1014., 1016., 1019.), 1):
        np.testing.assert_array_equal(constant.evaluate_reference(model, grid_ref[20], stage, clock)[0], model.evaluate(grid_ref[20], stage)[0])
    report = dict(scope='Actual same C101 source, same 1010-1020 s constant programme, not sequential C103',
        same_C101_initial_physical_and_low_parts=True, constant_reference_RHS_bitwise_equal=True,
        compiled_trajectory_bitwise_equality_required_or_claimed=False, dynamic_reference_difference_is_only_cold_bus_and_source_ledger=True,
        same_state_RHS_max=rhs, compared_rhs_points=len(grid)*4,
        reference_wall_seconds=reference_wall, compiled_wall_seconds=observation['wall_seconds'],
        complete_cycle_wall_speed_ratio=reference_wall/observation['wall_seconds'],
        reference_local_accepted_steps=run['accepted_steps']-state['accepted_steps'],
        compiled_local_accepted_steps=observation['local_accepted_steps'],
        comparison=dict(sampled=sampled, full_phase=full_phase, mean_metric_differences=metric_diff.tolist()),
        compiled=observation, reference_raw=raw_ref, compiled_raw=raw_native, actual_clock_mass=clock)
    report['passed'] = qualification_pass(report, clock, comparison_budgets)
    write(output/'constant_C102_qualification.json', report)
    if not report['passed']: raise ValueError('Actual full C102 numerical parity failed; do not execute the programmed branch')
    if report['complete_cycle_wall_speed_ratio'] < comparison_budgets['minimum_useful_wall_speed_ratio']:
        raise ValueError('Full-cycle efficiency did not qualify; do not start the more expensive branches')
    # Both calibration arms are comparisons from C101, not new recovery sources.
    return report


def reuse_C102(output, model, state, plan, build_sha, plan_sha, provenance):
    # This only clears the diagnosed cross-observer clock comparison; no state from r1 is a seed.
    old = {key: verified(ORIGINAL_C102/key, digest) for key, digest in ORIGINAL_C102_SHA.items()}
    pre = old['preflight.json']; report = old['qualification/constant_C102_qualification.json'].copy()
    unchanged_backend = set(provenance['source_sha256'])-{Path(__file__).name, 'Run_HeatDriveECC_ProgrammedCycle.py'}
    if (pre['source_C101_freeze_sha256'] != FREEZE_SHA or pre['compiled_build_sha256'] != build_sha
            or pre['plan_sha256'] != plan_sha or pre['runtime'] != provenance['runtime'] or report['passed']
            or any(pre['source_sha256'][name] != provenance['source_sha256'][name] for name in unchanged_backend)
            or 'Actual full C102 numerical parity failed' not in old['FAILED_PROGRAMME_DO_NOT_PROPAGATE.json']['traceback']
            or (ORIGINAL_C102/'first_trial').exists()):
        raise ValueError('No exact calibration-only failure evidence for this build and frozen state')
    raw = []; independently_verified = []
    for key in ('reference_raw', 'compiled_raw'):
        row = report[key]; path = Path(row['path'])
        if path.parent.resolve() != (ORIGINAL_C102/'qualification').resolve() or sha256(path) != row['sha256']:
            raise ValueError('Changed completed C102 calibration observation')
        with np.load(path, allow_pickle=False) as data:
            batch = {name: data[name].copy() for name in data.files}
        grid = observed_cycle(model, batch['time_s'], batch['diagnostic_coordinates_NOT_OP'], 1020.)
        np.testing.assert_array_equal(grid[0], state['state'])
        independently_verified.append(saved_budget(model, grid, independent_energy(model, model.initial_state())))
        raw.append(batch)
    clock = mass_clock_comparison(model, state, *raw)
    limits = plan['qualification']
    if (abs(clock['worst_unadjusted_mass_difference_kg']) != report['comparison']['sampled']['same_phase_mass_coordinate_max_kg']
            or abs(clock['worst_unadjusted_mass_difference_kg']) <= 1e-15
            or not qualification_pass(report, clock, limits)
            or report['complete_cycle_wall_speed_ratio'] < limits['minimum_useful_wall_speed_ratio']
            or any(value > limits['same_state_RHS_max'][key] for key, value in report['same_state_RHS_max'].items())):
        raise ValueError('The earlier result is not explained solely by actual observation clock differences')
    report.update(passed=True, prior_clock_comparison_rejected=True, actual_clock_mass=clock,
        independent_saved_budgets_in_both_observation_grids=independently_verified,
        original_qualification_preflight_and_failure_sha256=ORIGINAL_C102_SHA,
        rerun_reference_or_compiled_constant_cycle=False, calibration_trajectory_used_for_state_resume=False,
        decision='The raw cross-grid mass difference was caused by applying an equal-clock gate to different timestamps. Each actual timestamp and both measured state arrays remain unchanged; the 1e-15 kg budget is unchanged.')
    output.mkdir(); write(output/'constant_C102_clock_scope_review.json', report)
    return report


def load_interrupted_hold(output, model, kernel, rise, plan_sha, build_sha, provenance, cp):
    sources = {}
    for name, digest in INTERRUPTED_SHA.items():
        path = INTERRUPTED/name
        if sha256(path) != digest: raise ValueError('Changed specific interrupted hold evidence')
        sources[name] = ([json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
            if path.suffix == '.jsonl' else read(path))
    pre, rows = sources['preflight.json'], sources['first_trial/cycles.jsonl']
    contract, failure = sources['first_trial/program_contract.json'], sources['first_trial/FAILED_PROGRAM_DO_NOT_PROPAGATE.json']
    unchanged_backend = set(provenance['source_sha256'])-{Path(__file__).name, 'Run_HeatDriveECC_ProgrammedCycle.py'}
    checkpoint = failure['last_budget_verified_checkpoint']
    if (pre['plan_sha256'] != plan_sha or pre['compiled_build_sha256'] != build_sha or pre['runtime'] != provenance['runtime']
            or not sources['qualification/constant_C102_clock_scope_review.json']['passed']
            or any(pre['source_sha256'][k] != provenance['source_sha256'][k] for k in unchanged_backend)
            or 'model.unpack(value)' not in failure['traceback'] or 'Phase left its physical interval' not in failure['traceback']
            or contract['cold_program'] != asdict(rise) or contract['plan_sha256'] != plan_sha
            or checkpoint != rows[-1]['latest_checkpoint'] or checkpoint['completed_cycles'] != 114
            or [row['cycle'] for row in rows] != list(range(102, 115)) or rows[-1]['fixed_hold_cycle'] != 12
            or any(not row['independent_saved_budget']['saved_phase_bounds_pass'] for row in rows)
            or Path(checkpoint['path']).resolve() != (INTERRUPTED/'first_trial/latest_cycle_checkpoint.npz').resolve()):
        raise ValueError('Only the last complete C114 state of this specific observational interruption is eligible')
    contract_sha = INTERRUPTED_SHA['first_trial/program_contract.json']
    state, ancestor = read_checkpoint(Path(checkpoint['path']), model, contract_sha, checkpoint['sha256'])
    if ancestor['origin']['stage'] != 'fixed_hold' or state['time_s'] != 1140.:
        raise ValueError('Wrong predecessor programme or complete-cycle clock')
    # Stop the deterministic replay at the original bad observation; do not propagate that partial attempt.
    try:
        programmed_cycle(model, kernel, rise, state, cp, shorten_on_violation=False)
    except InterpolatedPhaseError as error:
        event = error.evidence
        if (event['cycle'] != 115 or event['stage'] != 1 or event['sample_s'] != 1140.85
                or event['zero_based_combined_phase_index'] != 20 or event['interpolated_phase'] <= 1+1e-10
                or event['attempted_left_phase'] != 1 or event['attempted_right_phase'] != 1):
            raise ValueError('The specific interpolation-only failure was not reproduced') from error
    else:
        raise ValueError('Could not reproduce the specific interpolation-only failure')
    disposition = dict(schema='heatdrive_ecc_C114_interpolant_recovery_v1',
        original_evidence_root=str(INTERRUPTED), evidence_sha256=INTERRUPTED_SHA,
        inherited_complete_checkpoint=checkpoint, reproduced_unpublished_event=event,
        completed_fixed_hold_cycles=12, failed_C115_partial_state_used=False,
        all_150_state_coordinates_and_all_remainders_unchanged_at_entry=True,
        physical_parameters_or_original_budgets_changed=False,
        recovery_rule='Only if a provisional interpolant violates the original phase domain at a requested clock, abandon that unpublished step and shorten the same BS3 proposal to the observation. Neither phase values nor thermo-physical state are clipped.',
        held_periodic_streak_restarts_without_replaying_ramp_or_completed_C114=True)
    write(output/'C114_recovery_clearance.json', disposition)
    return state, dict(prior_fixed_hold_count=12, ramp=rows[0], predecessor=checkpoint,
        recovery_clearance_sha256=sha256(output/'C114_recovery_clearance.json'))


def aggregate(model, program, rows, endpoints):
    start, stop = rows[0]['actual_start_time_s'], rows[-1]['time_s']
    duration = stop-start
    q = np.sum([row['integrated_metrics_Gauss5'] for row in rows], axis=0)
    q3 = np.sum([row['integrated_metrics_Gauss3'] for row in rows], axis=0)
    cp_window = q[2]/duration; mass_g = 1000.*model.c['solid_mass_kg']['SE']
    cold = cold_endpoint(model, program, endpoints[start], endpoints[stop], start, stop, q[3])
    per_cycle = [(row['integrated_metrics_Gauss5'][0]-row['integrated_metrics_Gauss5'][1])/10. for row in rows]
    return dict(actual_window_s=[start, stop], cycles=[rows[0]['cycle'], rows[-1]['cycle']],
        mass_basis_SE_g=mass_g, Eq9_outlet_lift_K=float((q[0]-q[1])/duration), Eq9_per_cycle_range_K=[min(per_cycle), max(per_cycle)],
        Eq10_nominal_cp_W=float(cp_window), Eq10_SCP_W_g=float(cp_window/mass_g),
        caloric_advective_W=float(q[3]/duration), cold_source_boundary_W=cold['external_cold_program_heat_J']/duration,
        source_net_heat_W=cold['SHEX_net_heat_J']/duration, Gauss3_minus_5_mean=((q3-q)/duration).tolist(),
        CHEX_endpoint_heat=cold, all_required_engineering_mechanisms_evaluated=False, strict_Table4_eligible=False)


def branch(output, model, kernel, parent, parent_identity, program, cp, maximum, plan_sha, provenance, dll_hash, recovery=None):
    output.mkdir()
    record = dict(schema='heatdrive_ecc_explicit_temperature_program_v1', **provenance,
        plan_sha256=plan_sha, compiled_dll_sha256=dll_hash, parent=parent_identity, cold_program=asdict(program),
        fixed_hold_max_cycles=maximum, checkpoint_policy='Only one latest verified complete cycle of this particular programme, not a production OP',
        conditional_conservative_observation_step_landing=True, recovery_from_already_held_complete_cycle=recovery,
        explicit_time_input_no_state_or_ledger_reset=True, transient_ramp_excluded_from_periodicity_and_metrics=True,
        production_recovery_allowed=False, all_engineering_mechanism_gates_evaluated=False, strict_Table4_eligible=False)
    program_path = output/'program_contract.json'; write(program_path, record); contract_sha = sha256(program_path)
    end = float(parent['time_s']); latest = None; periodic, streak = False, 0
    state = parent; previous = None; rows, endpoint_states = [], {end: parent['state']}
    rolling, stage_records = [], [(end, 4, parent['state'])]
    start_wall = time.perf_counter()
    try:
        with (output/'cycles.jsonl').open('x', encoding='utf-8') as journal:
            start_index = 0 if recovery is None else recovery['prior_fixed_hold_count']+1
            for i in range(start_index, maximum+1):
                state, profile, trace, row = programmed_cycle(model, kernel, program, state, cp)
                at_hold = i > 0
                if at_hold:
                    grid = profile['diagnostic_coordinates_NOT_OP']
                    drift = observed_drift(model, previous[0], grid) if previous else None
                    dense = phase_difference(previous[1], trace) if previous else None
                    passed = thermal_pair_pass(drift, dense)
                    streak = streak+1 if passed else 0
                    previous = (grid, trace)
                    row.update(sampled_drift=drift, phase_interpolant_comparison=dense,
                        thermal_periodic_pair_pass=passed, consecutive_passing_thermal_pairs=streak)
                else:
                    row.update(eligible_for_held_periodicity=False, expected_cold_bus_energy_change_J=
                        program.C_J_K*(program.target_K-program.initial_K), cold_control_volume=cold_endpoint(model, program,
                            parent['state'], state['state'], program.start_s, program.stop_s, row['integrated_metrics_Gauss5'][3]))
                row['fixed_hold_cycle'] = i if at_hold else None
                endpoint_states[state['time_s']] = state['state']
                # The cold anchor remains the initial C101-family cold state, not a new anchor at target Tc.
                latest = write_checkpoint(output/'latest_cycle_checkpoint.npz', model, contract_sha, state,
                    dict(role='verified_programmed_thermal_reference_only', source_plan_sha256=plan_sha,
                        programme_contract_sha256=contract_sha, stage='fixed_hold' if at_hold else 'ramp_complete'),
                    latest['sha256'] if latest else None)
                row['latest_checkpoint'] = latest
                journal.write(json.dumps(row, allow_nan=False)+'\n'); journal.flush(); rows.append(row)
                stage_rows = [(float(t), int(j), y) for t, j, y in zip(profile['time_s'], profile['completed_stage'], profile['diagnostic_coordinates_NOT_OP'])
                    if t-state['time_s'] in (-6.5, -5., -1.5, 0.)]
                if len(stage_rows) != 4: raise ValueError('Expected four actual stage endpoints')
                stage_records.extend(stage_rows)
                rolling = (rolling+[profile])[-2:]
                if streak >= 10:
                    periodic = True; break
        tail = {float(t): (float(t), int(j), y) for t, j, y in stage_records}
        for p in rolling:
            tail.update({float(t): (float(t), int(j), y) for t, j, y in zip(p['time_s'], p['completed_stage'], p['diagnostic_coordinates_NOT_OP'])})
        saved = [tail[key] for key in sorted(tail)]
        raw = saved_profile(output, 'stage_ends_and_final_two_cycles_NOT_OP.npz',
            dict(time_s=np.asarray([x[0] for x in saved]), completed_stage=np.asarray([x[1] for x in saved]),
                diagnostic_coordinates_NOT_OP=np.asarray([x[2] for x in saved])))
        checked, _ = read_checkpoint(Path(latest['path']), model, contract_sha, latest['sha256'])
        for name in ('state', 'summation_remainder'): np.testing.assert_array_equal(state[name], checked[name])
        window = aggregate(model, program, rows[-10:], endpoint_states) if periodic else None
        out = dict(collection_complete=True, cold_program=asdict(program), thermal_periodic_ten_cycle_subset=periodic,
            scope='Same-model conditional thermal programme; not a native engineering outer solve',
            program_contract_sha256=contract_sha, hold_cycles=rows[-1]['fixed_hold_cycle'], terminal_cycle=state['completed_cycles'],
            terminal_time_s=state['time_s'], ramp=rows[0] if recovery is None else recovery['ramp'],
            new_cycles_this_process=len(rows), recovered_from=recovery,
            discarded_provisional_observation_steps=sum(row['shortened_observation_step_count'] for row in rows),
            last_cycle=rows[-1], metric_window=window,
            latest_checkpoint=latest, checkpoint_actual_roundtrip=True, raw=raw,
            advanced_source_state_allowed_in_this_same_family_only=periodic,
            full_engineering_qualification=False, Table4_reproduction_claim=False, wall_seconds=time.perf_counter()-start_wall)
        write(output/'branch_execution.json', out)
        if not periodic:
            write(output/'REJECTED_NOT_PERIODIC_DO_NOT_PROPAGATE.json', dict(why='Fixed hold exceeded the registered bound before ten thermal pairs; no next trial seeded', last_verified_checkpoint=latest))
        return out, state
    except Exception:
        write(output/'FAILED_PROGRAM_DO_NOT_PROPAGATE.json', dict(traceback=traceback.format_exc(),
            last_budget_verified_checkpoint=latest, never_automatically_resume_or_interpolate=True))
        raise


def interior_trial(ta, old_rows, tb, newer):
    if (not newer['thermal_periodic_ten_cycle_subset'] or len(old_rows) != 10
            or not all(row['thermal_periodic_pair_pass'] for row in old_rows)):
        return None
    old = [(row['integrated_metrics_Gauss5'][0]-row['integrated_metrics_Gauss5'][1])/10. for row in old_rows]
    new_metric = newer['metric_window']; new = new_metric['Eq9_per_cycle_range_K']; fa = float(np.mean(old)); fb = new_metric['Eq9_outlet_lift_K']
    if not (ta < tb and min(old) > 0. and max(new) < 0.): return None
    target = ta+(tb-ta)*fa/(fa-fb)
    if not ta < target < tb: raise ValueError('A new trial cannot extrapolate outside verified opposite signs')
    return dict(positive_Tc_K=ta, positive_lift_range_K=[min(old), max(old)], negative_Tc_K=tb, negative_lift_range_K=new,
        interpolated_next_trial_K=target, from_actual_ten_C101_and_new_fixed_hold_means=True, exact_root_claim=False)


def run(output, build, build_sha, plan_sha, completed_C102=False, recover_C114=False):
    if output.exists(): raise FileExistsError('Never overwrite/restart an existing programme epoch')
    if recover_C114 and not completed_C102: raise ValueError('Do not recompute qualification for a sealed C114 recovery')
    plan = verified(PLAN, plan_sha)
    if plan['schema'] != 'heatdrive_ecc_programmed_boundary_plan_v1' or plan['source_C101_freeze_sha256'] != FREEZE_SHA:
        raise ValueError('Unregistered reservoir study plan')
    f, model, state, old, grid = load_source()
    provenance = execution_provenance(EXTRA_SOURCES)
    manifest = verified(build, build_sha); dll = Path(manifest['dll'])
    if (manifest['schema'] != 'heatdrive_ecc_caloric_msvc_build_v1'
            or manifest['source_sha256'] != provenance['source_sha256']['HeatDriveECC_CaloricKernel.cpp']
            or sha256(dll) != manifest['dll_sha256'] or '/fp:precise' not in manifest['flags']):
        raise ValueError('Compiled source/build bytes not sealed')
    kernel = CompiledCaloric(model, dll); cp = old['metric_cp_J_kgK']; tc = model.c['cold_reservoir_K']
    rise = ReservoirProgram(state['time_s'], state['time_s']+10., tc, plan['first_trial_Tc_K'], float(model.bus_capacity[2]))
    output.mkdir(parents=True)
    meta = dict(schema='heatdrive_ecc_thermal_outlet_lift_bracket_v1', **provenance, plan_sha256=plan_sha,
        source_C101_freeze_sha256=FREEZE_SHA, source_C101_checkpoint_sha256=f['checkpoint_sha256'],
        compiled_build=manifest, compiled_build_sha256=build_sha, all_engineering_mechanism_gates_evaluated=False,
        hold_window_separate_from_ramp=True, no_C200_import=True, strictly_qualified_outer_solve=False,
        zero_load_endpoint_solved=False, production_recovery_allowed=False, Table4_reproduction_claim=False)
    write(output/'preflight.json', meta)
    start = time.perf_counter()
    try:
        proof = (reuse_C102(output/'qualification', model, state, plan, build_sha, plan_sha, provenance) if completed_C102
                 else qualify(output/'qualification', model, kernel, state, grid, cp, rise, plan))
        identity = dict(C101_checkpoint_sha256=f['checkpoint_sha256'], C101_contract_sha256=f['contract_sha256'])
        recovery = None
        if recover_C114:
            state, recovery = load_interrupted_hold(output, model, kernel, rise, plan_sha, build_sha, provenance, cp)
            identity['C114_checkpoint_sha256'] = recovery['predecessor']['sha256']
        first, terminal = branch(output/'first_trial', model, kernel, state, identity, rise, cp,
            plan['max_first_fixed_hold_cycles'], plan_sha, provenance, manifest['dll_sha256'], recovery)
        bracket = interior_trial(tc, old['cycle_reviews'][-10:], rise.target_K, first)
        result, small_ok = None, False
        if bracket is not None:
            trial = ReservoirProgram(terminal['time_s'], terminal['time_s']+10., rise.target_K,
                bracket['interpolated_next_trial_K'], rise.C_J_K)
            identity = dict(program_contract_sha256=first['program_contract_sha256'], checkpoint_sha256=first['latest_checkpoint']['sha256'])
            result, _ = branch(output/'interior_trial', model, kernel, terminal, identity, trial, cp,
                plan['max_interior_fixed_hold_cycles'], plan_sha, provenance, manifest['dll_sha256'])
            if result['thermal_periodic_ten_cycle_subset']:
                small_ok = max(map(abs, result['metric_window']['Eq9_per_cycle_range_K'])) <= plan['conditional_near_zero_band_K']
        if sha256(C101/f['checkpoint_backup_relative_path']) != f['checkpoint_sha256']:
            raise ValueError('The frozen C101 parent bytes changed')
        meta.update(collection_complete=True, qualification=proof, first_trial=first, actual_thermal_sign_bracket=bracket,
            interior_trial=result, conditional_near_zero_band_K=plan['conditional_near_zero_band_K'],
            measured_all_ten_lifts_inside_conditional_near_zero_band=small_ok, strict_zero_lift_endpoint_solved=False,
            wall_seconds=time.perf_counter()-start)
        path = output/'programmed_bracket_execution.json'; write(path, meta)
        print(json.dumps(dict(output=str(output), execution_sha256=sha256(path), wall_seconds=meta['wall_seconds'],
            same_model_constant_C102_speed_ratio=proof['complete_cycle_wall_speed_ratio'], first_Tc_K=rise.target_K,
            first_window=first['metric_window'], first_hold_cycles=first['hold_cycles'], actual_thermal_sign_bracket=bracket,
            interior_window=result['metric_window'] if result else None, interior_hold_cycles=result['hold_cycles'] if result else None,
            measured_conditional_near_zero=small_ok, strict_Table4=False), allow_nan=False))
    except Exception:
        write(output/'FAILED_PROGRAMME_DO_NOT_PROPAGATE.json', dict(traceback=traceback.format_exc(),
            wall_seconds=time.perf_counter()-start, no_automatic_restart=True))
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', required=True, type=Path); p.add_argument('--build', required=True, type=Path)
    p.add_argument('--build-sha256', required=True); p.add_argument('--plan-sha256', required=True)
    p.add_argument('--reuse-completed-C102', action='store_true', help='Use the sealed C102 observations after resolving the clock comparison')
    p.add_argument('--recover-C114', action='store_true', help='Recover only the identified observation-only interrupted fixed hold')
    a = p.parse_args(); run(a.output.resolve(), a.build.resolve(), a.build_sha256, a.plan_sha256, a.reuse_completed_C102, a.recover_C114)
