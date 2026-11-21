"""Advance a registered finite-bundle cycle from its last independently admitted full point."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from scipy.io import loadmat

from Analyze_HeatDriveECC_HHEXWarmProgress import stock_drift
from Review_HeatDriveECC_HHEXFiniteColdC1 import diagnostics
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, compare_packet
from Review_HeatDriveECC_SEWarmC3 import validate_command_array
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_HHEXDownstreamC3 import ARM as C3_ARM, NATIVE, WINDOW as C3_WINDOW, checked_run, full_gate
from Run_HeatDriveECC_HHEXDownstreamWarm import FACES, RETURN, common_rows, exact_entry
from Run_HeatDriveECC_HHEXFiniteWarmC3 import SCHEMA as C3_SCHEMA, TERMINAL as C3_OP, checked_inputs as c3_inputs
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    DT, EXTEND, MODEL, REPO, arm_packets, checked_arm_execution, command_hash, first_sample, info, launch, record,
    same_record, sha256, verify_protected, window_physics,
)


SCHEMA = 'ecc_sma_hhex_bundle_continuation'
REG = SCHEMA+'_registration_v1'
EXECUTION_SCHEMA = SCHEMA+'_execution_v1'
ENTRY, CYCLE = 'bundle_entry', 'bundle_cycle'
ENTRY_REVIEW, CYCLE_REVIEW = 'bundle_entry_readback.json', 'bundle_cycle_readback.json'
OP = 'QUARANTINE_HHEX_bundle_operating_point.mat'
RESULT = 'bundle_continuation_result.json'
CHANNELS = sum(NATIVE.values())


def bounds(index):
    if type(index) is not int or index < 4 or index > 200:
        raise ValueError('Require a consecutive registered warm cycle in [4, 200]')
    a, b = 10000*(index-1), 10000*index
    return (a, b), (a, a+500)


def exact_count(p, count):
    return p['window_samples'] == count and p['bitwise_matching_trace_keys'] == p['trace_keys'] == CHANNELS


def checked_terminal(run, z, p, q, reg, op, index, *, base=False):
    scope = 'C3_scope_pass' if base else 'scope_pass'
    first = 'exact_C2_terminal_entry' if base else 'exact_prior_terminal_entry'
    mechanism = 'C3_original_and_routed_mechanism_pass' if base else 'original_mechanism_pass'
    capacity = 'C3_capacity_pass' if base else 'capacity_pass'
    schema = C3_SCHEMA if base else SCHEMA
    return bool(
        run['completed'] and run['process_exit'] == 0 and run['terminal']['terminal_written']
        and z[scope] and p[scope] and p[mechanism] and p[capacity] and p['full_cycle_mechanism_evaluated']
        and p['signed_HHEX_and_shared_sink_pass'] and p['sample_count'] == 10001 and p['named_channels'] == CHANNELS
        and exact_count(p[first], 1) and exact_count(p['exact_warm_prefix'], 501)
        and p['candidate_may_be_quarantined_for_separate_next_seam_audit']
        and same_record(z['registration'], reg) and same_record(p['registration'], reg)
        and same_record(run['execution'], run['terminal']) and same_record(p['source'], run['execution'])
        and q['schema'] == schema+'_terminal_decision_v1' and q['written'] and q['scope_pass'] and q['readback_exit'] == 0
        and q['snapshot_s'] == 10*index and q['public_state_group_count'] == 73
        and q['registration_sha256'] == reg['sha256'] and q['execution_sha256'] == run['execution']['sha256']
        and run['terminal']['terminal_decision_sha256'] == z['terminal_decision']['sha256']
        and same_record(z['cycle_readback'], {'path': q['readback_path'], 'sha256': q['readback_sha256']})
        and not any(d['production_recovery_allowed'] for d in (z, p, q))
        and not z['Table4_eligible'] and not p['Table4_eligible'] and not p['restart_eligible'] and not q['restart_eligible']
        and {k: d['width'] for k, d in q['named_public_memory'].items()} == MEMORY_WIDTHS
        and Path(q['path']).resolve() == op and sha256(op) == q['sha256'])


def source_context(reg):
    r = record(reg)
    n = r['cycle_index']
    window, seam = bounds(n)
    root = Path(r['fresh_output_root']).resolve()
    if (r['schema'] != REG or r['native_step_s'] != DT or r['command_end_tick'] != window[1]
            or r['minimum_entry_stage1_peak_abs_flow_kg_s'] != .01 or not r['terminal_state_held_in_memory_until_review']
            or r['production_recovery_allowed'] or r['table4_eligible']):
        raise ValueError('Not a registered same-model continuation')
    anchor = r['base_C3_registration']
    base_reg = info(REPO/anchor['repo_path'], anchor['sha256'])
    b, ctx, c1, source, _, _ = c3_inputs(base_reg)
    x = ctx.x
    base_z = record(r['base_C3_result'])
    base_ex = base_z['cycle_matlab']['execution']
    e3 = checked_run(SimpleNamespace(registration_sha256=base_reg['sha256']), b, c1, source, base_ex, C3_ARM, C3_WINDOW)
    prior_reg = r['prior_registration']
    old, z = record(prior_reg), record(r['prior_result'])
    base = n == 4
    prev = Path(old['fresh_output_root']).resolve()
    pin = prev/(C3_ARM if base else CYCLE)
    ex = z['cycle_matlab']['execution']
    res = r['prior_result']
    if (root in (prev, Path(b['fresh_output_root']).resolve()) or Path(res['path']).resolve() != prev/(
            'finite_bundle_warm_C3_result.json' if base else RESULT) or Path(ex['path']).resolve() != pin/'execution.json'
            or z['schema'] != (C3_SCHEMA if base else SCHEMA)+'_result_v1' or not z['candidate_written']
            or not same_record(z['registration'], prior_reg) or not same_record(base_z['registration'], base_reg)
            or not base_z['C3_scope_pass'] or not base_z['candidate_written'] or base_z['production_recovery_allowed']
            or base_z['Table4_eligible'] or not base_z['cycle_matlab']['completed']):
        raise ValueError('Prior result does not have the exact registered accept-and-export lineage')
    if base:
        if not same_record(res, r['base_C3_result']) or not same_record(prior_reg, base_reg):
            raise ValueError('C4 must use the exact retained real C3')
        e = e3
    else:
        if (old['schema'] != REG or old['cycle_index'] != n-1 or z['cycle_index'] != n-1
                or old['base_C3_registration'] != anchor or not same_record(old['base_C3_result'], r['base_C3_result'])):
            raise ValueError('The prior must be the immediately preceding cycle in the same bundle chain')
        parent = record(old['prior_result'])
        parent_q = record(parent['terminal_decision'])
        if not parent_q['written'] or not same_record(parent_q, old['prior_operating_point']):
            raise ValueError('The preceding import did not use its own independently admitted point')
        e, digest = checked_arm_execution(Path(ex['path']), CYCLE, bounds(n-1)[0], {'C3_execution': base_ex},
            prior_reg['sha256'], c1, old['prior_operating_point'], parent_q['named_public_memory'],
            origin=3, schema=EXECUTION_SCHEMA)
        if (e['cycle_index'] != n-1 or digest != ex['sha256'] or not same_record(e['entry_readback'], z['entry_readback'])
                or e['prior_result_sha256'] != old['prior_result']['sha256']
                or e['prior_execution_sha256'] != parent['cycle_matlab']['execution']['sha256']
                or e['prior_readback_sha256'] != parent['cycle_readback']['sha256']):
            raise ValueError('Changed immediately preceding execution or entry witness')
    p, q = (record(z[k]) for k in ('cycle_readback', 'terminal_decision'))
    op = pin/(C3_OP if base else OP)
    if (not same_record(q, r['prior_operating_point']) or not e['terminal_state_held_in_memory_until_review']
            or not checked_terminal(z['cycle_matlab'], z, p, q, prior_reg, op, n-1, base=base)):
        raise ValueError('Prior gate or full Operating Point is not admitted')
    check_producer('Run_HeatDriveECC_HHEXFiniteWarmC3.py' if base else Path(__file__).name,
                   e['execution_commit'], e['independent_readback_source_sha256'])
    d = x['design']['reference']
    horizons = record(info(REPO/d['path'], d['sha256']))['two_cycle_program']['existing_input_horizons_s']
    signed_horizons = dict(horizons, **dict.fromkeys(EXTEND, [0, window[1]*DT]))
    if any(start != 0 or stop < window[1]*DT for start, stop in signed_horizons.values()):
        raise ValueError('An original non-extended command does not span the new cycle')
    _, template, plan, init, design, routes, original, _ = mechanism_context(ctx.old, x)
    shift = dict(template, tl=c1['tl'], thermal=c1['thermal'], boundary=record(c1['e']['boundary']))
    start = window[0]-10000
    _, raw, _ = arm_packets(e, pin, start, window[0], groups=NATIVE)
    previous = local_cycle(x, common_rows(x, raw), start, start, shift)
    names = set(original['checks'])
    prev_checks = p['C3_cycle_checks' if base else 'cycle_checks']
    if len(names) != 15 or names != set(prev_checks) or not all(prev_checks.values()):
        raise ValueError('Previous evidence did not pass exactly the original 15 warm gates')
    refs = (reg, r['base_C3_result'], prior_reg, res, ex, r['prior_operating_point'], z['cycle_readback'],
            z['terminal_decision'], z['cycle_diagnostics'], p['cycle_review'], e['boundary'],
            z['cycle_matlab']['logfile'], *e['packets'].values())
    x['protected'].update({a['path']: a['sha256'] for a in refs})
    verify_protected(x['protected'])
    return SimpleNamespace(reg=reg, r=r, ctx=ctx, x=x, c1=c1, n=n, window=window, seam=seam, root=root,
        base_ex=base_ex, ex=ex, e=e, z=z, q=q, prior=p, original_names=names, plan=plan, init=init, design=design,
        routes=routes, raw=raw, previous=previous, shift=shift, horizons=signed_horizons)


def checked_native(c, ref, arm, window):
    p = Path(ref['path'])
    if p.resolve() != c.root/arm/'execution.json':
        raise ValueError('Native execution was not recorded in the registered arm')
    e, digest = checked_arm_execution(p, arm, window, {'C3_execution': c.base_ex}, c.reg['sha256'],
        c.c1, c.r['prior_operating_point'], c.q['named_public_memory'], origin=3, schema=EXECUTION_SCHEMA)
    if (digest != ref['sha256'] or e['cycle_index'] != c.n or not e['finite_bundle_C1_origin']
            or e['C1_execution_sha256'] != c.c1['C1_execution']['sha256']
            or e['prior_execution_sha256'] != c.ex['sha256'] or e['prior_result_sha256'] != c.r['prior_result']['sha256']
            or e['prior_readback_sha256'] != c.z['cycle_readback']['sha256'] or e['return_observation'] != RETURN
            or e['command_horizons_s'] != c.horizons or e['process_pid'] in (c.e['process_pid'], c.c1['e']['pid'])
            or 'candidate' in e):
        raise ValueError('Native arm changed the registered source, command coverage or export order')
    return e


def command_witness(c, e):
    ref = e['command_witness']
    path = c.root/ENTRY/'extended_command_witness.mat'
    if Path(ref['path']).resolve() != path or sha256(path) != ref['sha256']:
        raise ValueError('Missing exact command extension witness')
    w = loadmat(path, variable_names=['witness'], simplify_cells=True)['witness']
    t, values = w['time_s'], w['values']
    validate_command_array(dict(names=w['names'], prefix_time_s=t[:20001], prefix_values=values[:20001],
        extended_time_s=t, extended_values=values), c.window[1])
    prior_count = c.window[0]+1
    for j, name in enumerate(w['names']):
        y = values[:, j]
        if (command_hash(t[:20001], y[:20001]) != e['original_command_hashes'][name]
                or command_hash(t[:prior_count], y[:prior_count]) != c.e['command_hashes'][name]
                or command_hash(t, y) != e['command_hashes'][name]):
            raise ValueError('Old or new actual command digest changed: '+name)
    return ref


def entry_evidence(c, ref):
    e = checked_native(c, ref, ENTRY, c.seam)
    folder = c.root/ENTRY
    if any(folder.glob('QUARANTINE_*.mat')) or 'terminal_state_held_in_memory_until_review' in e:
        raise ValueError('The short verification must not export a state')
    w = command_witness(c, e)
    t, raw, clocks = arm_packets(e, folder, *c.seam, groups=NATIVE)
    common_rows(c.x, raw)
    first = compare_packet(c.raw, first_sample(raw), c.seam[0], c.seam[0], reference_origin=c.window[0]-10000)
    physics = window_physics(c.x, raw, t, c.r['minimum_entry_stage1_peak_abs_flow_kg_s'], stock_faces=FACES)
    p = dict(schema=SCHEMA+'_entry_readback_v1', registration=c.reg, execution=ref,
        source_operating_point=c.r['prior_operating_point'], command_witness=w, exact_prior_terminal_entry=first,
        physical_window=physics, scope_pass=exact_entry(first, len(t), physics['checks']), samples=len(t),
        absolute_ticks=list(c.seam), max_native_clock_roundoff_from_storage_s=clocks, process_pid=e['process_pid'],
        checkpoint_written=False, production_recovery_allowed=False, Table4_eligible=False)
    return p, e, raw


def review_mechanism(c, raw, window):
    now = local_cycle(c.x, common_rows(c.x, raw), window[0], window[0], c.shift)
    g, _ = check_cycle(c.c1['e'], now, c.plan, c.init, c.design, c.x['design'], c.routes, cold_start=False, stock_faces=FACES)
    if len(g['checks']) != 15 or set(g['checks']) != c.original_names:
        raise ValueError('The 15 scientific mechanism gates changed')
    g['absolute_window_s'] = [k//1000 for k in window]
    return g, now


def cycle_readback(c, t, raw):
    g, now = review_mechanism(c, raw, c.window)
    try:
        diag = diagnostics(c.ctx, t, now, raw[MODEL, RETURN]['values'][:, 0])
    except ValueError as error:
        return g, None, str(error)
    start, stop = (k//1000 for k in c.window)
    d = dict(cycle=diag, transient=compact_numbers(g), periodic_gate_evaluated=False)
    d['adjacent_cycle_drift'] = routed_drift(c.previous, now, c.x['design'], endpoint_seconds=(start, stop))
    try:
        d['stage_mass_and_pressure'] = stock_drift(now, c.x['design']['routes'])
    except ValueError as error:
        d['stage_mass_reporting_error'] = str(error)
    return g, d, None


def audit(c, ref):
    folder = c.root/CYCLE
    if Path(ref['path']).resolve() != folder/'execution.json':
        raise ValueError('Run admission only inside the registered cycle directory')
    e = record(ref)
    p = dict(schema=SCHEMA+'_cycle_readback_v1', registration=c.reg, cycle_index=c.n, source=ref,
        prior_result=c.r['prior_result'], scope_pass=False, original_mechanism_pass=False, capacity_pass=False,
        signed_HHEX_and_shared_sink_pass=False, full_cycle_mechanism_evaluated=False,
        candidate_may_be_quarantined_for_separate_next_seam_audit=False, restart_eligible=False,
        periodic_gate_evaluated=False, production_recovery_allowed=False, Table4_eligible=False)
    if e['collection_complete']:
        e = checked_native(c, ref, CYCLE, c.window)
        ent = e['entry_readback']
        stored = record(ent)
        expected, short, witness = entry_evidence(c, stored['execution'])
        if (Path(ent['path']).resolve() != c.root/ENTRY/ENTRY_REVIEW or stored != expected or not stored['scope_pass']
                or not e['terminal_state_held_in_memory_until_review'] or short['process_pid'] == e['process_pid']
                or short['command_hashes'] != e['command_hashes'] or e['independent_readback_source_sha256'] != sha256(Path(__file__))):
            raise ValueError('Require one independent entry and the same commands in the full native run')
        check_producer(Path(__file__).name, e['execution_commit'], e['independent_readback_source_sha256'])
        t, raw, clocks = arm_packets(e, folder, *c.window, groups=NATIVE)
        head = {k: dict(v, time_s=v['time_s'][:501], values=v['values'][:501]) for k, v in raw.items()}
        prefix = compare_packet(witness, head, *c.seam, reference_origin=c.window[0])
        first = compare_packet(c.raw, first_sample(raw), c.window[0], c.window[0], reference_origin=c.window[0]-10000)
        g, diag, error = cycle_readback(c, t, raw)
        mechanism, capacity = all(g['checks'].values()), bool(g['original_diagnostic_capacity_conditions_met'])
        path = folder/'cycle_physics_review.json'
        write(path, g)
        signed = diag is not None and diag['cycle']['shared_sink_pass']
        if diag is not None:
            path_d = folder/'cycle_diagnostics.json'
            write(path_d, diag | dict(schema=SCHEMA+'_cycle_diagnostics_v1', source=ref, cycle_review=info(path)))
            p['cycle_diagnostics'] = info(path_d)
        passed = full_gate(prefix, first, mechanism, capacity) and signed
        p.update(scope_pass=passed, original_mechanism_pass=mechanism, capacity_pass=capacity,
            full_cycle_mechanism_evaluated=True, signed_HHEX_and_shared_sink_pass=signed,
            candidate_may_be_quarantined_for_separate_next_seam_audit=passed,
            exact_warm_prefix=prefix, exact_prior_terminal_entry=first, cycle_checks=g['checks'],
            failed_cycle_checks=g['failed_mechanism_checks'], cycle_review=info(path), sample_count=len(t),
            named_channels=len(raw), max_native_clock_roundoff_from_storage_s=clocks, cycle_diagnostics_error=error)
    else:
        p.update(failure=e['failure'], physics_completed=e['physics_completed'], simulation_calls=e['simulation_calls'],
                 solver_event=e.get('solver_event'), capture_issues=e.get('capture_issues'))
    verify_protected(c.x['protected'])
    dest = folder/CYCLE_REVIEW
    write(dest, p | dict(rejected_diagnostic=not p['scope_pass'], protected_inputs_unchanged=True))
    print('BUNDLE_READBACK_JSON='+json.dumps(info(dest) | {'scope_pass': p['scope_pass']}))
    return 0 if p['scope_pass'] else 2


def schedule(a, c):
    c.root.mkdir(exist_ok=False)
    args = (REPO, a.registration, c.reg['sha256'], c.root)
    entry = launch(a.matlab, c.root, ENTRY, (*args, ENTRY, '', ''))
    z = dict(schema=SCHEMA+'_result_v1', cycle_index=c.n, registration=c.reg, prior_result=c.r['prior_result'],
        entry_matlab=entry, entry_pass=False, scope_pass=False, candidate_written=False, periodic_gate_evaluated=False,
        production_recovery_allowed=False, Table4_eligible=False)
    if entry['completed']:
        try:
            p, _, _ = entry_evidence(c, entry['execution'])
            dest = c.root/ENTRY/ENTRY_REVIEW
            write(dest, p)
            z.update(entry_readback=info(dest), entry_pass=p['scope_pass'])
        except (KeyError, OSError, ValueError) as error:
            z['entry_readback_error'] = f'{type(error).__name__}: {error}'
    if z['entry_pass']:
        w = z['entry_readback']
        run = launch(a.matlab, c.root, CYCLE, (*args, CYCLE, w['path'], w['sha256'], sys.executable))
        z['cycle_matlab'] = run
        folder = c.root/CYCLE
        dest = folder/CYCLE_REVIEW
        if dest.is_file():
            z['cycle_readback'] = info(dest)
            p = record(z['cycle_readback'])
            z['scope_pass'] = p['scope_pass']
            if 'cycle_diagnostics' in p:
                record(p['cycle_diagnostics'])
                z['cycle_diagnostics'] = p['cycle_diagnostics']
        dest = folder/'terminal_state_decision.json'
        if dest.is_file():
            z['terminal_decision'] = info(dest)
            q = record(z['terminal_decision'])
            if q['written'] and 'cycle_readback' in z:
                z['candidate_written'] = checked_terminal(run, z, p, q, c.reg, folder/OP, c.n)
    verify_protected(c.x['protected'])
    dest = c.root/RESULT
    write(dest, z)
    print('FINAL_JSON='+json.dumps(info(dest) | {k: z[k] for k in ('cycle_index', 'entry_pass', 'scope_pass', 'candidate_written')}))
    return 0 if z['candidate_written'] else 2


def main(a):
    c = source_context(info(a.registration, a.registration_sha256))
    if a.execution:
        return audit(c, info(a.execution, a.execution_sha256))
    if a.preflight:
        w = c.window[0]-10000, c.window[0]
        g, _ = review_mechanism(c, c.raw, w)
        if g != record(c.prior['cycle_review']):
            raise ValueError('Exact original 15-gate and ledger replay of the last admitted cycle failed')
        print(f'BUNDLE_C{c.n}_READY: same exact admission, adjacent window, 28 complete command horizons.')
        return 0
    return schedule(a, c)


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
        cli.error('Native readback requires an exact execution path and digest')
    a.registration = a.registration.resolve(strict=True)
    if a.matlab:
        a.matlab = a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
