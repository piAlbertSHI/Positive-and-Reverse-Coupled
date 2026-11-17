"""Continue a qualified explicit-reference checkpoint with bounded storage.

Stop on ten consecutive thermal periodic pairs, not on a timer. This never
qualifies native pressure/piston/pump physics or paired Table4 reproduction.
"""
import argparse
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, fingerprint, read_checkpoint, write_checkpoint
from HeatDriveECC_CaloricPeriodicity import CubicPhaseCycles, observed_cycle, observed_drift
from HeatDriveECC_CurrentCaloricMetrics import metrics
from Qualify_HeatDriveECC_CaloricRestart import legacy_boundary, write, save_profiles
from Review_HeatDriveECC_CurrentCaloric import read
from Run_HeatDriveECC_CaloricCycle import simulate


def verify_recovery_clearance(path, checkpoint, checkpoint_sha256, qualification_sha256):
    if path is None: raise ValueError('An interrupted run requires explicit checked recovery clearance')
    clearance = read(path)
    if (clearance['schema'] != 'heatdrive_ecc_caloric_observation_recovery_v1'
            or clearance['checkpoint_sha256'] != checkpoint_sha256
            or clearance['qualification_sha256'] != qualification_sha256
            or not clearance['clock_only_reproduction_passed']
            or clearance['physical_source_or_numerical_policy_changed']
            or clearance['scientific_thresholds_changed']):
        raise ValueError('Unapproved interrupted-run recovery')
    failure_path = Path(clearance['failure_record_path']); history_path = Path(clearance['cycle_history_path'])
    if sha256(failure_path) != clearance['failure_record_sha256'] or sha256(history_path) != clearance['cycle_history_sha256']:
        raise ValueError('Interrupted-run evidence changed')
    failure = read(failure_path)
    if ('observed_cycle' not in failure['error_traceback']
            or 'Need all actual 50ms cycle observations' not in failure['error_traceback']):
        raise ValueError('This clearance covers only the diagnosed near-endpoint observation error')
    latest = failure['last_verified_checkpoint']
    last_row = json.loads(history_path.read_text(encoding='utf-8').splitlines()[-1])
    if (Path(latest['path']).resolve() != checkpoint.resolve() or latest['sha256'] != checkpoint_sha256
            or last_row['latest_checkpoint']['sha256'] != checkpoint_sha256
            or last_row['cycle'] != latest['completed_cycles']):
        raise ValueError('Only the explicitly last verified cycle may be recovered')
    return clearance


def verify_completed_source(path, expected_sha256, checkpoint_sha256, qualification_sha256):
    if path is None or expected_sha256 is None or sha256(path) != expected_sha256:
        raise ValueError('Completed-source recovery requires the frozen execution-record hash')
    record = read(path)
    if (record['schema'] != 'heatdrive_ecc_caloric_steady_continuation_v1'
            or not record['collection_complete'] or record['natural_exit_code'] != 0
            or record['production_recovery_allowed'] or record['qualification_sha256'] != qualification_sha256
            or record['latest_checkpoint']['sha256'] != checkpoint_sha256
            or record['cycle_reviews'][-1]['latest_checkpoint']['sha256'] != checkpoint_sha256):
        raise ValueError('Checkpoint is not the last verified completed-source state')
    return record


def load_qualified(proof_path, override=None, override_sha256=None, recovery_clearance=None,
                   completed_source=None, completed_source_sha256=None):
    proof = read(proof_path)
    if (proof['schema'] != 'heatdrive_ecc_caloric_restart_qualification_v1'
            or not proof['collection_complete'] or not proof['qualification_pass']
            or not all(proof['checks'].values()) or proof['production_recovery_allowed']
            or (proof_path.parent/'FAILED_DO_NOT_RESUME.json').exists()):
        raise ValueError('No completed passing explicit restart qualification')
    for name, value in fingerprint().items():
        if proof['source_sha256'][name] != value: raise ValueError('Changed qualified integration/core source')
    legacy = Path(proof['legacy_execution_path'])
    if sha256(legacy) != proof['legacy_execution_sha256'] or sha256(Path(proof['review_path'])) != proof['review_sha256']:
        raise ValueError('Changed approved legacy source or review')
    e, model, _ = legacy_boundary(legacy.parent, Path(proof['review_path']))
    if e['contract_sha256'] != proof['contract_sha256']: raise ValueError('Changed physical contract')
    source = proof['qualified_checkpoint']
    completed = None
    if override is not None:
        if override_sha256 is None: raise ValueError('Recovery checkpoint needs an exact hash')
        if completed_source is not None:
            if recovery_clearance is not None: raise ValueError('Choose completed or interrupted-source recovery')
            completed = verify_completed_source(completed_source, completed_source_sha256, override_sha256, sha256(proof_path))
        else:
            verify_recovery_clearance(recovery_clearance, override, override_sha256, sha256(proof_path))
        source = dict(path=str(override), sha256=override_sha256)
    state, meta = read_checkpoint(Path(source['path']), model, proof['contract_sha256'], source['sha256'])
    if override is not None and meta['origin'].get('qualification_decision_sha256') != sha256(proof_path):
        raise ValueError('Recovery checkpoint belongs to another qualification epoch')
    if completed is not None and (state['completed_cycles'] != completed['result']['cycles']
            or state['time_s'] != completed['result']['completed_time_s']):
        raise ValueError('Completed-source clock does not match the checkpoint')
    if state['numerical_policy']['rtol'] != 1e-8 or state['numerical_policy']['max_step_s'] != .005:
        raise ValueError('The qualified continuation does not authorize a numerical-policy change')
    previous = None
    if override is None:
        raw = proof['raw']
        if sha256(Path(raw['path'])) != raw['sha256']: raise ValueError('Changed qualification observation')
        with np.load(raw['path'], allow_pickle=False) as data:
            previous = observed_cycle(model, data['time_s'], data['diagnostic_coordinates_NOT_OP'], state['time_s'])
        if not np.array_equal(previous[-1], state['state']): raise ValueError('Checkpoint and its actual final observation differ')
    return proof, e, model, state, source, previous


def run(args):
    if args.output.exists(): raise FileExistsError('Never overwrite a continuation run')
    if not 30 <= args.max_cycles <= 120: raise ValueError('Require a bounded absolute target between C30 and C120')
    proof, e, model, state, source, previous = load_qualified(args.qualification, args.checkpoint, args.checkpoint_sha256,
        args.recovery_clearance, args.completed_source, args.completed_source_sha256)
    if state['completed_cycles'] >= args.max_cycles: raise ValueError('Target must advance the actual reference cycle')
    provenance = execution_provenance((Path(__file__).name, 'HeatDriveECC_CaloricPeriodicity.py',
        'HeatDriveECC_CurrentCaloricMetrics.py', 'Qualify_HeatDriveECC_CaloricRestart.py'))
    args.output.mkdir(parents=True)
    record = dict(provenance, schema='heatdrive_ecc_caloric_steady_continuation_v1', collection_complete=False,
        qualification_path=str(args.qualification), qualification_sha256=sha256(args.qualification),
        recovery_clearance_path=str(args.recovery_clearance) if args.recovery_clearance else None,
        recovery_clearance_sha256=sha256(args.recovery_clearance) if args.recovery_clearance else None,
        completed_source_path=str(args.completed_source) if args.completed_source else None,
        completed_source_sha256=args.completed_source_sha256,
        source_checkpoint=source, source_completed_cycles=state['completed_cycles'], source_time_s=state['time_s'],
        contract_path=proof['contract_path'], contract_sha256=proof['contract_sha256'], network_contract=e['network_contract'],
        coordinate_slices=e['coordinate_slices'], max_absolute_cycles=args.max_cycles,
        numerical_policy=state['numerical_policy'], numerical_low_parts_preserved=True,
        physical_ledger_coordinates_preserved=True, cold_anchor_preserved=True,
        metric_names=e['metric_names'], metric_cp_J_kgK=e['metric_cp_J_kgK'],
        checkpoint_policy='Only latest completed, numerical-budget-passing cycle; atomic replacement with parent SHA',
        raw_policy='All stage endpoints plus rolling final-two-cycle 50ms observations; no full-step disk history',
        periodicity_scope='97 temperature 50ms samples, 42 phase cubic-interpolant extrema, individual mass coordinates; no hydraulic or engineering gates',
        stop_rule='Ten consecutive passing thermal periodic pairs with common ten-cycle metric window',
        material_parameters_identified=False, full_EOS_equivalence=False,
        all_engineering_mechanism_gates_evaluated=False, production_recovery_allowed=False,
        qualified_outer_solve_allowed=False, paired_Table4_reproduction_claim=False)
    write(args.output/'continuation_plan.json', record)
    begin = time.perf_counter(); rows = []; streak = 0; last_verified = dict(source)
    latest_digest = None
    columns = np.r_[np.arange(*model.slices['phase_a'].indices(model.size)), np.arange(*model.slices['phase_r'].indices(model.size))]
    phase_observer = CubicPhaseCycles(columns)
    nodes = [np.polynomial.legendre.leggauss(order) for order in (3, 5)]
    integrals, compensation = np.zeros((2, 6)), np.zeros((2, 6))
    try:
        with (args.output/'completed_cycles.jsonl').open('x', encoding='utf-8') as stream:
            def step_sink(cycle, stage, start, end, dense):
                phase_observer.observe((cycle-1)*10., start, end, dense)
                middle, half = (start+end)/2, (end-start)/2
                for j, (x, weights) in enumerate(nodes):
                    values = np.array([metrics(model, dense(middle+half*q), stage, e['metric_cp_J_kgK']) for q in x])
                    delta = half*(weights@values)-compensation[j]
                    total = integrals[j]+delta
                    compensation[j] = (total-integrals[j])-delta; integrals[j] = total

            def cycle_sink(boundary):
                nonlocal previous, streak, last_verified, latest_digest
                current, clock_selection = observed_cycle(model, boundary['time_grid_s'], boundary['coordinate_grid'], boundary['time_s'], return_selection=True)
                drift = observed_drift(model, previous, current) if previous is not None else None
                dense = phase_observer.finish()
                passes = bool(drift is not None and drift['sampled_thermal_periodic_subset_pass']
                    and dense is not None and dense['max_phase_difference'] <= 1e-4)
                streak = streak+1 if passes else 0
                last_verified = write_checkpoint(args.output/'latest_cycle_checkpoint.npz', model, proof['contract_sha256'], boundary,
                    dict(qualification_decision_sha256=sha256(args.qualification), source_checkpoint_sha256=source['sha256'],
                        passing_thermal_periodic_pair=passes, role='explicit_reference_only'), latest_digest)
                latest_digest = last_verified['sha256']
                row = dict(cycle=boundary['completed_cycles'], time_s=boundary['time_s'], sampled_drift=drift,
                    observation_clock_selection=clock_selection,
                    full_cubic_phase_comparison=dense, thermal_periodic_pair_pass=passes,
                    consecutive_passing_thermal_pairs=streak, integrated_metrics_Gauss3=integrals[0].tolist(),
                    integrated_metrics_Gauss5=integrals[1].tolist(), numerical_residuals=boundary['maximum_online_numerical_residuals'],
                    latest_checkpoint=last_verified, wall_seconds=time.perf_counter()-begin)
                stream.write(json.dumps(row, allow_nan=False)+'\n'); stream.flush()
                rows.append(row); previous = current
                integrals[:] = 0.; compensation[:] = 0.
                return streak >= 10

            profiles, result = simulate(model, args.max_cycles, .005, 1e-8, step_sink=step_sink,
                resume=state, cycle_sink=cycle_sink, rolling_samples=True)
        raw = save_profiles(args.output/'selected_continuation_profiles.npz', profiles)
        thermal_pass = streak >= 10
        window = rows[-10:]
        q5 = np.sum([row['integrated_metrics_Gauss5'] for row in window], axis=0)
        q3 = np.sum([row['integrated_metrics_Gauss3'] for row in window], axis=0)
        duration = 10*len(window)
        metric = dict(window_cycles=[window[0]['cycle'], window[-1]['cycle']], window_duration_s=duration,
            Eq9_lift_K=float((q5[0]-q5[1])/duration), Eq10_power_W=float(q5[2]/duration),
            Eq10_SCP_W_g=float(q5[2]/duration/(model.c['solid_mass_kg']['SE']*1000)),
            caloric_advective_power_W=float(q5[3]/duration), cold_load_link_sensor_W=float(q5[4]/duration),
            positive_SHEX_heat_W=float(q5[5]/duration), Gauss3_minus_5_average=((q3-q5)/duration).tolist(),
            thermal_periodic_ten_cycle_subset=thermal_pass, system_COP_or_Table4_qualified=False)
        record.update(collection_complete=True, natural_exit_code=0, result=result, cycle_reviews=rows,
            raw=raw, latest_checkpoint=last_verified, wall_seconds=time.perf_counter()-begin,
            thermal_periodic_ten_cycle_subset=thermal_pass,
            stop_reason='ten_consecutive_thermal_periodic_pairs' if thermal_pass else 'maximum_absolute_reference_cycle',
            metric_window=metric)
        write(args.output/'continuation_execution.json', record)
        print(json.dumps(dict(collection_complete=True, natural_exit_code=0, actual_total_reference_cycles=result['cycles'],
            segment_cycles=result['cycles']-state['completed_cycles'], thermal_periodic_ten_cycle_subset=thermal_pass,
            stop_reason=record['stop_reason'], wall_seconds=record['wall_seconds'], raw_bytes=raw['bytes'],
            last_sampled_drift=rows[-1]['sampled_drift'], last_full_cubic_phase=rows[-1]['full_cubic_phase_comparison'],
            metrics=metric, latest_checkpoint=last_verified, production_recovery_allowed=False)))
    except Exception:
        record.update(error_traceback=traceback.format_exc(), last_verified_checkpoint=last_verified,
            wall_seconds=time.perf_counter()-begin)
        write(args.output/'FAILED_DO_NOT_RESUME.json', record)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qualification', type=Path, required=True); p.add_argument('--output', type=Path, required=True)
    p.add_argument('--max-cycles', type=int, default=120)
    p.add_argument('--checkpoint', type=Path); p.add_argument('--checkpoint-sha256')
    p.add_argument('--recovery-clearance', type=Path)
    p.add_argument('--completed-source', type=Path); p.add_argument('--completed-source-sha256')
    a = p.parse_args(); a.output = a.output.resolve(); a.qualification = a.qualification.resolve()
    run(a)
