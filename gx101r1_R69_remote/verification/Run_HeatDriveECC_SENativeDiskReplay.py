"""Compare shorter native solver sessions with a completed full-cycle trace."""
import argparse
from pathlib import Path
from time import perf_counter

import numpy as np

from Review_HeatDriveECC_SECompliantCycle import evaluate_cycle
from Review_HeatDriveECC_SEEndpointCost import checked_logging, checked_packets, compare
from Review_HeatDriveECC_SEPrechargedRestoreProbe import DT, GROUPS, _candidate, check_execution, checked_slice
from Review_HeatDriveECC_SEWarmBridge import all_bitwise, checked_source
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import (
    Chain, info, local_cycle, run_worker, sha256, verify_protected,
)


ARM = 'chain_replay'
EXECUTION = 'ecc_se_native_disk_replay_execution_v1'
CANDIDATE = 'QUARANTINE_native_replay_operating_point.mat'


def registration(path, digest):
    plan = verified(path, digest)
    job = verified(Path(plan['source_job_path']), plan['source_job_sha256'])
    edges = plan['segment_ticks']
    if (plan['schema'] != 'ecc_se_native_disk_replay_registration_v1'
            or plan['physical_change_allowed'] or plan['production_recovery_allowed']
            or job['schema'] != 'ecc_se_native_chain_cycle_job_v1' or job['production_recovery_allowed']
            or len(edges) != 4 or any(type(t) is not int for t in edges)
            or [edges[0], edges[-1]] != job['cycle_ticks']
            or any(not 2500 <= b-a <= 4000 for a, b in zip(edges, edges[1:]))):
        raise ValueError('Not a registered three-piece replay of a completed native cycle')
    chain = Chain(Path(job['chain_registration_path']), job['chain_registration_sha256'])
    ext = job.get('extension')
    if ext:
        chain.allow_extension(Path(ext['path']), ext['sha256'])
    parent = info(Path(job['parent_review_path']), job['parent_review_sha256'])
    anchor = info(Path(plan['reference_review_path']), plan['reference_review_sha256'])
    previous = chain.read_passed(parent, job['target_cycle']-1)
    target = chain.read_passed(anchor, job['target_cycle'])
    r0, e0, *_ = previous
    r, e, *_ = target
    checked_source(e, e['source'], Path(parent['path']), parent['sha256'], r0, e0,
                   r0['candidate_sha256'], edges[0])
    if (r['registration_sha256'] != plan['source_job_sha256'] or
            r['execution_sha256'] != plan['reference_execution_sha256'] or
            r['parent_review_sha256'] != parent['sha256'] or
            r0['candidate_sha256'] != plan['source_operating_point_sha256'] or
            checked_logging(e, True) != checked_logging(e0, True) or e['sim_wall_s'] <= 0):
        raise ValueError('Replay reference is not the exact accepted trajectory from this source OP')
    return chain, job, edges, parent, previous, target


def stitch(pieces, edges):
    """Keep one copy of each exact seam sample; no interpolation or clock rebasing here."""
    if not pieces or len(pieces) != len(edges)-1:
        raise ValueError('Incomplete window coverage')
    out = {}
    pairs = list(zip(edges, edges[1:]))
    for name in GROUPS:
        out[name] = group = {}
        keys = pieces[0][name].keys()
        if any(p[name].keys() != keys for p in pieces):
            raise ValueError('Observation identities changed between pieces')
        for key in keys:
            rows = [p[name][key] for p in pieces]
            for row, (a, b) in zip(rows, pairs):
                checked_slice(row['time_s'], a, b)
            modes = {(r['unit'], r['values'].shape[1]) for r in rows}
            if len(modes) != 1 or any(not np.array_equal(
                    a['values'][-1].view(np.uint64), b['values'][0].view(np.uint64))
                    for a, b in zip(rows, rows[1:])):
                raise ValueError('Nonidentical duplicate seam observation: '+str(key))
            time = np.concatenate([r['time_s'][int(k>0):] for k, r in enumerate(rows)])
            checked_slice(time, edges[0], edges[-1])
            group[key] = dict(rows[0], time_s=time, values=np.concatenate(
                [r['values'][int(k>0):] for k, r in enumerate(rows)], axis=0))
    return out


def examine(chain, original, execution, e, piece_job, job_sha, window, parent, previous):
    r0, e0 = previous[:2]
    ref, d, *_ = chain.reference
    check_execution(e, chain.base, ref, d, job_sha, *window, EXECUTION, True,
                    command_horizons=original['absolute_command_horizons_s'])
    src = e['source']
    req = dict(prefix_review_sha256=parent['sha256'], prefix_execution_sha256=r0['execution_sha256'],
               prefix_process_pid=e0['process_pid'], operating_point_sha256=r0['candidate_sha256'],
               snapshot_s=window[0]*DT)
    if (e['arm'] != ARM or e['replay_piece_index'] != piece_job['segment_index'] or e['snapshot_error'] or
            e['replay_registration_sha256'] != piece_job['replay_registration_sha256'] or
            e['replay_reference_execution_sha256'] != original['frozen_execution_sha256'] or
            e['command_extension'] != original['command_extension'] or
            e['SMA_reset_command'] != original['SMA_reset_command'] or
            e['process_pid'] in (e0['process_pid'], original['process_pid']) or
            checked_logging(e, True) != checked_logging(original, True) or
            any(src[k] != v for k, v in req.items()) or
            Path(src['prefix_review_path']).resolve() != Path(parent['path']) or
            Path(src['operating_point_path']).resolve() != Path(e0['candidate']['path']).resolve() or
            sha256(Path(src['operating_point_path'])) != src['operating_point_sha256']):
        raise ValueError('Replay changed the forcing, solver contract, or last verified Operating Point')
    sha = _candidate(e, execution, window[1]*DT, CANDIDATE, require_nonzero_pi=False)
    return checked_packets(e, execution, window), sha


def run(args):
    begun = perf_counter()
    chain, orig_job, edges, parent, previous, gold = registration(args.registration, args.registration_sha256)
    original_parent = parent
    initial_review = previous[0]
    gr, raw_e, gold_packets, _ = gold
    baseline = dict(raw_e, frozen_execution_sha256=gr['execution_sha256'])
    root = args.output.resolve()
    root.mkdir()
    records = []
    packets = []
    status = 'execution_or_audit_error'
    error = None
    physics = None
    last_started = None
    try:
        for k, window in enumerate(zip(edges, edges[1:]), 1):
            case = root/f'piece_{k:02d}'
            case.mkdir()
            last_started = k
            job = dict(schema='ecc_se_native_disk_replay_piece_v1', segment_index=k,
                       replay_registration_path=str(args.registration.resolve()),
                       replay_registration_sha256=args.registration_sha256,
                       parent_review_path=parent['path'], parent_review_sha256=parent['sha256'],
                       production_recovery_allowed=False)
            job_path = case/'job.json'
            write(job_path, job)
            job_sha = sha256(job_path)
            print(f'NATIVE_DISK_REPLAY C{orig_job["target_cycle"]} piece {k}/3 {window[0]*DT:.3f}..{window[1]*DT:.3f}', flush=True)
            started = perf_counter()
            end = run_worker(args.matlab, case, ARM, job_path, job_sha)
            worker_wall = perf_counter()-started
            execution = case/ARM/(ARM+'_execution.json')
            if Path(end['file']).resolve() != execution or end['arm'] != ARM or not end['collection_complete']:
                raise ValueError('Unexpected worker identity or incomplete capture')
            e = verified(execution, end['sha256'])
            data, candidate = examine(chain, baseline, execution, e, job, job_sha, window, parent, previous)
            comparisons = compare(gold_packets, data, *window, origin=edges[0])
            exact = all_bitwise(comparisons)
            review = dict(schema='ecc_se_native_disk_replay_piece_readback_v1', segment_index=k,
                          absolute_ticks=list(window), replay_registration_sha256=args.registration_sha256,
                          registration_sha256=job_sha, parent_review_sha256=parent['sha256'],
                          execution_path=str(execution), execution_sha256=end['sha256'], process_pid=e['process_pid'],
                          source_operating_point_sha256=e['source']['operating_point_sha256'],
                          candidate_sha256=candidate, matches_archived_reference_bitwise=exact,
                          packet_comparisons=comparisons, may_enter_next_replay_piece=exact and k<3,
                          worker_including_IO_wall_s=worker_wall, sim_wall_s=e['sim_wall_s'],
                          vendor_wall_s=e['vendor_wall_s'], production_recovery_allowed=False)
            link = case/'piece_readback.json'
            write(link, review)
            records.append(info(link))
            if not exact:
                status = 'piece_fidelity_rejected'
                raise ValueError(f'Piece {k} observation differs from archived C{orig_job["target_cycle"]}')
            if k<3:
                parent = records[-1]
                previous = review, e
            packets.append(data)
        state = e['public_terminal_state_comparison']
        if (state['groups'] != 73 or state['bitwise_groups'] != 73 or state['private_state_bytes_compared'] or
                state['different_groups'] or state['reference_candidate_sha256'] != gr['candidate_sha256']):
            status = 'terminal_state_fidelity_rejected'
            raise ValueError('Terminal public native state differs from the accepted archive')
        joined = stitch(packets, edges)
        ref, d, plan, init, design, liquid = chain.reference
        record, _ = evaluate_cycle(ref, local_cycle(d, joined), plan, init, design, liquid,
                                  cold_start=False, expected_hex_routes=chain.routes)
        gates = dict(record['check_results'],
                     diagnostic_pressure_dose_peak=record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
                     verified_independent_entry_exact=all_bitwise(compare(
                         gold_packets, joined, edges[0], edges[-1], origin=edges[0])))
        physics = dict(absolute_ticks=edges, unique_cycle_samples=edges[-1]-edges[0]+1,
                       duplicated_seam_samples_removed=len(edges)-2, original_frozen_cycle_gates=gates,
                       public_terminal_state_comparison=state,
                       transient_EQ9_EQ10=record['transient_EQ9_EQ10'], energy_boundaries=record['energy_boundaries'])
        if gates != gr['diagnostic_gates'] or not all(gates.values()):
            status = 'original_physical_checks_rejected'
            raise ValueError('Reassembled replay did not reproduce the accepted original physical checks')
        status = 'fidelity_confirmed'
    except Exception as problem:
        error = str(problem)
    try:
        verify_protected(chain.protected)
        for review in (gr, initial_review):
            observed = verified(Path(review['execution_path']), review['execution_sha256'])
            if sha256(Path(observed['candidate']['path'])) != review['candidate_sha256']:
                raise ValueError('Previously verified Operating Point changed')
    except Exception as problem:
        status, error = 'protected_evidence_changed', str(problem)
    elapsed = perf_counter()-begun
    passed = status == 'fidelity_confirmed'
    final = dict(schema='ecc_se_native_disk_replay_closeout_v1', status=status, error=error,
                 registration=info(args.registration, args.registration_sha256),
                 initial_source_review=original_parent, original_cycle=info(Path(gr['execution_path']), gr['execution_sha256']),
                 target_cycle=orig_job['target_cycle'], last_started_piece=last_started,
                 last_verified_interior_piece=None if parent == original_parent else parent,
                 piece_reviews=records, original_physical_checks=physics,
                 original_C27_sim_wall_s=baseline['sim_wall_s'], complete_replay_with_IO_and_verification_wall_s=elapsed,
                 original_sim_over_replay_ratio=baseline['sim_wall_s']/elapsed if passed else None,
                 demonstrated_lower_total_wall=passed and elapsed<baseline['sim_wall_s'],
                 replay_advanced_physical_cycle=False, source_OP_overwritten=False,
                 private_state_reconstructed=False, production_recovery_allowed=False, table4_eligible=False)
    if not passed:
        write(root/'REJECTED_DO_NOT_RESUME.json', dict(status=status, error=error, use_failed_candidate=False))
    output = root/'disk_replay_final.json'
    write(output, final)
    print(f'FINAL_JSON={output} SHA256={sha256(output)} STATUS={status}', flush=True)
    return not passed


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registration', type=Path, required=True)
    p.add_argument('--registration-sha256', required=True)
    p.add_argument('--matlab', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    raise SystemExit(run(p.parse_args()))
