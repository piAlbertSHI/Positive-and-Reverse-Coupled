"""Qualify a bounded warm-state handoff by exact replay of the frozen native C2."""
import argparse
from pathlib import Path

from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SEPrechargedRestoreProbe import (
    DT, GROUPS, REPO, _candidate, _registration, check_execution, compare_execution_packets, load_native_reference,
)
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


EXEC_SCHEMA = 'ecc_se_warm_bridge_execution_v1'
REVIEW_SCHEMA = 'ecc_se_warm_bridge_readback_v1'
BRIDGE = (3560,10400)
WARM = (10400,10600)
EVENTS = (5000,8500,10000)
WARM_OP = 'QUARANTINE_native_warm_operating_point.mat'


def warm_registration(file, digest):
    s = verified(file,digest)
    if (s['schema'] != 'ecc_se_warm_bridge_probe_v1' or tuple(s['bridge_window_ticks']) != BRIDGE or
            tuple(s['warm_restore_window_ticks']) != WARM or tuple(s['bridge_event_ticks']) != EVENTS or
            s['production_recovery_allowed']):
        raise ValueError('Require exactly the preregistered bounded warm bridge and handoff')
    return s


def all_bitwise(packet_comparisons):
    return set(packet_comparisons) == set(GROUPS) and all(
        packet_comparisons[group]['trace_keys'] == packet_comparisons[group]['bitwise_matching_trace_keys'] == n
        for group,n in GROUPS.items())


def checked_source(e, link, parent_path, parent_sha, parent, parent_run, point_sha, tick):
    c = parent_run['candidate']
    if (Path(link['prefix_review_path']).resolve() != parent_path.resolve() or link['prefix_review_sha256'] != parent_sha or
            link['prefix_execution_sha256'] != parent['execution_sha256'] or
            link['prefix_process_pid'] != parent_run['process_pid'] or e['process_pid'] == parent_run['process_pid'] or
            link['operating_point_path'] != c['path'] or link['snapshot_s'] != tick*DT or
            link['operating_point_sha256'] != point_sha or parent['candidate_sha256'] != point_sha):
        raise ValueError('Source OP was substituted, mistimed or not loaded in a separate process')


def check_moving_gate(s, base, ref, data, bridge_run):
    pfile = REPO/s['moving_prefix_review_relative_path']
    p = verified(pfile,s['moving_prefix_review_sha256'])
    q = verified(REPO/s['moving_restore_review_relative_path'],s['moving_restore_review_sha256'])
    snap,stop = base['snapshot_tick'],base['stop_tick']
    if any(r['schema'] != 'ecc_se_moving_restore_readback_v1' or
           r['registration_sha256'] != s['moving_registration_sha256'] or
           r['reference_execution_sha256'] != base['reference_execution_sha256'] or
           not r['all_named_values_exact'] or r['production_recovery_allowed'] or not all_bitwise(r['packet_comparisons'])
           for r in (p,q)) or (p['arm'],q['arm']) != ('prefix','restore') or not p['short_probe_input_only'] or not (
           q['moving_stage2_disk_handoff_verified'] and q['separate_MATLAB_process']) or (
           p['absolute_ticks'],q['absolute_ticks']) != ([0,snap],[snap,stop]):
        raise ValueError('Moving-stage source lacks strict experimental readback')
    pe_file = Path(p['execution_path'])
    pe = verified(pe_file,p['execution_sha256'])
    qe = verified(Path(q['execution_path']),q['execution_sha256'])
    old_schema = 'ecc_se_moving_restore_execution_v1'
    check_execution(pe,base,ref,data,s['moving_registration_sha256'],0,snap,old_schema,False)
    check_execution(qe,base,ref,data,s['moving_registration_sha256'],snap,stop,old_schema,True)
    csha = _candidate(pe,pe_file,snap*DT)
    checked_source(qe,qe['prefix'],pfile,s['moving_prefix_review_sha256'],p,pe,csha,snap)
    checked_source(bridge_run,bridge_run['source'],pfile,s['moving_prefix_review_sha256'],p,pe,csha,snap)
    if (q['candidate_sha256'] != csha or bridge_run['moving_gate'] != dict(review_sha256=s['moving_restore_review_sha256'],
            execution_sha256=q['execution_sha256'], same_source_point_sha256=csha)):
        raise ValueError('Moving handoff was proved for a different OP')
    return csha


def scalar(packet, name, unit, block_suffix=None):
    found = [v for (p,n),v in packet.items() if n == name and (block_suffix is None or p.endswith(block_suffix))]
    if len(found) != 1 or found[0]['unit'] != unit or found[0]['values'].shape[1] != 1:
        raise ValueError('Missing physical witness channel: '+name)
    return found[0]['values'][:,0]


def witness(arm, drive, work, start):
    pi = scalar(work,'cv_PI_sma_state','model-signal')
    wall_a = scalar(drive,'wall_offset_A','m^3')
    wall_b = scalar(drive,'wall_offset_B','m^3')
    if arm != 'bridge':
        return dict(first_and_last_wall_offsets_m3=[[float(x[0]),float(x[-1])] for x in (wall_a,wall_b)],
                    first_and_last_SMA_PI=pi[[0,-1]].tolist(),
                    nonzero_warm_history_evolves=bool(pi[0] != 0 and pi[0] != pi[-1] and
                                                     wall_a[0] != 0 and wall_b[0] != 0 and
                                                     wall_a[0] != wall_a[-1] and wall_b[0] != wall_b[-1]))
    speed = scalar(drive,'v','m/s','/SE_SharedMechanicalDrive')
    forward = scalar(drive,'opening1','1')
    reverse = scalar(drive,'opening4','1')
    edges = {}
    for tick in EVENTS:
        j = tick-start
        sl = slice(j-1,j+2)
        edges[str(tick)] = dict(absolute_ticks=[tick-1,tick,tick+1],
            forward_valve=forward[sl].tolist(), reverse_valve=reverse[sl].tolist(),
            SMA_PI=pi[sl].tolist(), wall_offset_A_m3=wall_a[sl].tolist(), wall_offset_B_m3=wall_b[sl].tolist())
    a,b,c = (t-start for t in EVENTS)
    exercised = bool(speed[0] > 0 and (speed[b:c] < 0).any() and forward[a-1] > 0 and
                     forward[a] == forward[a+1] == 0 and reverse[b-1] == reverse[b] == 0 and reverse[b+1] > 0 and
                     reverse[c-1] > 0 and reverse[c] == reverse[c+1] == 0 and
                     pi[a-1] != 0 and pi[a] == 0 and pi[c-1] != 0 and pi[c] == 0)
    return dict(sampled_events=edges, scheduled_route_and_PI_events_observed=exercised,
                forward_shaft_motion_samples=int((speed[:a] > 0).sum()),
                reverse_shaft_motion_samples=int((speed[b:c] < 0).sum()),
                terminal_SMA_PI=float(pi[-1]), terminal_wall_offsets_m3=[float(wall_a[-1]),float(wall_b[-1])])


def review(registration, registration_sha, execution, execution_sha, output):
    s = warm_registration(registration,registration_sha)
    base = _registration(REPO/s['moving_registration_relative_path'],s['moving_registration_sha256'])
    ref,data = load_native_reference(base)
    e = verified(execution,execution_sha)
    arm = e['arm']
    if arm not in ('bridge','warm_restore'):
        raise ValueError('Wrong registered arm')
    bridge = arm == 'bridge'
    start,stop = BRIDGE if bridge else WARM
    check_execution(e,base,ref,data,registration_sha,start,stop,EXEC_SCHEMA,True)
    source = e['source']
    if bridge:
        input_sha = check_moving_gate(s,base,ref,data,e)
        candidate_sha = _candidate(e,execution,stop*DT,WARM_OP)
    else:
        pfile = Path(source['prefix_review_path'])
        p = verified(pfile,source['prefix_review_sha256'])
        if (p['schema'] != REVIEW_SCHEMA or p['arm'] != 'bridge' or p['registration_sha256'] != registration_sha or
                p['reference_execution_sha256'] != base['reference_execution_sha256'] or p['absolute_ticks'] != list(BRIDGE) or
                not p['warm_candidate_admitted_to_probe'] or not p['all_named_values_exact'] or
                not all_bitwise(p['packet_comparisons']) or p['production_recovery_allowed']):
            raise ValueError('Warm OP lacks a passed bridge readback')
        parent_file = Path(p['execution_path'])
        parent = verified(parent_file,p['execution_sha256'])
        check_execution(parent,base,ref,data,registration_sha,*BRIDGE,EXEC_SCHEMA,True)
        check_moving_gate(s,base,ref,data,parent)
        input_sha = _candidate(parent,parent_file,start*DT,WARM_OP)
        checked_source(e,source,pfile,source['prefix_review_sha256'],p,parent,input_sha,start)
        candidate_sha = None
    packets = compare_execution_packets(e,data,start,stop,EVENTS if bridge else ())
    drive,work = (load(Path(e['packets'][k]['path'])) for k in ('drive','workspace'))
    actual = witness(arm,drive,work,start)
    edge_matches = {str(t): sum(r['event_three_tick_bitwise_matching_trace_keys'][str(t)] for r in packets.values())
                    for t in (EVENTS if bridge else ())}
    exact = all_bitwise(packets)
    if bridge:
        memory = e['candidate']['named_memory']['SMAPressurePI_Integrator']
        physical = (actual['scheduled_route_and_PI_events_observed'] and
                    memory['min'] == memory['max'] == actual['terminal_SMA_PI'] != 0 and
                    all(v != 0 for v in actual['terminal_wall_offsets_m3']) and
                    all(n == sum(GROUPS.values()) for n in edge_matches.values()))
    else:
        physical = actual['nonzero_warm_history_evolves']
    result = dict(schema=REVIEW_SCHEMA, arm=arm, registration_sha256=registration_sha,
        execution_path=str(execution.resolve()), execution_sha256=execution_sha, review_sha256=sha256(Path(__file__)),
        reference_execution_sha256=base['reference_execution_sha256'], source_operating_point_sha256=input_sha,
        candidate_sha256=candidate_sha, absolute_ticks=[start,stop], process_pid=e['process_pid'],
        separate_MATLAB_process=True, no_interpolation=True, clock_roundoff_bound_in_ulps=16,
        all_named_values_exact=exact, scalar_values=sum(r['scalar_values'] for r in packets.values()),
        packet_comparisons=packets, three_tick_event_matching_trace_keys=edge_matches, physical_witness=actual,
        physical_memory_and_event_witness_pass=physical,
        warm_candidate_admitted_to_probe=bridge and exact and physical,
        bounded_warm_restart_verified=not bridge and exact and physical,
        production_recovery_allowed=False,long_warmup_qualified=False,periodic_or_Table4_qualified=False)
    write(output,result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','execution','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    parser.add_argument('--execution-sha256',required=True)
    a = parser.parse_args()
    result = review(a.registration,a.registration_sha256,a.execution,a.execution_sha256,a.output)
    print({k: result[k] for k in ('arm','absolute_ticks','scalar_values','all_named_values_exact',
          'physical_memory_and_event_witness_pass','warm_candidate_admitted_to_probe','bounded_warm_restart_verified')})
    if not (result['warm_candidate_admitted_to_probe'] or result['bounded_warm_restart_verified']):
        raise SystemExit(2)
