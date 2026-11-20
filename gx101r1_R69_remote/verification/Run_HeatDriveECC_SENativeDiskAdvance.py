"""Advance one native cycle from the original C27 OP with checked disk handoffs."""
import argparse
from math import fsum
from pathlib import Path
from time import perf_counter

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import (
    balance_window, engineering_pumps, mechanical_bridge, signal, sources, storage,
)
from Analyze_HeatDriveECC_CoupledCVTrajectories import stage_coordinates
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Review_HeatDriveECC_SECompliantCycle import (
    DRIVE, SE_SOURCE_ROLES, WINDOWS, compliant_terms, convert, evaluate_cycle, separated_budget, stage_flow,
)
from Review_HeatDriveECC_SEEndpointCost import checked_logging, checked_packets, compare, restrict, right_window
from Review_HeatDriveECC_SENativeSteadyAdmission import read_inventories
from Review_HeatDriveECC_SEPrechargedC2 import observed_drift
from Review_HeatDriveECC_SEPrechargedRestoreProbe import DT, REPO, _candidate, check_execution
from Review_HeatDriveECC_SEWarmBridge import all_bitwise, checked_source
from Review_HeatDriveECC_SEWarmC3 import command_evidence, control_volumes
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import (
    Chain, info, load_commands, local_cycle, require_command_prefix, rolling_thermal, run_worker,
    sha256, thermal_features, verify_protected,
)
from Run_HeatDriveECC_SENativeDiskReplay import stitch


ARM = 'chain_advance_disk'
EXECUTION = 'ecc_se_native_disk_advance_execution_v1'
POINT = 'QUARANTINE_native_disk_advance_operating_point.mat'


def register(path, digest):
    plan = verified(path, digest)
    job = plan['native_job']
    ticks = plan['segment_ticks']
    if (plan['schema'] != 'ecc_se_native_disk_advance_registration_v1' or plan['physical_change_allowed']
            or plan['production_recovery_allowed'] or job['production_recovery_allowed']
            or job['schema'] != 'ecc_se_native_chain_cycle_job_v1' or job['target_cycle'] != 28
            or ticks != [270000, 273560, 276800, 280000] or job['cycle_ticks'] != [ticks[0], ticks[-1]]
            or job['entry_ticks'] != [ticks[0], ticks[0]+200]):
        raise ValueError('Require the registered single native cycle from its frozen C27 predecessor')
    ready = verified(REPO/plan['source_steady_review_relative_path'], plan['source_steady_review_sha256'])
    replay = verified(REPO/plan['replay_readback_relative_path'], plan['replay_readback_sha256'])
    if (ready['schema'] != 'ecc_se_native_steady_admission_v1' or not ready['public_thermal_pass']
            or not ready['native_mechanism_scope_pass'] or ready['complete_native_internal_periodicity_verified']
            or ready['qualified_fixed_Tc_outer'] or ready['production_recovery_allowed']
            or replay['schema'] != 'ecc_se_native_disk_replay_closeout_v1' or replay['status'] != 'fidelity_confirmed'
            or replay['target_cycle'] != 27 or replay['replay_advanced_physical_cycle'] or replay['production_recovery_allowed']
            or not replay['demonstrated_lower_total_wall']
            or replay['original_cycle']['sha256'] != plan['source_execution_sha256']):
        raise ValueError('Original C27 or the same-physics segmentation proof is not admissible')
    chain = Chain(REPO/job['chain_registration_relative_path'], job['chain_registration_sha256'])
    chain.allow_extension(REPO/job['extension']['relative_path'], job['extension']['sha256'])
    chain.resume(info(Path(plan['source_progress_path']), plan['source_progress_sha256']))
    parent = info(Path(job['parent_review_path']), job['parent_review_sha256'])
    r, e, *_ = chain.previous
    progress = chain.progress()
    if (chain.reviews[-1] != parent or progress['latest_mechanism_passed_cycle'] != job['target_cycle']-1
            or progress['last_candidate'] != ready['current_bounded_candidate']
            or r['candidate_sha256'] != plan['source_operating_point_sha256']
            or r['execution_sha256'] != plan['source_execution_sha256']
            or checked_logging(e, True) != chain.logging):
        raise ValueError('Do not use a replay OP or an unsealed native lead-in')
    sr = ready['slow_inventory_review']
    slow = verified(Path(sr['path']), sr['sha256'])
    if (slow['schema'] != 'ecc_se_native_slow_inventory_v1' or slow['sealed_progress']['sha256'] != plan['source_progress_sha256']
            or slow['current_bounded_candidate'] != progress['last_candidate']
            or slow['cycle_readback'][-1]['review'] != parent):
        raise ValueError('The independently rechecked slow inventory refers to a different predecessor')
    for key in ('library_port_source', 'library_settings_source', 'model'):
        w = slow['port_contract'][key]
        if sha256(Path(w['path'])) != w['sha256']:
            raise ValueError('Installed inventory equation witness changed, cannot audit slow stock')
    return plan, chain, parent, slow


def prefix_audit(template, data, steps, plan, init):
    """Evaluate only original predicates for which the required window exists."""
    t = np.arange(steps+1)*DT
    d = dict(template, time=t)
    d.update({('native' if g == 'storage' else g): {k: dict(v, time_s=t) for k, v in q.items()}
              for g, q in data.items()})
    rows = storage(d)
    extra, local, _, motion, shaft, _, _ = compliant_terms(d, plan, init, cold_start=False, whole_cycle=False)
    local += [dict(path=r['path'], **ledger(t,r['M'],r['U'],r['mdot'],r['power']))
              for r in rows if r['kind'] in ('Endpoint Chamber', 'Endpoint Buffer')]
    boundary = sources(d, expected_roles=SE_SOURCE_ROLES)
    bridge = mechanical_bridge(d, boundary, 0, t[-1])
    pump = engineering_pumps(d, 0, t[-1], expected_count=1)
    boundary.append(dict(path=DRIVE, kind='mechanical shaft', role='SE_measured_external_mechanical_shaft',
                         sign=1, rule='actual -f*v', power=shaft))
    balance = balance_window(d, rows+extra, boundary, 0, t[-1])
    e = separated_budget(balance, bridge, pump, motion['drive_energy_signed_J'])
    phase = signal(d, 'ECC_constitutive21_output')[:,42:84]
    options = d['options']
    cycle, stage, elapsed = stage_coordinates(t, options)
    ramp = options['branch']['stage_command_ramp_s']
    core = ((cycle == 1) & (elapsed >= ramp)
            & (elapsed <= np.asarray(options['schedule']['stage_durations_s']).ravel()[stage-1]-ramp))
    complete = tuple(k for k, (_, end) in enumerate(WINDOWS, 1) if round(end/DT) <= steps)
    flows, ok = stage_flow(d, core, stage, elapsed, completed=complete)
    v = options['validation']
    sma = []
    for probe in d['contract']['pump_pressure_contract']['probes']:
        if d['model']+'/'+probe['source_block'] == pump[0]['source_path']:
            p = convert(signal(d, probe['workspace_variable'])[:,0], probe['unit'], 'Pa')
            sma.append(dict(face=probe['source_port_name'], min_Pa=float(p.min()), max_Pa=float(p.max())))
    se = [q['pressure_min_max_Pa'] for q in local[:2]]
    lo, hi = plan['design_corridor_Pa']
    checks = dict(
        phase_bounds=bool(((phase>=-1e-9) & (phase<=1+1e-9)).all()),
        local_inventory_conservation=len(local)==5 and all(q['mass_closure_pass'] and q['energy_closure_pass'] for q in local),
        actual_two_piston_pressures=all(lo<=q[0]<=q[1]<=hi for q in se),
        actual_SMA_face_pressures={r['face'] for r in sma}=={'A','B'} and len(sma)==2 and all(
            1e6*v['minimum_valid_liquid_pressure_MPa']<=r['min_Pa']<=r['max_Pa']<=1e6*v['max_sma_water_pressure_MPa'] for r in sma),
        interlock_shaft_and_constitutive_force_displacement=bridge['force_and_displacement_checks_pass'] and
            motion['max_physical_interlock_error_m_s']<=1e-11 and motion['native_x_error_m']<=1e-9 and
            max(motion['force_balance_max_N'],motion['shaft_vs_chambers_max_W'])<=1e-8,
        global_mass=balance['closed_fluid_port_mass_sum_max_abs_kg_s']<=1e-15 and
            abs(balance['endpoint_fluid_mass_change_kg'])<=1e-15,
        global_source_identity=balance['source_component_identity_max_abs_W']<=1e-8,
        expanded_global_energy=abs(e['conserved_expanded_thermal_endpoint_residual_J'])<=1e-8)
    if complete:
        checks['original_settled_flow_on_completed_phases'] = ok
    return dict(checks={k:bool(value) for k,value in checks.items()}, completed_flow_phases=list(complete),
                complete_flow_phase_records=flows, phase_bounds=[float(phase.min()),float(phase.max())],
                local_inventory_conservation=local, actual_SMA_face_pressures=sma, actual_SE_pressure_ranges_Pa=se,
                global_port_mass_abs_max_kg_s=balance['closed_fluid_port_mass_sum_max_abs_kg_s'],
                energy_boundaries=e, whole_cycle_qualification_not_inferred_from_prefix=True)


def validate_known_prefixes(chain, ticks):
    r, _, observations, _ = chain.previous
    _, d, plan, init, *_ = chain.reference
    first, last = r['absolute_cycle_ticks']
    result = []
    for end in ticks[1:]:
        count = end-ticks[0]
        observed = restrict(observations, first, first+count, (first,last))
        audit = prefix_audit(d, observed, count, plan, init)
        if not all(audit['checks'].values()):
            raise ValueError(f'Prefix checks rejected the positive native control at +{count*DT:.3f} s: {audit["checks"]}')
        result.append(dict(absolute_ticks=[first, first+count], **audit))
    return result


def worker(args, root, k, window, chain, parent, previous, entry):
    case = root/('entry' if k==0 else f'piece_{k:02d}')
    case.mkdir()
    job = dict(schema='ecc_se_native_disk_advance_piece_v1', segment_index=k,
               advance_registration_path=str(args.registration.resolve()),
               advance_registration_sha256=args.registration_sha256, parent_review_path=parent['path'],
               parent_review_sha256=parent['sha256'], production_recovery_allowed=False)
    if entry:
        job.update(entry_review_path=entry[0]['path'], entry_review_sha256=entry[0]['sha256'])
    path = case/'job.json'
    write(path, job)
    digest = sha256(path)
    print(f'NATIVE_DISK_ADVANCE C28 piece={k} window={window[0]*DT:.3f}..{window[1]*DT:.3f}', flush=True)
    started = perf_counter()
    last = run_worker(args.matlab, case, ARM, path, digest)
    wall = perf_counter()-started
    execution = case/ARM/(ARM+'_execution.json')
    if Path(last['file']).resolve() != execution or last['arm'] != ARM or not last['collection_complete']:
        raise ValueError('Unexpected actual worker or incomplete collection')
    e = verified(execution, last['sha256'])
    ref, d, *_ = chain.reference
    original = chain.previous[1]
    if k==0:
        horizons, _ = command_evidence(e, execution, ref, d, last_tick=280000)
        require_command_prefix(load_commands(original),load_commands(e))
    else:
        link, entry_execution, *_ = entry
        horizons = entry_execution['absolute_command_horizons_s']
        if (e['process_pid'] == entry_execution['process_pid']
                or e['command_extension'] != entry_execution['command_extension']
                or e['SMA_reset_command'] != entry_execution['SMA_reset_command']
                or e['advance_entry_proof'] != dict(review_sha256=link['sha256'],
                    execution_sha256=link['execution_sha256'], source_operating_point_sha256=original['candidate']['sha256'])):
            raise ValueError('Segment has lost the independent entry or its full forcing horizon')
    check_execution(e, chain.base, ref, d, digest, *window, EXECUTION, True, command_horizons=horizons)
    r0, e0 = previous[:2]
    checked_source(e, e['source'], Path(parent['path']), parent['sha256'], r0, e0, r0['candidate_sha256'], window[0])
    if (e['arm'] != ARM or e['advance_piece_index'] != k or e['snapshot_error']
            or e['advance_registration_sha256'] != args.registration_sha256
            or e['chain_registration_sha256'] != chain.digest or e['target_cycle'] != 28
            or e['chain_extension_sha256'] != chain.extension['sha256']
            or checked_logging(e, True) != chain.logging
            or sha256(Path(e['source']['operating_point_path'])) != r0['candidate_sha256']):
        raise ValueError('Changed model, controller memory, or disk provenance')
    candidate = _candidate(e, execution, window[1]*DT, POINT, require_nonzero_pi=False) if k else None
    if not k and e.get('candidate'):
        raise ValueError('The separate entry is a measurement, not an OP')
    receipt = dict(registration_sha256=digest, advance_registration_sha256=args.registration_sha256,
                   parent_review_sha256=parent['sha256'], absolute_ticks=list(window),
                   execution_path=str(execution), execution_sha256=last['sha256'], process_pid=e['process_pid'],
                   source_operating_point_sha256=r0['candidate_sha256'], candidate_sha256=candidate,
                   vendor_wall_s=e['vendor_wall_s'], worker_wall_s=wall, sim_wall_s=e['sim_wall_s'],
                   production_recovery_allowed=False)
    return case, receipt, e, checked_packets(e, execution, window)


def run(args):
    started = perf_counter()
    p, chain, anchor, slow = register(args.registration, args.registration_sha256)
    ticks = p['segment_ticks']
    root = args.output.resolve()
    root.mkdir()
    prev = chain.previous
    ref, d, plan, init, design, liquid = chain.reference
    entry_link = accepted = None
    status, error = 'execution_or_audit_error', None
    parts, links = [], []
    try:
        historic = validate_known_prefixes(chain, ticks)
        write(root/'positive_prefix_checks.json', dict(
            schema='ecc_se_native_disk_advance_positive_control_v1', positive_reference=anchor, prefixes=historic))
        small = tuple(p['native_job']['entry_ticks'])
        case, common, e, packets = worker(args, root, 0, small, chain, anchor, prev, None)
        ow = tuple(prev[0]['absolute_cycle_ticks'])
        edge = compare(prev[2], restrict(packets, small[0], small[0], small), small[0], small[0], origin=ow[0])
        right = right_window(e, packets, plan, small)
        entry_pass = all_bitwise(edge) and right['passed']
        path = case/'entry_readback.json'
        write(path, dict(common, schema='ecc_se_native_disk_advance_entry_readback_v1',
                         endpoint_packet_match=edge, right_window_checks=right, bounded_segments_may_start=entry_pass))
        entry_link = dict(info(path), execution_sha256=common['execution_sha256'])
        if not entry_pass:
            status = 'entry_rejected'
            raise ValueError('Independent same-model entry failed; no full new cycle started')
        entry = entry_link, e, packets
        parent, prior = anchor, prev
        previous_window = None
        for k, window in enumerate(zip(ticks,ticks[1:]), 1):
            case, common, e, packets = worker(args, root, k, window, chain, parent, prior, entry)
            if k==1:
                overlap = compare(entry[2], restrict(packets, *small, window), *small, origin=small[0],
                                  events=(right['absolute_reset_release_tick'],))
            else:
                overlap = compare(parts[-1], restrict(packets, window[0], window[0], window),
                                  window[0], window[0], origin=previous_window[0])
            exact = all_bitwise(overlap)
            audit = None
            if exact:
                parts.append(packets)
                joined = stitch(parts, ticks[:k+1])
                audit = prefix_audit(d, joined, window[1]-ticks[0], plan, init)
            checks = dict(exact_entry_or_internal_seam=exact, **(audit['checks'] if audit else {}))
            good = all(checks.values())
            row = dict(common, schema='ecc_se_native_disk_advance_piece_readback_v1',
                       segment_index=k, entry_review_sha256=entry_link['sha256'], prefix_checks=checks,
                       prefix_physics=audit, overlap_readback=overlap,
                       admitted_inside_this_cycle=good and k<3, full_cycle_candidate_needs_original_gates=True)
            path = case/'piece_readback.json'; write(path, row)
            links.append(info(path))
            if not good:
                status = 'prefix_rejected'
                raise ValueError(f'Segment {k} failed explicit gates: {[n for n,g in checks.items() if not g]}')
            parent, prior, previous_window = links[-1], (row, e), window
        data = local_cycle(d, joined)
        scope = (ticks[0]*DT,ticks[-1]*DT)
        record, _ = evaluate_cycle(ref, data, plan, init, design, liquid, cold_start=False, expected_hex_routes=chain.routes)
        record['transient_EQ9_EQ10'].update(start_s=scope[0], stop_s=scope[1])
        gates = dict(record['check_results'],
                     diagnostic_pressure_dose_peak=record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
                     verified_independent_entry_exact=True)
        if set(gates) != set(prev[0]['diagnostic_gates']):
            raise ValueError('The original full-cycle gate set changed')
        cv = control_volumes(record, scope)
        resolved_inventory_issue = None
        try:
            inventory = read_inventories(data, slow['port_contract'], cv)
        except ValueError as exc:
            # The one-port decomposition is diagnostic; the original component ledger remains authoritative.
            resolved_inventory_issue = str(exc)
            stocks = record['native_balance']['components']
            inventory = dict(native_total_J=fsum(r['endpoint_energy_change_J'] for r in stocks),
                including_chemical_J=fsum([r['endpoint_energy_change_J'] for r in stocks]+[cv['chemical_storage_change_J']]),
                energy_residual_J=cv['expanded_thermal_residual_J'])
        failed = [k for k, v in gates.items() if not v]
        verified_endpoint = info(Path(e['candidate']['path']), prior[0]['candidate_sha256'])
        report = root/'cycle_review.json'
        write(report, dict(schema='ecc_se_native_disk_advance_cycle_readback_v1',
              registration=info(args.registration,args.registration_sha256), original_parent_review=anchor,
              entry_review=entry_link, piece_reviews=links, completed_cycle=28, absolute_cycle_ticks=[ticks[0],ticks[-1]],
              unique_samples=ticks[-1]-ticks[0]+1, duplicated_exact_seam_samples_removed=2, native_trace_keys=729,
              source_operating_point_sha256=p['source_operating_point_sha256'], terminal_candidate=verified_endpoint,
              diagnostic_gates=gates, failed_diagnostic_gates=failed, observed_mechanism_and_design=record,
              control_volume_ledger=cv, native_stock_count=len(record['native_balance']['components']),
              slow_inventory=inventory, precedent_C27_including_chemical_J=slow['cycle_readback'][-1]['including_chemical_J'],
              optional_port_decomposition_issue=resolved_inventory_issue,
              consecutive_pair_drift=observed_drift(prev[3],data,endpoint_seconds=scope),
              rolling_thermal_screen=rolling_thermal(chain.history+[thermal_features(data)],chain.limits),
              candidate_may_only_enter_bounded_native_restore_audit=not failed, rejected_diagnostic=bool(failed),
              complete_native_internal_periodicity_verified=False, production_recovery_allowed=False, table4_eligible=False))
        if failed:
            status = 'original_mechanism_rejected'
            raise ValueError(f'Full cycle did not pass the original gates: {failed}')
        accepted = info(report)
        status = 'accepted_transient_C28'
    except Exception as exc:
        error = str(exc)
    try:
        verify_protected(chain.protected)
        keep = chain.progress()['last_candidate']
        if sha256(Path(keep['path'])) != p['source_operating_point_sha256']:
            raise ValueError('Original archived C27 Operating Point changed')
    except Exception as exc:
        status, error, accepted = 'protected_evidence_changed', str(exc), None
    if not accepted:
        write(root/'REJECTED_DO_NOT_RESUME.json', dict(status=status, error=error,
              last_accepted_cycle=27, source=anchor, use_failed_candidate=False))
    final = root/'disk_advance_final.json'
    write(final, dict(schema='ecc_se_native_disk_advance_closeout_v1', status=status, error=error,
                      source=anchor, independent_entry=entry_link, piece_reviews=links, accepted_cycle_review=accepted,
                      latest_bounded_mechanism_passed_cycle=28 if accepted else 27,
                      full_elapsed_s=perf_counter()-started, protected_authority=chain.protected,
                      c27_source_sha256=p['source_operating_point_sha256'], production_recovery_allowed=False,
                      complete_native_internal_periodicity_verified=False, table4_eligible=False))
    print(f'FINAL_JSON={final} SHA256={sha256(final)} STATUS={status}', flush=True)
    return not accepted


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registration', type=Path, required=True)
    parser.add_argument('--registration-sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--matlab', type=Path, required=True)
    raise SystemExit(run(parser.parse_args()))
