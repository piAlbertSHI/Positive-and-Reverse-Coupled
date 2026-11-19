"""Review a complete native successor cycle with an independently matched entry."""
import argparse
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SECompliantCycle import evaluate_cycle
from Review_HeatDriveECC_SEEndpointCost import (
    ENDPOINT, EXECUTION_SCHEMA, checked_logging, checked_packets, compare, restrict,
)
from Review_HeatDriveECC_SEPrechargedC2 import observed_drift
from Review_HeatDriveECC_SEPrechargedRestoreProbe import DT, REPO, _candidate, check_execution
from Review_HeatDriveECC_SEWarmBridge import all_bitwise, checked_source, scalar
from Review_HeatDriveECC_SEWarmC3 import (
    OP_NAME, OVERLAP, command_evidence, control_volumes, observations, read_inputs,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


CYCLE = (30000,40000)
CANDIDATE = 'QUARANTINE_native_C4_operating_point.mat'


def review(registration,digest,execution,execution_sha,output):
    s = verified(registration,digest)
    if (s['schema'] != 'ecc_se_native_successor_probe_v1' or tuple(s['native_ticks']) != CYCLE or
            tuple(s['entry_compare_ticks']) != ENDPOINT or s['production_recovery_allowed']):
        raise ValueError('Require the registered one-cycle successor, not production recovery')
    p = verified(REPO/s['endpoint_registration_relative_path'],s['endpoint_registration_sha256'])
    es = s['endpoint_review_sha256']
    proof = verified(REPO/s['endpoint_review_relative_path'],es)
    if (proof['schema'] != 'ecc_se_native_endpoint_cost_readback_v1' or
            proof['registration_sha256'] != s['endpoint_registration_sha256'] or tuple(proof['endpoint_ticks']) != ENDPOINT or
            not proof['same_native_endpoint_exact_and_advanced'] or proof['production_recovery_allowed'] or
            not proof['permits_only_consideration_of_a_registered_C4'] or proof['comparisons_cover_full_cycle_or_steady']):
        raise ValueError('An independent original-model entry check is required')
    _,base,reference,_,_,prior = read_inputs(REPO/p['c3_registration_relative_path'],p['c3_registration_sha256'])
    ref,d,plan,init,design,liquid = reference
    review_file = REPO/p['scoped_review_relative_path']
    r = verified(review_file,p['scoped_review_sha256'])
    old_file = Path(r['execution_path'])
    old = verified(old_file,r['execution_sha256'])
    h = _candidate(old,old_file,30,OP_NAME,require_nonzero_pi=False)
    if (r['rejected_diagnostic'] or r['production_recovery_allowed'] or
            proof['c3_execution_sha256'] != r['execution_sha256'] or proof['parent_review_sha256'] != p['scoped_review_sha256'] or
            proof['source_operating_point_sha256'] != h):
        raise ValueError('Entry was checked for a different or rejected C3 source')
    old_horizons,_ = command_evidence(old,old_file,ref,d)
    check_execution(old,base,ref,d,p['c3_registration_sha256'],OVERLAP[0],CYCLE[0],'ecc_se_native_c3_execution_v1',
                    True,command_horizons=old_horizons)
    arm = proof['arms']['c3_endpoint_on']
    entry_file = Path(arm['path'])
    entry = verified(entry_file,arm['sha256'])
    entry_horizons,_ = command_evidence(entry,entry_file,ref,d,last_tick=ENDPOINT[1])
    check_execution(entry,base,ref,d,s['endpoint_registration_sha256'],*ENDPOINT,EXECUTION_SCHEMA,True,command_horizons=entry_horizons)
    checked_source(entry,entry['source'],review_file,p['scoped_review_sha256'],r,old,h,CYCLE[0])
    entry_log = checked_logging(entry,True)
    e = verified(execution,execution_sha)
    if (e['arm'] != 'cycle4' or e['snapshot_error'] or e['process_pid'] == entry['process_pid'] or
            e['entry_proof'] != dict(review_sha256=es,entry_sha256=arm['sha256'],source_operating_point_sha256=h) or
            checked_logging(e,True) != entry_log):
        raise ValueError('Actual successor did not inherit the registered state and logging contract')
    checked_source(e,e['source'],review_file,p['scoped_review_sha256'],r,old,h,CYCLE[0])
    horizons,_ = command_evidence(e,execution,ref,d,last_tick=CYCLE[1])
    check_execution(e,base,ref,d,digest,*CYCLE,'ecc_se_native_c4_execution_v1',True,command_horizons=horizons)
    new_commands,entry_commands = (loadmat(obj['command_extension']['path'],simplify_cells=True)
                                   for obj in (e,entry))
    for field in ('extended_time_s','extended_values'):
        if not np.array_equal(new_commands[field][:ENDPOINT[1]+1].view(np.uint64),entry_commands[field].view(np.uint64)):
            raise ValueError('Command extension altered the checked entry history')
    if e['SMA_reset_command'] != entry['SMA_reset_command']:
        raise ValueError('Changed installed reset command on the entry window')
    packets = checked_packets(e,execution,CYCLE)
    expected = checked_packets(entry,entry_file,ENDPOINT)
    release = proof['right_window_checks']['c3_endpoint_on']['absolute_reset_release_tick']
    entry_match = compare(expected,restrict(packets,*ENDPOINT,CYCLE),*ENDPOINT,origin=CYCLE[0],events=(release,))
    usable = dict(d,time=np.arange(10001)*DT)
    for g,items in packets.items():
        usable['native' if g == 'storage' else g] = {k:dict(v,time_s=usable['time']) for k,v in items.items()}
    record,_ = evaluate_cycle(ref,usable,plan,init,design,liquid,cold_start=False,
                              expected_hex_routes=prior['transient_EQ9_EQ10']['channels'])
    previous_checks,previous,_ = observations(old,d,old_file)
    if not all_bitwise(previous_checks): raise ValueError('Frozen C3 reference changed')
    record['transient_EQ9_EQ10'].update(start_s=30,stop_s=40)
    drift = observed_drift(previous,usable,endpoint_seconds=(30,40))
    candidate = _candidate(e,execution,40,CANDIDATE,require_nonzero_pi=False)
    gates = {**record['check_results'],
             'diagnostic_pressure_dose_peak':record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
             'verified_independent_entry_exact':all_bitwise(entry_match)}
    failures = [k for k,v in gates.items() if not v]
    result = dict(schema='ecc_se_native_c4_readback_v1',registration_sha256=digest,execution_sha256=execution_sha,
        execution_path=str(execution.resolve()),process_pid=e['process_pid'],reviewer_sha256=sha256(Path(__file__)),
        entry_review_sha256=es,source_operating_point_sha256=h,candidate_sha256=candidate,
        absolute_cycle_ticks=list(CYCLE),entry_comparisons=entry_match,
        entry_scalar_values=sum(v['scalar_values'] for v in entry_match.values()),no_interpolation=True,
        observed_mechanism_and_design=record,control_volume_ledger=control_volumes(record,(30,40)),
        same_phase_C3_to_C4_drift=drift,diagnostic_gates=gates,failed_diagnostic_gates=failures,
        vendor_wall_s=e['vendor_wall_s'],terminal_reset_tick=40000,
        terminal_standard_PI=float(scalar(packets['workspace'],'cv_PI_sma_state','model-signal')[-1]),
        terminal_saved_PI=e['candidate']['named_memory']['SMAPressurePI_Integrator']['max'],
        rejected_diagnostic=bool(failures),candidate_may_only_enter_bounded_native_restore_audit=not failures,
        production_recovery_allowed=False,periodic_steady_state=False,table4_eligible=False)
    write(output,result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','execution','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    parser.add_argument('--execution-sha256',required=True)
    a = parser.parse_args()
    r = review(a.registration,a.registration_sha256,a.execution,a.execution_sha256,a.output)
    print({k:r[k] for k in ('entry_scalar_values','failed_diagnostic_gates','candidate_may_only_enter_bounded_native_restore_audit')})
    if r['rejected_diagnostic']: raise SystemExit(2)
