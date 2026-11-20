"""Gate a same-model warm entry and active-flow disk split before any routed C3."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import traceback

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, checked_slice, compare_packet
from Review_HeatDriveECC_SMARoutedColdProbe import observed, peak, read_stock, read_trace
from Review_HeatDriveECC_SMARoutedCycle import read_packets
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256, verify_protected


DT = .001
ARMS = {'anchor': [20000, 20500], 'cut': [20000, 20250], 'resume': [20250, 20500]}
GROUPS = {'drive': 56, 'workspace': 36, 'sources': 52, 'storage': 606}
COLS = sum(GROUPS.values())
EXTEND = {f'SE_PhaseSynchronousValve_{i}' for i in range(1, 7)} | {'SE_compliant_requested_velocity'}
RUNNER = 'Run_HeatDriveECC_SMARoutedWarmProbe'
COMPONENT_REL = '+ecc_sma_routed/routed_inventory.ssc'
MODEL = 'heatdrive_ecc_coupled_se21'


def record(x):
    return verified(Path(x['path']), x['sha256'])


def same_record(a, b):
    return a['sha256'] == b['sha256'] and Path(a['path']).resolve() == Path(b['path']).resolve()


def registration(path, digest):
    s = verified(path, digest)
    if (s['schema'] != 'ecc_sma_routed_warm_handoff_v1' or s['native_step_s'] != DT
            or s['arms'] != ARMS or s['command_end_tick'] != 30000
            or s['min_stage1_peak_abs_flow_kg_s'] != .01
            or any(s[k] for k in ('production_recovery_allowed', 'periodic_gate_eligible', 'table4_eligible'))):
        raise ValueError('Not the registered bounded warm handoff')
    return s


def source_context(s):
    e, r, q = (record(s[k]) for k in ('C2_execution', 'C2_readback', 'C2_terminal_decision'))
    if (e['window_s'] != [0, 20] or not e['collection_complete'] or not e['physics_completed']
            or e['complete_state_imported'] or not r['C2_scope_pass'] or not r['both_original_and_routed_mechanism_pass']
            or not same_record(r['source'], s['C2_execution'])
            or not r['exact_C1_prefix']['bitwise_entire_prefix']
            or not q['written'] or not q['scope_pass'] or not same_record(q, s['C2_operating_point'])
            or not same_record({'path': q['execution_path'], 'sha256': q['execution_sha256']}, s['C2_execution'])
            or not same_record({'path': q['readback_path'], 'sha256': q['readback_sha256']}, s['C2_readback'])
            or q['snapshot_s'] != 20 or q['public_state_group_count'] != 73
            or any(z['restart_eligible'] or z['production_recovery_allowed'] for z in (r, q))):
        raise ValueError('Missing accepted C2 evidence or altered quarantine status')
    check_producer('Run_HeatDriveECC_SMARoutedColdProbe.m', e['execution_commit'], e['producer_sha256'])
    check_producer('Capture_HeatDriveECC_SECyclePackets.m', e['execution_commit'], e['collector_sha256'])
    p = s['protected_receipt']
    protected = verified(REPO/p['repo_path'], p['sha256'])['ProtectedAuthoritySHA256'].copy()
    lib = e['sealed_component_library']
    protected.update({e['model_path']: e['model_sha256'],
                      lib['path']: lib['sha256'],
                      str(Path(lib['path']).parent/COMPONENT_REL): e['component_source_sha256']})
    for x in (s['C2_operating_point'], s['C2_execution'], s['C2_readback'], s['C2_terminal_decision'],
              s['design'], e['boundary'], e['topology'], e['thermal_topology'], *e['packets'].values()):
        protected[x['path']] = x['sha256']
    verify_protected(protected)
    _, groups, full = read_packets(Path(s['C2_execution']['path']), e, 20000)
    if len(full) != COLS or {k: v['columns'] for k, v in e['packets'].items()} != GROUPS:
        raise ValueError('Missing C2 observation group')
    d = record(s['design'])
    bounds = d['sources']['original_bounds']
    geom = verified(REPO/bounds['path'], bounds['sha256'])['geometry']
    settings = e['control_volumes']['settings_tables']
    table = energy_tables(next(x['parameters'] for x in settings if x['block_path'] == geom['fluid_settings']))
    p = d['native_program']
    program = verified(REPO/p['path'], p['sha256'])
    limits = verified(Path(program['blow_plan_path']), program['blow_plan_sha256'])['pressure_domains_Pa']
    return dict(e=e, q=q, design=d, protected=protected, full=full, groups=groups, table=table, se_limits=limits)


def command_hash(t, y):
    return hashlib.sha256(np.asarray(t, dtype='<f8').tobytes() + np.asarray(y, dtype='<f8').tobytes()).hexdigest().upper()


def check_command_witness(e, old, folder):
    w = e['command_witness']
    p = Path(w['path'])
    if p.resolve() != (folder/'extended_command_witness.mat').resolve() or sha256(p) != w['sha256']:
        raise ValueError('Missing or changed independent command witness')
    a = loadmat(p, variable_names=['witness'], simplify_cells=True)['witness']
    names = list(a['names'])
    t, y = a['time_s'], a['values']
    checked_slice(t, 0, 30000)
    if (len(names) != len(EXTEND) or set(names) != EXTEND or y.shape != (30001, 7)
            or not np.isfinite(y).all() or not np.array_equal(y[20001:].view(np.uint64), y[1:10001].view(np.uint64))):
        raise ValueError('Not an exact periodic extension of the seven sampled commands')
    for i, n in enumerate(names):
        if (command_hash(t[:20001], y[:20001, i]) != old[n]
                or command_hash(t, y[:, i]) != e['command_hashes'][n]):
            raise ValueError(f'Original or extended command hash changed: {n}')
    return w


def arm_packets(e, folder, start, stop, *, groups=None):
    if {k: v['columns'] for k, v in e['packets'].items()} != (GROUPS if groups is None else groups):
        raise ValueError('Precise native observation groups are required')
    full = {}
    t = None
    max_clock_roundoff = {}
    for name in ('storage', 'drive', 'sources', 'workspace'):
        p = e['packets'][name]
        max_clock_roundoff[name] = 0.
        for k, row in observed(folder, p).items():
            clock = row['time_s']
            checked_slice(clock, start, stop)
            if k in full:
                raise ValueError('Overlapping observation groups')
            if t is None:
                t = clock  # Actual Simscape once-per-tick storage clock for the balances.
            max_clock_roundoff[name] = max(max_clock_roundoff[name], peak(t-clock))
            full[k] = row
    return t, full, max_clock_roundoff


def first_sample(data):
    return {k: dict(x, values=x['values'][:1], time_s=x['time_s'][:1]) for k, x in data.items()}


def exact(x, columns=COLS):
    return x['trace_keys'] == x['bitwise_matching_trace_keys'] == columns


def window_physics(context, data, t, floor, *, stock_faces=None):
    d = context['design']
    get = lambda p, k, u: read_trace(data, p, k, u, t)
    signal = lambda n: get(MODEL, n, 'model-signal')
    stock_faces = {} if stock_faces is None else stock_faces
    stocks = [read_stock(t, route, context['table'], get, shared_face=stock_faces.get(route['tag'],'A'))[0]
              for route in d['routes']]
    lo, hi = d['pressure_design']['original_pressure_box_Pa']
    se_lo, se_hi = context['se_limits']
    active = signal('mass_flow_sma_stage1_route_kgps')[:, 0]
    phase = signal('ECC_constitutive21_output')[:, 42:84]
    pump = MODEL+'/SMA Pressure Source (TL)'
    piston = MODEL+'/SE_CompliantSharedPiston'
    pa, pb = [signal('pump_pressure_sma_port_'+f+'_MPa')[:, 0]*1e6 for f in 'ab']
    q = get(pump, 'q_A', 'm^3/s')
    work = get(pump, 'power', 'W')
    imbalance = peak(get(pump, 'Phi_A', 'W')+get(pump, 'Phi_B', 'W')+work)
    bounds = lambda v: [float(np.min(v)), float(np.max(v))]
    retained = set(context['e']['control_volumes']['endpoint_chamber_paths'])-{r['block_path'] for r in d['routes']}
    sma = {p: bounds(get(p, 'p_I', 'Pa')) for p in sorted(retained)}
    sma.update(pump_A=bounds(pa), pump_B=bounds(pb))
    sma.update({r['tag']: r['pressure_Pa'] for r in stocks})
    se = {k: bounds(get(piston, k, 'Pa')) for k in ('p_A', 'p_B')}
    checks = dict(
        active_stage1_route=peak(active) >= floor,
        original_sma_pressure_box=all(lo <= a <= b <= hi for a, b in sma.values()),
        original_se_pressure_box=all(se_lo <= a <= b <= se_hi for a, b in se.values()),
        phase_bounds=phase.shape == (len(t), 42) and bool(((phase >= -1e-9) & (phase <= 1+1e-9)).all()),
        local_routed_laws_ports_and_ledgers=all(r['volume_positive'] and r['law_pass'] and r['linked_port_pass']
            and r['ledger']['mass_closure_pass'] and r['ledger']['energy_closure_pass'] for r in stocks),
        unchanged_pump_port_power_mode=peak(work) <= 1e-8 and imbalance <= 1e-8)
    return dict(checks=checks, stage1_flow_kg_s=bounds(active), phase_range=bounds(phase),
                phase_max_change_from_entry=peak(phase-phase[:1]), SMA_pressure_Pa=sma, SE_pressure_Pa=se,
                routed_stocks=stocks, pump_injected_peak_W=peak(work), pump_power_residual_W=imbalance,
                nominal_hydraulic_power_W=bounds((pa-pb)*-q), full_cycle_gates_applied=False)


def checked_arm_execution(x, arm, interval, s, digest, context, src, expected_memory, *, origin=2,
                          schema='ecc_sma_routed_warm_handoff_execution_v1', extended=True):
    digest_x = sha256(x)
    e = verified(x, digest_x)
    old = context['e']
    start, stop = interval
    lineage = f'C{origin}_execution'
    if (e['schema'] != schema or e['arm'] != arm
            or e['registration_sha256'] != digest or e['window_s'] != [start*DT, stop*DT]
            or e[lineage+'_sha256'] != s[lineage]['sha256']
            or not e['collection_complete'] or not e['physics_completed'] or e['simulation_calls'] != 1 or e['failure']
            or not e['used_complete_operating_point'] or e['source_state_modified'] or e['capture_issues']
            or e['production_recovery_allowed'] or e['Table4_eligible'] or e['MATLAB_release'] != '2025b'
            or e['solver_event'] != 'ReachedStopTime' or e['sim_error']
            or e['checksum_policy'] != 'error/error' or e['model_start_reference_s'] != 0
            or e['numerics']['after'] != old['numerics']['after'] or e['pump_power_spec'] != old['pump_power_spec']
            or e['model_sha256'] != old['model_sha256'] or Path(e['model_path']).resolve() != Path(old['model_path']).resolve()
            or not same_record(e['source'], src) or e['source']['snapshot_s'] != start*DT or e['imported_memory'] != expected_memory):
        raise ValueError('The fresh MATLAB arm does not implement the registered same-model import')
    for name, key in ((RUNNER+'.m', 'producer_sha256'), ('Load_HeatDriveECC_SMARoutedRuntime.m', 'runtime_sha256'),
                      ('Read_HeatDriveECC_SMARoutedCommands.m', 'command_reader_sha256'),
                      ('Capture_HeatDriveECC_SECyclePackets.m', 'collector_sha256')):
        check_producer(name, e['execution_commit'], e[key])
    changed = EXTEND if extended else set()
    if (record(e['boundary']) != record(old['boundary']) or e['original_command_hashes'] != old['commands']
            or set(e['command_hashes']) != set(old['commands']) or e['unchanged_command_count'] != len(old['commands'])-len(changed)
            or {k for k, v in e['command_hashes'].items() if old['commands'][k] != v} != changed):
        raise ValueError('Unexpected boundary registry or command change')
    return e, digest_x


def review(arm, folder, s, digest, context, prior, anchor):
    x = folder/'execution.json'
    start, stop = ARMS[arm]
    src = prior['candidate'] if arm == 'resume' else s['C2_operating_point']
    expected_memory = src['named_memory'] if arm == 'resume' else context['q']['named_public_memory']
    e, digest_x = checked_arm_execution(x, arm, (start, stop), s, digest, context, src, expected_memory)
    if arm == 'resume' and e['source_review_sha256'] != sha256(folder.parent/'cut'/'independent_review.json'):
        raise ValueError('The resume arm did not import after the independent cut decision')
    old = context['e']
    if arm == 'anchor':
        check_command_witness(e, old['commands'], folder)
    elif e['command_hashes'] != anchor['command_hashes'] or e['process_pid'] == anchor['process_pid']:
        raise ValueError('Require the same commands in an independent MATLAB process')
    if arm == 'resume' and e['process_pid'] == prior['process_pid']:
        raise ValueError('Cut and resume must use different MATLAB processes')
    t, full, roundoff = arm_packets(e, folder, start, stop)
    entry = compare_packet(context['full'], first_sample(full), start, start) if start == 20000 else None
    same = compare_packet(anchor['data'], full, start, stop, reference_origin=20000) if anchor else None
    phys = window_physics(context, full, t, s['min_stage1_peak_abs_flow_kg_s'])
    passed = (entry is None or exact(entry)) and (same is None or exact(same)) and all(phys['checks'].values())
    r = dict(schema='ecc_sma_routed_warm_handoff_readback_v1', arm=arm, execution=info(x, digest_x),
             process_pid=e['process_pid'], registration_sha256=digest, absolute_ticks=[start, stop],
             samples=len(t), max_native_clock_roundoff_from_storage_s=roundoff,
             entry_against_cold_C2_terminal=entry, trajectory_against_warm_anchor=same, physics=phys,
             sim_wall_s=e['sim_wall_s'], vendor_wall_s=e['vendor_wall_s'],
             scope_pass=passed, may_test_candidate_in_next_arm=False, production_recovery_allowed=False)
    if arm == 'cut':
        c = e['candidate']
        if (Path(c['path']).resolve() != (folder/'QUARANTINE_moving_cut.mat').resolve()
                or sha256(Path(c['path'])) != c['sha256'] or c['snapshot_s'] != stop*DT
                or c['production_recovery_allowed'] or {k: v['width'] for k,v in c['named_memory'].items()} != MEMORY_WIDTHS):
            raise ValueError('Unbound moving cut; not eligible to test')
        r.update(candidate=c, may_test_candidate_in_next_arm=passed)
    elif 'candidate' in e:
        raise ValueError('Non-cut arms must not save a checkpoint')
    write(folder/'independent_review.json', r)
    return r, dict(data=full, process_pid=e['process_pid'], command_hashes=e['command_hashes'])


def matlab_string(v):
    return "'" + str(v).replace("'", "''") + "'"


def launch(matlab, root, arm, args):
    body = f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log = root/(arm+'_stdout.log')
    with log.open('xb') as stream:
        code = subprocess.run([str(matlab), '-wait', '-batch', body], cwd=root,
                              stdout=stream, stderr=subprocess.STDOUT, check=False).returncode
    lines = log.read_text(encoding='utf-8', errors='replace').splitlines()
    verdicts = [q.split('=', 1)[1] for q in lines if q.startswith('FINAL_JSON=')]
    terminal = json.loads(verdicts[0]) if len(verdicts) == 1 else None
    x = root/arm/'execution.json'
    receipt = dict(arm=arm, process_exit=code, logfile=info(log), terminal=terminal)
    if x.is_file():
        receipt['execution'] = info(x)
    receipt['completed'] = bool(code == 0 and terminal and terminal['collection_complete'] and x.is_file() and
                                same_record(receipt['execution'], terminal))
    return receipt


def read_recoverable_anchor(root, registration_info, path, digest):
    s = verified(path, digest)
    prior_path = root/'handoff_result.json'
    original = verified(prior_path, s['original_result_sha256'])
    if (s['schema'] != 'ecc_sma_routed_warm_clock_readback_recovery_v1'
            or s['remaining_arms'] != ['cut', 'resume'] or s['anchor_rerun_allowed']
            or s['production_recovery_allowed'] or s['registration_sha256'] != registration_info['sha256']
            or not same_record(original['registration'], registration_info)
            or original['same_model_split_pass'] or original['completed'] or len(original['attempted']) != 1
            or {p.name for p in root.iterdir()} != {'anchor', 'anchor_stdout.log', 'handoff_result.json'}
            or (root/'anchor'/'independent_review.json').exists()):
        raise ValueError('Cannot resume this preregistered readback failure')
    x, = original['attempted']
    expected = dict(path=root/'anchor'/'execution.json', sha256=s['anchor_execution_sha256'])
    if (x['arm'] != 'anchor' or x['process_exit'] != 0 or not x['completed']
            or not same_record(x['execution'], expected) or not same_record(x['terminal'], expected)
            or sha256(root/'anchor_stdout.log') != x['logfile']['sha256']
            or record(expected)['process_pid'] != s['anchor_pid']):
        raise ValueError('Original anchor is not a completed immutable MATLAB execution')
    return dict(x, reused_completed_execution=True)


def main(a):
    s = registration(a.registration, a.registration_sha256)
    root = Path(s['fresh_output_root'])
    ctx = source_context(s)
    reg_info = info(a.registration, a.registration_sha256)
    recovery = getattr(a, 'clock_readback_recovery', None)
    if recovery:
        recovered = read_recoverable_anchor(root, reg_info, recovery, a.clock_readback_recovery_sha256)
        out = root/'handoff_result_after_clock_readback.json'
    else:
        root.mkdir()
        recovered = None
        out = root/'handoff_result.json'
    result = dict(schema='ecc_sma_routed_warm_handoff_result_v1', registration=reg_info,
                  anchor_itself_starts_from_20_s_OP=True, attempted=[], completed=[], same_model_split_pass=False,
                  periodic_gate_evaluated=False, production_recovery_allowed=False, Table4_eligible=False)
    if recovery:
        result['recovery_registration'] = info(recovery, a.clock_readback_recovery_sha256)
    anchor = prior = None
    bpath = root/'cut'/'independent_review.json'
    try:
        for arm in ARMS:
            b = (bpath, sha256(bpath)) if arm == 'resume' else ('', '')
            receipt = recovered if arm == 'anchor' and recovered else launch(
                a.matlab, root, arm, (REPO, a.registration, a.registration_sha256, root, arm, *b))
            result['attempted'].append(receipt)
            if not receipt['completed']:
                raise ValueError(f'{arm}: MATLAB exited without a qualifying execution (see captured terminal and log)')
            r, evidence = review(arm, root/arm, s, a.registration_sha256, ctx, prior, anchor)
            result['completed'].append(info(root/arm/'independent_review.json') | dict(arm=arm, scope_pass=r['scope_pass']))
            if not r['scope_pass']:
                raise ValueError(f'{arm}: retained an independent rejection; do not propagate the state')
            if arm == 'anchor':
                anchor = evidence
            prior = r
        verify_protected(ctx['protected'])
        result['same_model_split_pass'] = True
        result['protected_inputs_unchanged'] = True
    except Exception:
        result['failure'] = traceback.format_exc()
    write(out, result)
    print('FINAL_JSON=' + json.dumps(info(out) | {'same_model_split_pass': result['same_model_split_pass']}))
    return 0 if result['same_model_split_pass'] else 2


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registration', type=Path, required=True)
    p.add_argument('--registration-sha256', required=True)
    p.add_argument('--matlab', type=Path, required=True)
    p.add_argument('--clock-readback-recovery', type=Path)
    p.add_argument('--clock-readback-recovery-sha256')
    args = p.parse_args()
    if bool(args.clock_readback_recovery) != bool(args.clock_readback_recovery_sha256):
        p.error('Specify the clock readback recovery plan AND its exact digest')
    args.registration = args.registration.resolve(strict=True)
    raise SystemExit(main(args))
