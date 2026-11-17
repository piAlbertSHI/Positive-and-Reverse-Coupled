"""Pre-register and execute three fresh-cold structural arms, reusing frozen C2.

No warm-state loader, pressure qualification, checkpoint propagation or target
fitting is available here. A failed arm stops the matrix and retains evidence.
"""
import argparse
import csv
import json
from pathlib import Path
import platform
import subprocess
import time
import traceback

import numpy as np
import scipy
from scipy.io import loadmat

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CurrentCaloricMetrics import metrics
from Reference_HeatDriveECC_TensileCaloric import ablation_contract, reconstruct_ablation
from Run_HeatDriveECC_CaloricCycle import simulate


ARMS = {
    'signed_elastic': ('bilateral_signed', 'sensible_plus_recoverable_elastic'),
    'tensile_sensible': ('unilateral_tension', 'sensible_only'),
    'tensile_elastic': ('unilateral_tension', 'sensible_plus_recoverable_elastic'),
}
BASE_CONTRACT_SHA = 'CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3'
BASE_EXECUTION_SHA = '0BC951EE86A955226EB214FE89DD8B24BD3E3AC05C60D253E31CAB298A1F223C'
BASE_RAW_SHA = '93579A290C5AC4ED0E30566837FF533BDA6CC69CA90566B9D138E51AE92F15A6'
FROZEN_NAMES = (
    'HeatDriveECC_CaloricCheckpoint.py', 'Run_HeatDriveECC_CaloricCycle.py',
    'Run_HeatDriveECC_CurrentCaloric.py', 'Reference_HeatDriveECC_CompensatedBS3.py',
    'Reference_HeatDriveECC_CaloricCoupling.py', 'Reference_HeatDriveECC_CurrentCaloric.py',
    'Reference_HeatDriveECC_FixedColdCaloric.py', 'Reference_HeatDriveECC_ConservativeTransport.py',
)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, value):
    payload = json.dumps(value, indent=2, allow_nan=False)+'\n'
    with path.open('x', encoding='utf-8') as stream:
        stream.write(payload)


def commit():
    return subprocess.check_output(['git', '-C', str(Path(__file__).resolve().parents[2]),
        'rev-parse', 'HEAD'], text=True).strip()


def runtime():
    return dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__)


def sources():
    names = (*FROZEN_NAMES, 'Reference_HeatDriveECC_TensileCaloric.py',
        'Run_HeatDriveECC_MechanicalMatrix.py', 'HeatDriveECC_CurrentCaloricMetrics.py')
    return {name: sha256(Path(__file__).with_name(name)) for name in names}


def checked_baseline(root, base):
    path = root/'current_caloric_execution.json'
    if sha256(path) != BASE_EXECUTION_SHA:
        raise ValueError('Changed frozen C2 execution')
    record = read(path); raw = root/record['raw']['file']
    if (sha256(raw) != BASE_RAW_SHA or not record['collection_complete'] or record['cycles'] != 2
            or record['network_contract'] != base):
        raise ValueError('Baseline physical contract/raw mismatch')
    return record, raw


def completed_arm(root, expected_contract):
    """Read a complete physical C2 after a diagnosed report-only failure."""
    execution = root/'mechanical_arm_execution.json'; record = read(execution)
    original_plan = root.parent/'mechanical_matrix_plan.json'
    marker = read(root.parent/'MATRIX_EXECUTION_STARTED.json')
    failure = root/'FAILED_DO_NOT_RESUME.json'; failed = read(failure)
    if (marker['plan_sha256'] != sha256(original_plan)
            or record['source_sha256'] != read(original_plan)['source_sha256']
            or not record['collection_complete'] or record['cycles'] != 2 or record['completed_time_s'] != 20.
            or record['arm'] != 'signed_elastic' or record['network_contract'] != expected_contract
            or not failed['collection_complete']
            or "Object of type bool is not JSON serializable" not in failed.get('error_traceback', '')):
        raise ValueError('Not the diagnosed complete-arm/report-only failure')
    for name, expected in record['source_sha256'].items():
        if name != 'Run_HeatDriveECC_MechanicalMatrix.py' and sha256(Path(__file__).with_name(name)) != expected:
            raise ValueError('A physical/helper source changed; completed arm cannot be reused: '+name)
    if record['runtime'] != runtime():
        raise ValueError('Changed completed-arm readback runtime')
    raw = root/record['raw']['file']
    if sha256(raw) != record['raw']['sha256']:
        raise ValueError('Changed completed-arm raw')
    review = observe_profiles(reconstruct_ablation(expected_contract), raw, record)
    if not review['cold_structural_scope_pass']:
        raise ValueError('Do not reuse a physical/numerical gate failure')
    evidence = dict(root=str(root), execution_path=str(execution), execution_sha256=sha256(execution),
        raw_path=str(raw), raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size,
        original_plan_path=str(original_plan), original_plan_sha256=sha256(original_plan),
        original_failure_path=str(failure), original_failure_sha256=sha256(failure),
        original_execution_commit=record['execution_commit'], original_wall_seconds=record['wall_seconds'],
        scope='Read completed C2 observations only; no state/OP or trajectory continuation',
        physical_sources_unchanged=True, new_computation=False)
    return evidence, review


def prepare(contract_path, baseline_root, output, reuse_completed_arm=None):
    if output.exists():
        raise FileExistsError('A structural epoch always has a fresh output directory')
    if sha256(contract_path) != BASE_CONTRACT_SHA:
        raise ValueError('This factorial requires the sealed Table4-geometry fixed-cold contract')
    base = read(contract_path)
    for path, expected in base['input_sha256'].items():
        if sha256(Path(path)) != expected:
            raise ValueError('Changed base construction dependency: '+path)
    old, raw = checked_baseline(baseline_root, base)
    authority = Path(__file__).resolve().parents[1]/'outputs_storage_audit/caloric_restart_steady_20261117/round_storage_closeout/se21_fixed_cold_caloric_steady_fromC51_20261117_r2/continuation_execution.json'
    frozen = read(authority)['source_sha256']
    for name in FROZEN_NAMES:
        if sources()[name] != frozen[name]:
            raise ValueError('Frozen C92 core source changed: '+name)
    option_path = next(Path(p) for p in base['input_sha256'] if Path(p).name == 'CV_options.mat')
    cp = float(loadmat(option_path, simplify_cells=True)['options']['system']['cp_fluid_J_per_kgK'])
    output.mkdir(parents=True)
    arms = {}
    for name, (force, energy) in ARMS.items():
        path = output/(name+'_contract.json')
        write(path, ablation_contract(base, force, energy))
        arms[name] = dict(contract_path=str(path), contract_sha256=sha256(path))
    reuse = {}
    if reuse_completed_arm is not None:
        evidence, review = completed_arm(reuse_completed_arm,
            read(Path(arms['signed_elastic']['contract_path'])))
        review_path = output/'recovered_signed_elastic_review.json'
        write(review_path, review)
        evidence.update(review_path=str(review_path), review_sha256=sha256(review_path))
        reuse['signed_elastic'] = evidence
    plan = dict(schema='heatdrive_ecc_mechanical_matrix_plan_v1', prepare_commit=commit(),
        baseline_execution_path=str(baseline_root/'current_caloric_execution.json'),
        baseline_execution_sha256=BASE_EXECUTION_SHA, baseline_raw_path=str(raw), baseline_raw_sha256=BASE_RAW_SHA,
        base_contract_path=str(contract_path), base_contract_sha256=BASE_CONTRACT_SHA,
        runtime=runtime(), source_sha256=sources(), arms=arms, completed_arm_reuse=reuse, cycles=2,
        max_step_s=.005, rtol=1e-8, metric_cp_J_kgK=cp,
        baseline_reused_not_reexecuted=True,
        baseline_wall_seconds=old['wall_seconds'],
        same_thermal_geometry_material_kinetic_and_flow_inputs=True,
        shared_initial_150_coordinates_and_97_temperatures=True,
        new_epoch_qualification='Mechanical/energy structural diagnostic only, not an identified material or hardware model',
        scope_checks=['unchanged energy/mass/phase budgets', 'independent physical-temperature + elastic inventory',
            'force balance, complementarity and geometric interval; old material strain mismatch remains reported',
            'no universal pre-blow phase-completion threshold introduced'],
        decision_rule='Compare structure at unchanged inputs; never select by proximity to an SCP/lift target',
        checkpoint_saved=False, complete_state_imported=False, all_mechanism_gates_evaluated=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False,
        raw_policy='stage endpoints and final-two-cycle 50ms profiles; no full accepted-step history')
    write(output/'mechanical_matrix_plan.json', plan)
    return dict(plan=str(output/'mechanical_matrix_plan.json'), sha256=sha256(output/'mechanical_matrix_plan.json'),
        new_arms=len(arms)-len(reuse), baseline_reused=True, completed_arm_reused=bool(reuse),
        estimated_new_raw_bytes_upper_order=2000000)


def observe_profiles(model, raw, record):
    with np.load(raw, allow_pickle=False) as f:
        times = f['time_s']; values = f['diagnostic_coordinates_NOT_OP']; stages = f['completed_stage']
    initial = model.initial_state(); energy0 = model.independent_inventory(initial)
    independent = []; forces = []; elastic = []; slack = []; material_mismatch = []; geometry = []; product = []
    for y in values:
        p = model.unpack(y); m = model.mechanics(p['xa'], p['xr'])
        external = y[model.slices['ledgers']][:3].sum()+float(y[model.slices['cold_reservoir_heat']][0])
        independent.append(model.independent_inventory(y)-energy0-external)
        forces.append([m['sigma_a_Pa'], m['sigma_r_Pa']])
        elastic.append(m['elastic_a_J'].sum()+m['elastic_r_J'].sum())
        slack.append(m['slack_total_m']); material_mismatch.append(m['displacement_residual_m'])
        geometry.append(m['geometric_constraint_residual_m']); product.append(m['force_slack_product_N_m'])
    np.testing.assert_array_equal(values[0], initial)
    forces = np.asarray(forces); elastic = np.asarray(elastic); slack = np.asarray(slack)
    final_p = model.unpack(values[-1]); first_p = model.unpack(initial)
    peaks = record['maximum_online_numerical_residuals']
    checks = dict(initial_coordinates_exact=True,
        original_online_energy_budget=peaks['net_energy_residual_J'] <= 1e-8,
        original_online_mass_budget=peaks['SE_mass_residual_kg'] <= 1e-15,
        independently_saved_SE_mass=max(abs(values[:, model.slices['buffer_mass_change']].sum(axis=1))) <= 1e-15,
        independent_physical_temperature_elastic_energy=max(abs(np.asarray(independent))) <= 1e-8,
        original_phase_interval=record['phase_range_all_accepted_steps'][0] >= -1e-10
            and record['phase_range_all_accepted_steps'][1] <= 1+1e-10,
        all_stage_coordinates_persistent=all(r['state_bitwise_unchanged'] for r in record['stage_transitions']),
        force_balance=peaks['force_residual_N'] <= 1e-8,
        geometric_constraint=max(abs(np.asarray(geometry))) <= 1e-12)
    if model.force_mode == 'unilateral_tension':
        checks.update(no_compressive_force=forces.min() >= 0., slack_complementarity=max(abs(np.asarray(product))) <= 1e-12)
    checks = {key: bool(value) for key, value in checks.items()}
    sums = sum(np.asarray(row['integrated_metrics_Gauss5']) for row in record['cycle_observations'])
    duration = record['completed_time_s']; mass = model.c['solid_mass_kg']['SE']
    pre_blow = []
    for cycle in (1, 2):
        for stage, tick in ((1, 3.5), (3, 8.5)):
            selected = np.flatnonzero((times == 10*(cycle-1)+tick) & (stages == stage))
            if len(selected) != 1:
                raise ValueError('Missing unique actual stage endpoint')
            p = model.unpack(values[selected[0]])
            pre_blow.append(dict(cycle=cycle, before_stage=stage+1,
                SMA_xM_min_mean_max=[float(np.min(p['xa'])), float(np.mean(p['xa'])), float(np.max(p['xa']))],
                SE_xM_min_mean_max=[float(np.min(p['xr'])), float(np.mean(p['xr'])), float(np.max(p['xr']))]))
    return dict(cold_structural_scope_checks=checks, cold_structural_scope_pass=all(checks.values()),
        saved_energy_residual_max_J=float(max(abs(np.asarray(independent)))),
        saved_SE_mass_residual_max_kg=float(max(abs(values[:, model.slices['buffer_mass_change']].sum(axis=1)))),
        SMA_stress_range_MPa=[float(forces[:, 0].min()/1e6), float(forces[:, 0].max()/1e6)],
        SE_stress_range_MPa=[float(forces[:, 1].min()/1e6), float(forces[:, 1].max()/1e6)],
        saved_elastic_energy_range_J=[float(elastic.min()), float(elastic.max())],
        saved_slack_max_m=float(slack.max()), saved_slack_sample_count=int(np.count_nonzero(slack)),
        old_material_displacement_mismatch_max_m=float(max(abs(np.asarray(material_mismatch)))),
        geometric_constraint_residual_max_m=float(max(abs(np.asarray(geometry)))),
        force_slack_product_max_N_m=float(max(abs(np.asarray(product)))),
        signed_external_cold_source_heat_J=float(values[-1, model.slices['cold_reservoir_heat']][0]),
        diagnostic_window_cycles=[1, 2], diagnostic_window_seconds=duration,
        diagnostic_Eq9_K=float((sums[0]-sums[1])/duration),
        diagnostic_Eq10_W=float(sums[2]/duration), diagnostic_SCP_W_g=float(sums[2]/duration/mass/1000),
        diagnostic_caloric_advective_W=float(sums[3]/duration),
        metric_cp_J_kgK=record['metric_cp_J_kgK'],
        metric_Gauss3_minus_5_absolute_max_vector=np.max(abs(np.asarray([
            row['metric_quadrature_difference'] for row in record['cycle_observations']])), axis=0).tolist(),
        solid_temperature_initial_range_K=[float(min(first_p['Ta'].min(), first_p['Tr'].min())),
            float(max(first_p['Ta'].max(), first_p['Tr'].max()))],
        final_SMA_T_range_K=[float(final_p['Ta'].min()), float(final_p['Ta'].max())],
        final_SE_T_range_K=[float(final_p['Tr'].min()), float(final_p['Tr'].max())],
        before_blow_phase_observations_not_new_universal_gates=pre_blow,
        long_chain_seed_qualified=False, periodic_steady_state=False,
        slack_beam_stroke_trajectory_available=False,
        material_parameters_identified=False, pressure_pump_hardware_qualified=False,
        all_mechanism_gates_evaluated=False, production_recovery_allowed=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False)


def run_arm(plan, arm, settings, output):
    if sha256(Path(settings['contract_path'])) != settings['contract_sha256']:
        raise ValueError('Changed arm contract')
    c = read(Path(settings['contract_path'])); model = reconstruct_ablation(c)
    if c != ablation_contract(read(Path(plan['base_contract_path'])), *ARMS[arm]):
        raise ValueError('An arm changed inputs outside its registered structural factor')
    output.mkdir(exist_ok=False)
    record = dict(schema='heatdrive_ecc_mechanical_arm_execution_v1', collection_complete=False,
        arm=arm, execution_commit=commit(), source_sha256=sources(), runtime=runtime(),
        contract_path=settings['contract_path'], contract_sha256=settings['contract_sha256'],
        network_contract=c, coordinate_slices={k: [s.start, s.stop] for k, s in model.slices.items()},
        metric_cp_J_kgK=plan['metric_cp_J_kgK'],
        checkpoint_saved=False, full_step_history_saved=False, complete_state_imported=False,
        all_mechanism_gates_evaluated=False, production_recovery_allowed=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False)
    write(output/'mechanical_arm_plan.json', record)
    begin = time.perf_counter()
    try:
        integrals = np.zeros((2, 2, 6)); compensation = np.zeros_like(integrals)
        quadratures = [np.polynomial.legendre.leggauss(n) for n in (3, 5)]
        with (output/'completed_stage_observations.jsonl').open('x', encoding='utf-8') as stream:
            def stage_sink(row):
                stream.write(json.dumps(row, allow_nan=False)+'\n'); stream.flush()

            def step_sink(cycle, stage, left, right, dense):
                middle, half = (left+right)/2, (right-left)/2
                for j, (nodes, weights) in enumerate(quadratures):
                    values = np.asarray([metrics(model, dense(middle+half*x), stage, plan['metric_cp_J_kgK']) for x in nodes])
                    increment = half*(weights@values)-compensation[cycle-1, j]
                    total = integrals[cycle-1, j]+increment
                    compensation[cycle-1, j] = (total-integrals[cycle-1, j])-increment
                    integrals[cycle-1, j] = total
            profiles, result = simulate(model, 2, .005, 1e-8, stage_sink, step_sink)
        for j, row in enumerate(result['cycle_observations']):
            row['integrated_metrics_Gauss3'] = integrals[j, 0].tolist()
            row['integrated_metrics_Gauss5'] = integrals[j, 1].tolist()
            row['metric_quadrature_difference'] = (integrals[j, 0]-integrals[j, 1]).tolist()
        raw = output/'selected_mechanical_profiles.npz'; np.savez_compressed(raw, **profiles)
        record.update(result, collection_complete=True, wall_seconds=time.perf_counter()-begin,
            raw=dict(file=raw.name, sha256=sha256(raw), bytes=raw.stat().st_size))
        write(output/'mechanical_arm_execution.json', record)
        review = observe_profiles(model, raw, record)
        write(output/'mechanical_arm_review.json', review)
        if not review['cold_structural_scope_pass']:
            raise RuntimeError('Structural arm failed its stated numerical/mechanical scope; inspect the retained review')
        return dict(output=str(output), execution_sha256=sha256(output/'mechanical_arm_execution.json'),
            raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size, wall_seconds=record['wall_seconds'],
            review_sha256=sha256(output/'mechanical_arm_review.json'), **review)
    except Exception:
        record.update(error_traceback=traceback.format_exc(), wall_seconds=time.perf_counter()-begin)
        write(output/'FAILED_DO_NOT_RESUME.json', record)
        raise


def execute(plan_path):
    plan = read(plan_path); output = plan_path.parent
    if plan['source_sha256'] != sources() or plan['runtime'] != runtime():
        raise ValueError('Execution differs from the pre-registered source/runtime')
    if sha256(Path(plan['base_contract_path'])) != plan['base_contract_sha256']:
        raise ValueError('Changed base contract')
    base = read(Path(plan['base_contract_path']))
    for path, expected in base['input_sha256'].items():
        if sha256(Path(path)) != expected:
            raise ValueError('Changed construction input: '+path)
    if (plan['cycles'] != 2 or plan['max_step_s'] != .005 or plan['rtol'] != 1e-8
            or set(plan['arms']) != set(ARMS)):
        raise ValueError('Changed matrix design')
    old, raw = checked_baseline(Path(plan['baseline_execution_path']).parent, base)
    marker = output/'MATRIX_EXECUTION_STARTED.json'
    write(marker, dict(execution_commit=commit(), plan_sha256=sha256(plan_path), runtime=runtime()))
    baseline_model = reconstruct_ablation(ablation_contract(base, 'bilateral_signed', 'sensible_only'))
    result = dict(schema='heatdrive_ecc_mechanical_matrix_review_v1', collection_complete=False,
        plan_path=str(plan_path), plan_sha256=sha256(plan_path), execution_commit=commit(), arms={})
    begin = time.perf_counter()
    try:
        baseline = observe_profiles(baseline_model, raw, old)
        if not baseline['cold_structural_scope_pass']:
            raise ValueError('Frozen baseline no longer meets its limited numerical scope')
        result['arms']['signed_sensible_REUSED'] = dict(output=str(raw.parent),
            execution_sha256=BASE_EXECUTION_SHA, raw_sha256=BASE_RAW_SHA, new_computation=False, **baseline)
        for name, settings in plan['arms'].items():
            reused = plan.get('completed_arm_reuse', {}).get(name)
            if reused is None:
                result['arms'][name] = run_arm(plan, name, settings, output/name)
            else:
                for path_key, hash_key in (('execution_path', 'execution_sha256'), ('raw_path', 'raw_sha256'),
                        ('original_plan_path', 'original_plan_sha256'), ('original_failure_path', 'original_failure_sha256'),
                        ('review_path', 'review_sha256')):
                    if sha256(Path(reused[path_key])) != reused[hash_key]:
                        raise ValueError('Changed completed-arm recovery evidence: '+path_key)
                evidence, review = completed_arm(Path(reused['root']), read(Path(settings['contract_path'])))
                if review != read(Path(reused['review_path'])):
                    raise ValueError('Completed-arm readback is not reproducible')
                result['arms'][name] = dict(output=evidence['root'], new_computation=False,
                    execution_sha256=evidence['execution_sha256'], raw_sha256=evidence['raw_sha256'],
                    raw_bytes=evidence['raw_bytes'], review_sha256=reused['review_sha256'],
                    original_execution_commit=evidence['original_execution_commit'],
                    reuse_reason='Completed physical C2 passed readback after report-only NumPy-bool serialization repair', **review)
        result.update(collection_complete=True, wall_seconds=time.perf_counter()-begin,
            same_input_structural_factorial_completed=True,
            new_arm_raw_bytes=sum(result['arms'][name]['raw_bytes'] for name in ARMS
                if result['arms'][name].get('new_computation', True)),
            periodic_or_Table4_qualification=False, no_selection_by_target_metric=True,
            next_step='Review contact and elastic effects separately; no automatic long-chain promotion')
        write(output/'mechanical_matrix_review.json', result)
        columns = ['arm', 'diagnostic_Eq9_K', 'diagnostic_Eq10_W', 'diagnostic_SCP_W_g',
            'saved_slack_max_m', 'saved_energy_residual_max_J', 'old_material_displacement_mismatch_max_m',
            'geometric_constraint_residual_max_m', 'cold_structural_scope_pass']
        with (output/'mechanical_matrix_summary.csv').open('x', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=columns); writer.writeheader()
            for name, row in result['arms'].items():
                writer.writerow(dict(arm=name, **{key: row[key] for key in columns[1:]}))
        print(json.dumps(dict(output=str(output), collection_complete=True,
            new_arms=len(ARMS)-len(plan.get('completed_arm_reuse', {})), baseline_reused=True,
            completed_arm_reused=bool(plan.get('completed_arm_reuse')), wall_seconds=result['wall_seconds'],
            new_raw_bytes=result['new_arm_raw_bytes'], review_sha256=sha256(output/'mechanical_matrix_review.json'),
            all_mechanism_gates_evaluated=False, Table4_reproduction_claim=False)))
    except Exception:
        result.update(error_traceback=traceback.format_exc(), wall_seconds=time.perf_counter()-begin)
        write(output/'FAILED_MATRIX_NO_AUTOMATIC_RETRY.json', result)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    pre = sub.add_parser('prepare')
    for key in ('contract', 'baseline-root', 'output'):
        pre.add_argument('--'+key, type=Path, required=True)
    pre.add_argument('--reuse-completed-arm', type=Path)
    run = sub.add_parser('execute'); run.add_argument('--plan', type=Path, required=True)
    a = parser.parse_args()
    if a.action == 'prepare':
        print(json.dumps(prepare(a.contract.resolve(), a.baseline_root.resolve(), a.output.resolve(),
            a.reuse_completed_arm.resolve() if a.reuse_completed_arm else None)))
    else:
        execute(a.plan.resolve())
