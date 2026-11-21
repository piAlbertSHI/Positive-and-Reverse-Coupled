"""Run one finite-bundle C3 from the exact C2 point and the qualified moving witness."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from Review_HeatDriveECC_HHEXFiniteColdC1 import diagnostics
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, compare_packet
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_HHEXDownstreamC3 import (
    ARM, CYCLE_REVIEW, NATIVE, SEAM, WINDOW, checked_run, full_gate, preflight, reference_entry,
)
from Run_HeatDriveECC_HHEXDownstreamWarm import CYCLE_TICKS, FACES, RETURN, common_rows, cycle_view
from Run_HeatDriveECC_HHEXFiniteNextEntry import registered_C2
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    DT, MODEL, REPO, arm_packets, first_sample, info, launch, record, same_record, sha256, verify_protected,
    window_physics,
)


SCHEMA = 'ecc_sma_hhex_finite_bundle_warm_C3'
REG = SCHEMA+'_registration_v1'
TERMINAL = 'QUARANTINE_HHEX_finite_bundle_C3_operating_point.mat'


def checked_inputs(reg):
    r = record(reg)
    if (r['schema'] != REG or tuple(r['seam_ticks']) != SEAM or tuple(r['absolute_ticks']) != WINDOW
            or r['native_step_s'] != DT or r['command_end_tick'] != WINDOW[1]
            or r['minimum_entry_stage1_peak_abs_flow_kg_s'] != .01 or not r['terminal_state_held_in_memory_until_review']
            or r['production_recovery_allowed'] or r['table4_eligible']):
        raise ValueError('Require one live-admitted C3 from the accepted same-model point')
    k = r['qualified_entry_registration']
    entry = info(REPO/k['repo_path'], k['sha256'])
    s, ctx, c1, source = registered_C2(entry)
    zref, ref = r['qualified_entry_result'], r['qualified_entry_readback']
    z, proof = record(zref), record(ref)
    run = z['entry_matlab']
    entry_root = Path(s['fresh_output_root']).resolve()
    if (r['C2_registration'] != s['C2_registration'] or not same_record(r['C2_result'], s['C2_result'])
            or not same_record(r['C2_operating_point'], s['C2_operating_point'])
            or Path(zref['path']).resolve() != entry_root/'finite_bundle_C2_entry_result.json'
            or Path(r['fresh_output_root']).resolve() in (entry_root, Path(r['C2_result']['path']).resolve().parent)
            or z['schema'] != 'ecc_sma_hhex_finite_bundle_C2_entry_result_v1' or not z['entry_pass']
            or not same_record(z['registration'], entry) or not same_record(z['C2_result'], r['C2_result'])
            or not same_record(z['source_operating_point'], r['C2_operating_point'])
            or not same_record(z['entry_readback'], ref) or z['production_recovery_allowed'] or z['Table4_eligible']
            or not run['completed'] or run['process_exit'] != 0 or not same_record(run['execution'], proof['execution'])):
        raise ValueError('The 501-frame witness was not independently admitted for this precise C2')
    a = SimpleNamespace(registration=Path(entry['path']), registration_sha256=entry['sha256'])
    e, witness = reference_entry(a, s, ctx.x, c1, source, ref)
    if not e['finite_bundle_C1_origin'] or not e['finite_bundle_C2_origin'] or e['process_pid'] == c1['e']['pid']:
        raise ValueError('The witness did not import the admitted bundle point in a separate process')
    common_rows(ctx.x, witness)
    _, full2, _ = arm_packets(source['e'], Path(source['execution']['path']).parent, *CYCLE_TICKS, groups=NATIVE)
    first = compare_packet(full2, first_sample(witness), SEAM[0], SEAM[0], reference_origin=CYCLE_TICKS[0])
    t = next(iter(witness.values()))['time_s']
    active = window_physics(ctx.x, witness, t, r['minimum_entry_stage1_peak_abs_flow_kg_s'], stock_faces=FACES)
    if first != proof['exact_C2_terminal_entry'] or active != proof['physical_window']:
        raise ValueError('The raw witness no longer replays its identical first frame and short-window physics')
    ctx.x['protected'].update({item['path']: item['sha256'] for item in (reg, zref, e['boundary'], run['logfile'])})
    verify_protected(ctx.x['protected'])
    return r, ctx, c1, source, e, witness


def cycle_diagnostics(ctx, before, now, t, full, physics):
    diag = diagnostics(ctx, t, now, full[MODEL, RETURN]['values'][:, 0])
    drift = routed_drift(before, now, ctx.x['design'], endpoint_seconds=(20, 30))
    six = drift['legacy_formula_on_observed_beds_and_sink_stocks']
    if len(six) != 6 or drift['native_periodic_steady_state_qualified']:
        raise ValueError('Only the unchanged one-pair drift statistics may be reported')
    return dict(local_phase_origin_absolute_s=20, C3=diag, C3_transient=compact_numbers(physics),
                C2_to_C3_drift=drift, original_six_statistics_all_within_limits_on_this_pair=all(
                    z['within_limit'] for z in six.values()), periodic_gate_evaluated=False,
                production_recovery_allowed=False, Table4_eligible=False)


def audit(a, reg, r, ctx, c1, source, entry, witness):
    folder = Path(r['fresh_output_root']).resolve()/ARM
    path = folder/'execution.json'
    if a.execution.resolve() != path:
        raise ValueError('The review must use the registered immutable execution')
    ref = info(path, a.execution_sha256)
    e = record(ref)
    result = dict(schema=SCHEMA+'_readback_v1', registration=reg, source=ref, C2_operating_point=r['C2_operating_point'],
                  entry_readback=r['qualified_entry_readback'], C3_scope_pass=False,
                  C3_original_and_routed_mechanism_pass=False, C3_capacity_pass=False,
                  signed_HHEX_and_shared_sink_pass=False, full_cycle_mechanism_evaluated=False,
                  candidate_may_be_quarantined_for_separate_next_seam_audit=False, restart_eligible=False,
                  native_periodic_steady_state_qualified=False, production_recovery_allowed=False, Table4_eligible=False)
    if e['collection_complete']:
        e = checked_run(a, r, c1, source, ref, ARM, WINDOW)
        if (not e['finite_bundle_C1_origin'] or not e['finite_bundle_C2_origin']
                or not e['terminal_state_held_in_memory_until_review']
                or not same_record(e['entry_readback'], r['qualified_entry_readback'])
                or e['process_pid'] in (entry['process_pid'], c1['e']['pid']) or e['command_hashes'] != entry['command_hashes']
                or e['independent_readback_source_sha256'] != sha256(Path(__file__))):
            raise ValueError('The independent witness, command replay or live-terminal contract changed')
        check_producer(Path(__file__).name, e['execution_commit'], e['independent_readback_source_sha256'])
        _, template, plan, init, design, routes, prior, _ = mechanism_context(ctx.old, ctx.x)
        _, full2, _, shift, before = cycle_view(ctx.x, c1, template, source['e'], Path(source['execution']['path']))
        t, full, clocks = arm_packets(e, folder, *WINDOW, groups=NATIVE)
        head = {k: dict(v, time_s=v['time_s'][:501], values=v['values'][:501]) for k, v in full.items()}
        prefix = compare_packet(witness, head, *SEAM, reference_origin=WINDOW[0])
        first = compare_packet(full2, first_sample(full), WINDOW[0], WINDOW[0], reference_origin=CYCLE_TICKS[0])
        now = local_cycle(ctx.x, common_rows(ctx.x, full), WINDOW[0], WINDOW[0], shift)
        g, _ = check_cycle(c1['e'], now, plan, init, design, ctx.x['design'], routes, cold_start=False, stock_faces=FACES)
        if len(g['checks']) != 15 or set(g['checks']) != set(prior['checks']) or set(g['checks']) != set(source['proof']['C2_cycle_checks']):
            raise ValueError('The original 15 warm mechanism checks changed')
        mechanism = all(g['checks'].values())
        capacity = bool(g['original_diagnostic_capacity_conditions_met'])
        physical = folder/'cycle_03_physics_review.json'
        g['absolute_window_s'] = [20, 30]
        write(physical, g)
        signed = False
        try:
            diag = cycle_diagnostics(ctx, before, now, t, full, g)
        except ValueError as error:
            result['cycle_diagnostics_error'] = str(error)
        else:
            file = folder/'C3_diagnostics.json'
            d2 = source['result']['cycle_diagnostics']
            previous = record(d2)
            write(file, diag | dict(schema=SCHEMA+'_diagnostics_v1', source=ref, cycle_review=info(physical),
                                   C2_diagnostics=d2, C2=previous['C2'], C2_transient=previous['C2_transient']))
            result['cycle_diagnostics'] = info(file)
            signed = diag['C3']['shared_sink_pass']
        passed = full_gate(prefix, first, mechanism, capacity) and signed
        result.update(C3_scope_pass=passed, C3_original_and_routed_mechanism_pass=mechanism, C3_capacity_pass=capacity,
                      signed_HHEX_and_shared_sink_pass=signed, full_cycle_mechanism_evaluated=True,
                      candidate_may_be_quarantined_for_separate_next_seam_audit=passed, exact_C2_terminal_entry=first,
                      exact_warm_prefix=prefix, C3_cycle_checks=g['checks'], C3_failed_cycle_checks=g['failed_mechanism_checks'],
                      cycle_review=info(physical), sample_count=len(t), named_channels=len(full),
                      max_native_clock_roundoff_from_storage_s=clocks, sim_wall_s=e['sim_wall_s'], vendor_wall_s=e['vendor_wall_s'])
    else:
        result.update(failure=e['failure'], physics_completed=e['physics_completed'], simulation_calls=e['simulation_calls'],
                      solver_event=e.get('solver_event'), sim_error=e.get('sim_error'), capture_issues=e.get('capture_issues'))
    verify_protected(ctx.x['protected'])
    result.update(protected_inputs_unchanged=True, rejected_diagnostic=not result['C3_scope_pass'])
    dest = folder/CYCLE_REVIEW
    write(dest, result)
    print('C3_READBACK_JSON='+json.dumps(info(dest) | {'C3_scope_pass': result['C3_scope_pass']}))
    return 0 if result['C3_scope_pass'] else 2


def schedule(a, reg, r, ctx):
    root = Path(r['fresh_output_root']).resolve()
    root.mkdir(exist_ok=False)
    w = r['qualified_entry_readback']
    run = launch(a.matlab, root, ARM,
                 (REPO, a.registration, reg['sha256'], root, ARM, w['path'], w['sha256'], sys.executable))
    folder = root/ARM
    result = dict(schema=SCHEMA+'_result_v1', registration=reg, C2_operating_point=r['C2_operating_point'],
                  entry_pass=True, reused_existing_entry=True, entry_readback=w, C3_scope_pass=False,
                  candidate_written=False, cycle_matlab=run, periodic_gate_evaluated=False,
                  production_recovery_allowed=False, Table4_eligible=False)
    p = folder/CYCLE_REVIEW
    if p.is_file():
        result['cycle_readback'] = info(p)
        proof = record(result['cycle_readback'])
        result['C3_scope_pass'] = proof['C3_scope_pass']
        if 'cycle_diagnostics' in proof:
            record(proof['cycle_diagnostics'])
            result['cycle_diagnostics'] = proof['cycle_diagnostics']
    p = folder/'terminal_state_decision.json'
    if p.is_file():
        result['terminal_decision'] = info(p)
        q = record(result['terminal_decision'])
        if q['written']:
            result['candidate_written'] = bool(
                run['completed'] and result['C3_scope_pass'] and run['terminal']['terminal_written']
                and q['schema'] == SCHEMA+'_terminal_decision_v1' and q['scope_pass'] and q['snapshot_s'] == 30
                and q['execution_sha256'] == run['execution']['sha256'] and q['registration_sha256'] == reg['sha256']
                and run['terminal']['terminal_decision_sha256'] == result['terminal_decision']['sha256']
                and same_record(result['cycle_readback'], {'path': q['readback_path'], 'sha256': q['readback_sha256']})
                and q['public_state_group_count'] == 73 and {k: v['width'] for k, v in q['named_public_memory'].items()} == MEMORY_WIDTHS
                and not q['restart_eligible'] and not q['production_recovery_allowed']
                and Path(q['path']).resolve() == folder/TERMINAL and sha256(folder/TERMINAL) == q['sha256'])
    verify_protected(ctx.x['protected'])
    dest = root/'finite_bundle_warm_C3_result.json'
    write(dest, result)
    print('FINAL_JSON='+json.dumps(info(dest) | {k: result[k] for k in ('entry_pass', 'C3_scope_pass', 'candidate_written')}))
    return 0 if result['candidate_written'] else 2


def main(a):
    reg = info(a.registration, a.registration_sha256)
    r, ctx, c1, source, entry, witness = checked_inputs(reg)
    if a.execution:
        return audit(a, reg, r, ctx, c1, source, entry, witness)
    preflight(r, ctx.x, c1, ctx.old, source)
    if a.preflight:
        print('FINITE_BUNDLE_WARM_C3_READY: exact C2 ledger and independent 501-frame witness; no new simulation.')
        return 0
    return schedule(a, reg, r, ctx)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab', type=Path)
    mode.add_argument('--preflight', action='store_true')
    mode.add_argument('--execution', type=Path)
    cli.add_argument('--execution-sha256')
    a = cli.parse_args()
    if bool(a.execution) != bool(a.execution_sha256):
        cli.error('Native readback requires the immutable execution SHA')
    a.registration = a.registration.resolve(strict=True)
    if a.matlab:
        a.matlab = a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
