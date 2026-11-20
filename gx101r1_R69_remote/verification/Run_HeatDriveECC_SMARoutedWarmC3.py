"""One sealed routed C3, with independent full-cycle admission before OP retention."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer, load_cycle, wire_nets
from Review_HeatDriveECC_SEPrechargedRestoreProbe import checked_slice, compare_packet
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    ARMS, DT, REPO, arm_packets, check_command_witness, checked_arm_execution, exact,
    first_sample, info, launch, record, registration, same_record, sha256, source_context, verify_protected,
)


ARM = 'C003'
WINDOW = (20000, 30000)
FULL_TICKS = 10000
METRICS = (
    'Eq9_fixed_downstream_port_lift_K', 'Eq10_measured_pipe_flow_declared_cp_W',
    'Eq10_diagnostic_W_per_g', 'all_cycle_CHEX_sensor_W', 'active_SE_solid_mass_kg',
)


def registered_inputs(a):
    c = verified(a.registration, a.registration_sha256)
    if (c['schema'] != 'ecc_sma_routed_warm_C3_registration_v1' or tuple(c['absolute_ticks']) != WINDOW
            or c['native_step_s'] != DT or not c['terminal_state_held_in_memory_until_review']
            or c['production_recovery_allowed'] or c['table4_eligible']):
        raise ValueError('Require the one-cycle diagnostic registration')
    reg = c['warm_registration']
    reg_path = REPO/reg['repo_path']
    s = registration(reg_path, reg['sha256'])
    h = record(c['warm_handoff'])
    if (not h['same_model_split_pass'] or not h['protected_inputs_unchanged'] or h['production_recovery_allowed']
            or not same_record(h['registration'], info(reg_path, reg['sha256']))
            or [(x['arm'], x['scope_pass']) for x in h['completed']] != [(arm, True) for arm in ARMS]):
        raise ValueError('Warm handoff did not pass all three independent arm checks')
    p = c['warm_retention']
    receipt = verified(REPO/p['repo_path'], p['sha256'])
    hroot = Path(receipt['owned_run_root']).resolve()
    keep = {str(hroot/name): digest for name, digest in receipt['key_sha256_relative_to_owned_run_root'].items()}
    if keep.get(str(Path(c['warm_handoff']['path']).resolve())) != c['warm_handoff']['sha256']:
        raise ValueError('Handoff is not the archived approved result')
    keep[str(reg_path)] = reg['sha256']
    keep[str(REPO/p['repo_path'])] = p['sha256']
    for x in h['completed']:
        r = record(x)
        parity = r['entry_against_cold_C2_terminal'] if r['arm'] == 'anchor' else r['trajectory_against_warm_anchor']
        if not r['scope_pass'] or not exact(parity) or r['production_recovery_allowed']:
            raise ValueError('An admitted arm lost its exact evidence')
    r = record(h['completed'][0])
    ae = record(r['execution'])
    folder = hroot/'anchor'
    if (Path(r['execution']['path']).resolve() != folder/'execution.json'
            or not same_record(ae['source'], s['C2_operating_point'])):
        raise ValueError('C3 must use the actual C2 anchor source, not the moving cut')
    x = source_context(s)
    witness = check_command_witness(ae, x['e']['commands'], folder)
    keep[witness['path']] = witness['sha256']
    keep.update({row['path']: row['sha256'] for row in ae['packets'].values()})
    verify_protected(keep)
    x['protected'].update(keep)
    _, afull, _ = arm_packets(ae, folder, *ARMS['anchor'])
    if not exact(compare_packet(x['full'], first_sample(afull), WINDOW[0], WINDOW[0])):
        raise ValueError('Anchor no longer matches the original C2 terminal frame')
    return c, s, x, ae, afull


def local_cycle(context, data, origin, start, template):
    """Align verified observed ticks to cycle phase without altering any values."""
    if data.keys() != context['full'].keys():
        raise ValueError('Full-cycle observations do not cover the original 750 native trace identities')
    position = slice(start-origin, start+FULL_TICKS+1-origin)
    local = np.arange(FULL_TICKS+1)*DT
    d = dict(template, time=local)
    for name, keys in context['groups'].items():
        group = {}
        for k in keys:
            r = data[k]
            checked_slice(r['time_s'][position], start, start+FULL_TICKS)
            group[k] = dict(r, time_s=local, values=r['values'][position])
        d[name] = group
    return d


def mechanism_context(s, x):
    d = x['design']
    r, n = d['reference'], d['native_program']
    _, template, plan, init, original, _ = load_cycle(REPO/r['path'], r['sha256'], REPO/n['path'], two_cycle=True)
    program = verified(REPO/n['path'], n['sha256'])
    old = verified(Path(program['admitted_C1_readback_path']), program['admitted_C1_readback_sha256'])
    e = x['e']
    assignment = template['assignment'].copy()
    for b in d['routes']:
        assignment[b['block_path']] = assignment[b['pipe_temperature_proxy_path']]
    template.update(contract=e['control_volumes'], tl=record(e['topology']), thermal=record(e['thermal_topology']),
                    assignment=assignment, boundary=record(e['boundary']))
    expected = old['C1_transient_EQ9_EQ10']['channels']
    c2 = local_cycle(x, x['full'], 0, 10000, template)
    prior = record(s['C2_readback'])
    archived = record(prior['cycle_reviews'][1]['artifact'])
    return c2, template, plan, init, original, expected, archived, prior


def audit_mechanism(x, y, scope):
    _, _, plan, init, original, expected, archived, _ = scope
    out, _ = check_cycle(x['e'], y, plan, init, original, x['design'], expected, cold_start=False)
    if set(out['checks']) != set(archived['checks']) or len(out['checks']) != 15:
        raise ValueError('The original full-cycle warm gate set has changed')
    gate = bool(all(out['checks'].values()))
    capacity = bool(out['original_diagnostic_capacity_conditions_met'])
    return out, gate, capacity


def compact_numbers(g):
    b = g['cycle_review']
    e = b['energy_boundaries']
    return dict(performance={k: b['transient_EQ9_EQ10'][k] for k in METRICS},
                net_expanded_stock_including_phase_J=e['expanded_sensible_liquid_and_elastic_inventory_change_J']
                    + e['solid_chemical_inventory_change_J'],
                expanded_energy_residual_J=e['conserved_expanded_thermal_endpoint_residual_J'],
                external_thermal_sources_only_J=e['external_thermal_sources_only_J'],
                actual_SE_shaft_J=e['actual_SE_shaft_signed_work_J'],
                nominal_SMA_hydraulic_work_J=e['supplemental_SMA_hydraulic_signed_work_J'],
                phase_mean_bed_swings=b['phase']['mean_bed_swings'],
                routed_stock_deltas_J={r['tag']: r['expanded_E_change_J'] for r in g['routed_stocks']})


def passed_for_candidate(prefix, entry, mechanism, capacity):
    return bool(exact(prefix) and prefix['window_samples'] == 501 and exact(entry) and
                entry['window_samples'] == 1 and mechanism and capacity)


def audit(a, c, s, x, ae, afull):
    path = Path(c['fresh_output_root'])/ARM/'execution.json'
    if a.execution.resolve() != path.resolve():
        raise ValueError('Wrong C3 evidence destination')
    e = verified(path, a.execution_sha256)
    result = dict(schema='ecc_sma_routed_warm_C3_readback_v1', source=info(path, a.execution_sha256),
                  registration=info(a.registration, a.registration_sha256),
                  C3_scope_pass=False, C3_original_and_routed_mechanism_pass=False, C3_capacity_pass=False,
                  candidate_may_be_quarantined_for_separate_next_seam_audit=False,
                  restart_eligible=False, production_recovery_allowed=False, Table4_eligible=False,
                  native_periodic_steady_state_qualified=False, independent_steady_window_verified=False,
                  full_cycle_mechanism_evaluated=False)
    if e['collection_complete']:
        e, digest = checked_arm_execution(path, ARM, WINDOW, s, a.registration_sha256, x,
                                           s['C2_operating_point'], x['q']['named_public_memory'])
        if (digest != a.execution_sha256 or e['warm_handoff_sha256'] != c['warm_handoff']['sha256']
                or e['command_hashes'] != ae['command_hashes'] or e['process_pid'] == ae['process_pid']
                or not e['terminal_state_held_in_memory_until_review'] or 'candidate' in e):
            raise ValueError('Wrong tested command chain or premature C3 state export')
        name = Path(__file__).name
        check_producer(name, e['execution_commit'], e['independent_readback_source_sha256'])
        if sha256(Path(__file__)) != e['independent_readback_source_sha256']:
            raise ValueError('Changed C3 verifier')
        t, full, clocks = arm_packets(e, path.parent, *WINDOW)
        p = {k: dict(row, time_s=row['time_s'][:501], values=row['values'][:501]) for k, row in full.items()}
        prefix = compare_packet(afull, p, *ARMS['anchor'], reference_origin=WINDOW[0])
        entry = compare_packet(x['full'], first_sample(full), WINDOW[0], WINDOW[0])
        scope = mechanism_context(s, x)
        old, template, *_, archived, prior = scope
        now = local_cycle(x, full, WINDOW[0], WINDOW[0], template)
        g, mechanism, capacity = audit_mechanism(x, now, scope)
        passed = passed_for_candidate(prefix, entry, mechanism, capacity)
        drift = routed_drift(old, now, x['design'], endpoint_seconds=(20,30))
        before = prior['two_cycle_observed_drift']['legacy_formula_on_observed_beds_and_sink_stocks']
        after = drift['legacy_formula_on_observed_beds_and_sink_stocks']
        comparison = {k: dict(C1_to_C2=before[k]['value'], C2_to_C3=after[k]['value'], **{
            'limit': after[k]['limit'], 'within_limit': after[k]['within_limit']}) for k in after}
        g['absolute_window_s'] = [WINDOW[0]*DT, WINDOW[1]*DT]
        cycle = path.with_name('cycle_03_review.json')
        write(cycle, g)
        result.update(sample_count=len(t), max_native_clock_roundoff_from_storage_s=clocks,
            exact_warm_prefix=prefix, exact_C2_terminal_entry=entry,
            original_C2_source=info(Path(s['C2_execution']['path']), s['C2_execution']['sha256']),
            C3_scope_pass=passed, C3_original_and_routed_mechanism_pass=mechanism, C3_capacity_pass=capacity,
            full_cycle_mechanism_evaluated=True, candidate_may_be_quarantined_for_separate_next_seam_audit=passed,
            cycle_review=info(cycle), C3_cycle_checks=g['checks'], C3_failed_cycle_checks=g['failed_mechanism_checks'],
            C2_to_C3_observed_drift=drift, original_drift_comparison=comparison,
            C2_transient=compact_numbers(archived), C3_transient=compact_numbers(g),
            native_sim_wall_s=e['sim_wall_s'], native_vendor_wall_s=e['vendor_wall_s'],
            C3_inventory_delta_top=sorted(g['cycle_review']['native_balance']['components'],
                key=lambda r: abs(r['endpoint_energy_change_J']), reverse=True)[:8])
    else:
        result.update(failure=e['failure'], simulation_calls=e['simulation_calls'],
                      physics_completed=e['physics_completed'], stop_event=e.get('solver_event'),
                      sim_error=e.get('sim_error'), capture_issues=e.get('capture_issues'))
    verify_protected(x['protected'])
    result['protected_inputs_unchanged'] = True
    out = path.with_name('independent_C3_readback.json')
    write(out, result)
    print('C3_READBACK_JSON=' + json.dumps(info(out) | {'C3_scope_pass': result['C3_scope_pass']}))
    return 0 if result['C3_scope_pass'] else 2


def main(a):
    c, s, x, ae, afull = registered_inputs(a)
    if a.execution:
        return audit(a, c, s, x, ae, afull)
    scope = mechanism_context(s, x)
    replay, mechanism, capacity = audit_mechanism(x, scope[0], scope)
    if (not mechanism or not capacity or compact_numbers(replay) != compact_numbers(scope[-2])):
        raise ValueError('New absolute-window reader did not replay the archived C2 mechanism and metrics')
    if a.preflight:
        print('PREFLIGHT_C3_VERIFIED: same-model entry; 15 warm C2 gate and metric replay; protected sources.')
        return 0
    root = Path(c['fresh_output_root'])
    root.mkdir()
    args = (REPO, a.registration, a.registration_sha256, root, ARM, '', '', sys.executable)
    result = dict(schema='ecc_sma_routed_warm_C3_result_v1', registration=info(a.registration,a.registration_sha256),
                  MATLAB=launch(a.matlab, root, ARM, args), C3_scope_pass=False, candidate_written=False,
                  periodic_steady_state_qualified=False, production_recovery_allowed=False, Table4_eligible=False)
    receipt = result['MATLAB']
    records = root/ARM
    review, decision = records/'independent_C3_readback.json', records/'terminal_state_decision.json'
    if review.is_file():
        r = info(review)
        result['readback'] = r
        result['C3_scope_pass'] = record(r)['C3_scope_pass']
    if decision.is_file():
        r = info(decision)
        d = record(r)
        result['terminal_decision'] = r
        if d['written']:
            result['candidate_written'] = bool(receipt['completed'] and result['C3_scope_pass']
                and receipt['terminal']['terminal_written'] and receipt['terminal']['terminal_decision_sha256']==r['sha256']
                and same_record(result['readback'], {'path':d['readback_path'], 'sha256':d['readback_sha256']})
                and Path(d['path']).resolve() == records.resolve()/'QUARANTINE_routed_C3_operating_point.mat'
                and d['snapshot_s'] == 30 and not d['restart_eligible'] and not d['production_recovery_allowed']
                and d['sha256'] == sha256(Path(d['path'])))
    verify_protected(x['protected'])
    p = root/'C3_result.json'
    write(p, result)
    print('FINAL_JSON=' + json.dumps(info(p) | {'C3_scope_pass': result['C3_scope_pass'],
                                               'candidate_written': result['candidate_written']}))
    return 0 if result['candidate_written'] else 2


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    task = cli.add_mutually_exclusive_group(required=True)
    task.add_argument('--preflight', action='store_true')
    task.add_argument('--execution', type=Path)
    task.add_argument('--matlab', type=Path)
    cli.add_argument('--execution-sha256')
    a = cli.parse_args()
    if bool(a.execution) != bool(a.execution_sha256):
        cli.error('Audit requires both exact execution path and digest')
    a.registration = a.registration.resolve(strict=True)
    raise SystemExit(main(a))
