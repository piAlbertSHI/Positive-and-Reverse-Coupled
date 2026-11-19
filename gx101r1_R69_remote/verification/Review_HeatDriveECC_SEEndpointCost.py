"""Qualify a bounded native reset handoff and isolate the cost of statistics logging."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import DRIVE
from Review_HeatDriveECC_SEPrechargedRestoreProbe import (
    DT, GROUPS, REPO, _candidate, check_execution, checked_slice, compare_packet,
)
from Review_HeatDriveECC_SEWarmBridge import WARM, all_bitwise, checked_source, scalar
from Review_HeatDriveECC_SEWarmC3 import (
    OP_NAME, OVERLAP, READBACK_SCHEMA, command_evidence, read_inputs, trace_window,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


ENDPOINT = (30000,31100)
REPLAY = (10400,13600)
ARMS = ('c3_endpoint_on','c3_endpoint_off','stats_replay')
SETTING = 'SimscapeLogSimulationStatistics'
EXECUTION_SCHEMA = 'ecc_se_native_endpoint_cost_execution_v1'


def checked_logging(e, enabled):
    before,after = e['observation_settings_before'],e['observation_settings_effective']
    if (before[SETTING] != 'on' or before['SimscapeLogType'] != 'all' or
            float(before['SimscapeLogDecimation']) != 1 or
            after != dict(before,**{SETTING:'on' if enabled else 'off'})):
        raise ValueError('Logging contrast changed more than the preregistered statistics setting')
    times = e['vendor_wall_s']
    if set(times) != {'initialize','execute','terminate','total'} or not all(
            np.isfinite(t) and t >= 0 for t in times.values()) or times['execute'] <= 0:
        raise ValueError('Absent or invalid measured execution cost')
    return after


def checked_packets(e,path,window):
    if set(e['packets']) != set(GROUPS):
        raise ValueError('Incomplete native observation groups')
    packets = {}
    for g,n in GROUPS.items():
        rec = e['packets'][g];p = Path(rec['path'])
        if p.resolve().parent != path.resolve().parent or sha256(p) != rec['sha256']:
            raise ValueError('Substituted native packet: '+g)
        packet = load(p)
        if rec['columns'] != len(packet) or len(packet) != n:
            raise ValueError('Changed number of native traces: '+g)
        for row in packet.values():
            checked_slice(row['time_s'],*window)
        packets[g] = packet
    return packets


def compare(old,new,first,last,*,origin,events=()):
    return {g:compare_packet(old[g],new[g],first,last,events,reference_origin=origin) for g in GROUPS}


def restrict(data,first,last,window):
    return {g:trace_window(p,first,last,origin=window[0],end=window[1]) for g,p in data.items()}


def command_prefix(e,parent,execution,ref,d):
    horizons,_ = command_evidence(e,execution,ref,d,last_tick=ENDPOINT[1])
    old,new = (loadmat(q['command_extension']['path'],simplify_cells=True) for q in (parent,e))
    for name in ('extended_time_s','extended_values'):
        if not np.array_equal(old[name].view(np.uint64),new[name][:30001].view(np.uint64)):
            raise ValueError('Previous 0..30 s forcing changed')
    if np.any(new['extended_values'][30000:] != 0):
        raise ValueError('New observations must start with the scheduled valve-closed SE interval')
    return horizons


def right_window(e,packets,plan,window=ENDPOINT):
    u = np.asarray(e['SMA_reset_command'])
    n = window[1]-window[0]+1
    if u.shape != (n,) or not np.isin(u,[0,1]).all() or u[0] != 1 or u[-1] != 0 or (np.diff(u) > 0).any():
        raise ValueError('Not the original scheduled single reset-and-release window')
    release = int(np.flatnonzero(u == 0)[0])
    pi = scalar(packets['workspace'],'cv_PI_sma_state','model-signal')
    t = scalar(packets['drive'],'T_A','K','/SE_CompliantSharedPiston')
    pv = [scalar(packets['drive'],f'p_{side}','Pa','/SE_CompliantSharedPiston') for side in 'AB']
    p = [float(min(row.min() for row in pv)),float(max(row.max() for row in pv))]
    constitutive = next(v['values'] for (_,k),v in packets['workspace'].items() if k == 'ECC_constitutive21_output')
    phase = constitutive[:,42:84]
    locked = (np.max(abs(packets['drive'][DRIVE,'v']['values'])) <= 1e-11 and
              all(np.all(packets['drive'][DRIVE,k]['values'] == 0) for k in
                  ('requested_speed',*(f'opening{i}' for i in range(1,7)))))
    gates = dict(ordinary_PI_zero_during_scheduled_reset=bool(np.all(pi[u == 1] == 0)),
        PI_evolves_after_original_release=bool(np.any(pi[release:] != 0)),
        SE_valves_and_shaft_stay_closed_in_stage1=locked,
        piston_pressure_in_design_corridor=plan['design_corridor_Pa'][0] <= p[0] <= p[1] <= plan['design_corridor_Pa'][1],
        observed_phase_in_bounds=bool(((phase >= -1e-9)&(phase <= 1+1e-9)).all()),
        native_continuous_histories_advance=bool((t != t[0]).any() and (constitutive[-1] != constitutive[0]).any()))
    return dict(checks=gates,passed=all(gates.values()),absolute_reset_release_tick=window[0]+release,
                PI_samples=[float(pi[0]),float(pi[release]),float(pi[-1])],piston_pressure_min_max_Pa=p,
                phase_min_max=[float(phase.min()),float(phase.max())],
                piston_A_initial_and_final_temperature_K=t[[0,-1]].tolist(),not_a_full_cycle_mechanism_check=True)


def sampled_cost(path,expected_pid,start,stop):
    rows = [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]
    if len({r['run_id'] for r in rows}) != 1 or {r['process_pid'] for r in rows} != {expected_pid}:
        raise ValueError('Observer logs mixed distinct executions')
    times = {r['simulation_time_s']:r['wall_elapsed_s'] for r in rows if r['phase'] == 'solver_time_sample'}
    gap = times[stop]-times[start]
    if not np.isfinite(gap) or gap <= 0: raise ValueError('No valid sampled solver-wall interval')
    return gap


def review(registration,digest,root,hashes,out):
    s = verified(registration,digest)
    if (s['schema'] != 'ecc_se_native_endpoint_cost_probe_v1' or tuple(s['endpoint_probe_ticks']) != ENDPOINT or
            tuple(s['known_replay_ticks']) != REPLAY or s['only_altered_setting'] != SETTING or s['production_recovery_allowed']):
        raise ValueError('Require the exact registered native comparison')
    _,base,reference,warm_source,w,_ = read_inputs(REPO/s['c3_registration_relative_path'],s['c3_registration_sha256'])
    ref,d,plan,*_ = reference
    review_path = REPO/s['scoped_review_relative_path'];rs = s['scoped_review_sha256']
    r = verified(review_path,rs)
    if (r['schema'] != READBACK_SCHEMA or r['registration_sha256'] != s['c3_registration_sha256'] or
            r['requires_separate_native_terminal_restore'] is not True or r['endpoint_eligible_for_bounded_followon_audit'] or
            r['rejected_diagnostic'] or not r['overlap_bitwise_exact'] or r['production_recovery_allowed']):
        raise ValueError('Source was not limited to this endpoint diagnostic')
    parent_path = Path(r['execution_path'])
    parent = verified(parent_path,r['execution_sha256'])
    parent_horizons,_ = command_evidence(parent,parent_path,ref,d)
    check_execution(parent,base,ref,d,s['c3_registration_sha256'],OVERLAP[0],ENDPOINT[0],
                    'ecc_se_native_c3_execution_v1',True,command_horizons=parent_horizons)
    digest_op = _candidate(parent,parent_path,ENDPOINT[0]*DT,OP_NAME,require_nonzero_pi=False)
    base_packets = checked_packets(parent,parent_path,(OVERLAP[0],ENDPOINT[0]))
    packets = {};runs = {};links = {};gates = {};logging = {}
    for arm,dig in zip(ARMS,hashes,strict=True):
        path = root/arm/(arm+'_execution.json')
        e = verified(path,dig)
        window = REPLAY if arm == 'stats_replay' else ENDPOINT
        if e['arm'] != arm or e['snapshot_error'] or e.get('candidate'):
            raise ValueError('Unexpected case identity or saved diagnostic OP')
        logging[arm] = checked_logging(e,arm == 'c3_endpoint_on')
        horizons = None if window == REPLAY else command_prefix(e,parent,path,ref,d)
        check_execution(e,base,ref,d,digest,*window,EXECUTION_SCHEMA,True,command_horizons=horizons)
        if window == ENDPOINT:
            checked_source(e,e['source'],review_path,rs,r,parent,digest_op,ENDPOINT[0])
        else:
            wp,ws,rr,pr,point = warm_source
            checked_source(e,e['source'],wp,ws,rr,pr,point,WARM[0])
            if e['warm_gate']['execution_sha256'] != w['execution_sha256']:
                raise ValueError('Wrong independent warm-state receipt')
        packets[arm] = checked_packets(e,path,window)
        if window==ENDPOINT: gates[arm] = right_window(e,packets[arm],plan)
        runs[arm] = e
        links[arm] = dict(path=str(path.resolve()),sha256=dig,process_pid=e['process_pid'],
                          vendor_wall_s=e['vendor_wall_s'],sim_wall_s=e['sim_wall_s'])
    a,b,c = ARMS
    if runs[a]['SMA_reset_command'] != runs[b]['SMA_reset_command'] or not (
            runs[a]['observation_settings_before'] == runs[b]['observation_settings_before'] == runs[c]['observation_settings_before']):
        raise ValueError('The comparison does not isolate logging statistics')
    seam = {k:compare(base_packets,restrict(packets[k],ENDPOINT[0],ENDPOINT[0],ENDPOINT),
                      ENDPOINT[0],ENDPOINT[0],origin=OVERLAP[0]) for k in (a,b)}
    right = compare(packets[a],packets[b],*ENDPOINT,origin=ENDPOINT[0],events=(gates[a]['absolute_reset_release_tick'],))
    known = compare(base_packets,packets[c],*REPLAY,origin=OVERLAP[0],events=(13500,))
    baseline = REPO/s['matched_timing_relative_path']
    if sha256(baseline) != s['matched_timing_sha256']:
        raise ValueError('Original timing evidence changed')
    old_time = sampled_cost(baseline,parent['process_pid'],11,13)
    new_time = sampled_cost(root/c/'solver_time.jsonl',runs[c]['process_pid'],11,13)
    endpoint_ok = all(all_bitwise(seam[k]) and gates[k]['passed'] for k in (a,b))
    off_ok = endpoint_ok and all_bitwise(right) and all_bitwise(known)
    result = dict(schema='ecc_se_native_endpoint_cost_readback_v1',registration_sha256=digest,
        c3_execution_sha256=r['execution_sha256'],parent_review_sha256=rs,
        source_operating_point_sha256=digest_op,reviewer_sha256=sha256(Path(__file__)),arms=links,
        endpoint_ticks=list(ENDPOINT),replay_ticks=list(REPLAY),no_interpolation=True,observation_settings=logging,
        bitwise_seam=seam,right_window_checks=gates,bitwise_right_on_vs_off=right,bitwise_known_on_vs_off=known,
        same_native_endpoint_exact_and_advanced=endpoint_ok,
        stats_off_exact_on_both_observed_windows=off_ok,independent_uninterrupted_reference_after_30_s=False,
        comparisons_cover_full_cycle_or_steady=False,
        performance=dict(endpoint_vendor_execution_on_s=runs[a]['vendor_wall_s']['execute'],
            endpoint_vendor_execution_off_s=runs[b]['vendor_wall_s']['execute'],
            endpoint_on_over_off=runs[a]['vendor_wall_s']['execute']/runs[b]['vendor_wall_s']['execute'],
            historical_matched_observer_window_s=[11,13],history_on_s=old_time,replay_off_s=new_time,
            historical_on_over_off=old_time/new_time,not_a_full_cycle_performance_measurement=True),
        permits_only_consideration_of_a_registered_C4=endpoint_ok,production_recovery_allowed=False,
        periodic_steady_state=False,table4_eligible=False)
    write(out,result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','root','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    parser.add_argument('--execution-sha256',nargs=3,required=True,metavar='HASH')
    a = parser.parse_args()
    result = review(a.registration,a.registration_sha256,a.root,a.execution_sha256,a.output)
    print({k:result[k] for k in ('same_native_endpoint_exact_and_advanced','stats_off_exact_on_both_observed_windows','performance')})
    if not result['stats_off_exact_on_both_observed_windows']:
        raise SystemExit(2)
