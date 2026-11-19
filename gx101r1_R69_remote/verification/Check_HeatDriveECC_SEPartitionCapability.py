"""Read back the positive cold BE arm and retain the failed partition compile."""
import argparse
from pathlib import Path

from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEEndpointCost import checked_packets
from Review_HeatDriveECC_SEPrechargedRestoreProbe import compare_packet
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256


def terminal(path,digest,arm):
    e=verified(path,digest)
    if (e['schema']!='ecc_se_native_partition_capability_v1' or e['arm']!=arm or
            e['window_s']!=[0,.2] or e['MATLAB_release']!='2025b' or e['used_complete_operating_point'] or
            e['used_C200_or_C2_terminal_state'] or e['source_state_modified'] or e['production_recovery_allowed']):
        raise ValueError('Changed partition feasibility experiment scope')
    for f,key in (('Run_HeatDriveECC_SEPrechargedRestoreProbe.m','producer_sha256'),
                  ('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(f,e['execution_commit'],e[key])
    return e


def run(a):
    old=terminal(a.preflight,a.preflight_sha256,'partition_reference')
    good=terminal(a.reference,a.reference_sha256,'partition_reference')
    bad=terminal(a.candidate,a.candidate_sha256,'partition_robust')
    sol='NE_BACKWARD_EULER_ADVANCER'; p=good['partition_settings']
    if (old['collection_complete'] or old.get('stop_event') or old.get('packets') or
            good['registration_sha256']!=bad['registration_sha256'] or
            good['execution_commit']!=bad['execution_commit'] or good['process_pid']!=bad['process_pid'] or
            good['checkpoint_requested'] or bad['checkpoint_requested'] or
            not good['collection_complete'] or not good['physical_simulation_completed'] or
            p['LocalSolverChoice']!=sol or p['PartitionMethod']!='FAST' or
            good['stop_event']!='ReachedStopTime' or bad['stop_event']!='DiagnosticError' or
            bad['vendor_wall_s']['execute']!=0 or bad['physical_simulation_completed'] or bad['collection_complete'] or
            bad['partition_settings']!=dict(p,LocalSolverChoice='NE_PARTITIONING_ADVANCER',PartitionMethod='ROBUST') or
            good['model_sha256']!=bad['model_sha256'] or not bad['sim_error_message']):
        raise ValueError('Not the positive-control/compile-failure comparison')
    a_repo=REPO/'outputs_storage_audit'
    r0=verified(a_repo/'SE_continuous_C2_20261118/round_storage_closeout/continuous_C2_execution.json',
                good['reference_execution_sha256'])
    if (r0['model_sha256']!=good['model_sha256'] or sha256(Path(good['model_path']))!=good['model_sha256'] or
            sha256(REPO/'heatdrive_ecc_coupled_se21.slx')!=good['protected_model_sha256']):
        raise ValueError('Protected engine witnesses changed')
    actual=checked_packets(good,a.reference,(0,200)); comparison={}
    for name,packet in actual.items():
        witness=r0['packets'][name]; path=Path(witness['path'])
        if sha256(path)!=witness['sha256']:raise ValueError('Changed original C2 observation')
        comparison[name]=compare_packet(load(path),packet,0,200)
    write(a.output,dict(schema='ecc_se_native_partition_readback_v1',producer=info(Path(__file__)),
        preintegration_harness_error=info(a.preflight,a.preflight_sha256),reference=info(a.reference,a.reference_sha256),
        rejected_partition=info(a.candidate,a.candidate_sha256),
        reference_cold_prefix_comparison=comparison,reference_vendor_timing_s=good['vendor_wall_s'],
        partition_vendor_timing_s=bad['vendor_wall_s'],partition_compile_error=bad['sim_error_message'],
        may_try_other_solver_after_rethinking_equations=True,current_native_partitioning_supported=False,
        no_throughput_ratio_possible=True,promotable_operating_point=False,full_cycle_executed=False,table4_eligible=False))
    print(f'FINAL_JSON={a.output.resolve()} SHA256={info(a.output)["sha256"]}')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('preflight','reference','candidate'):
        p.add_argument('--'+name,type=Path,required=True); p.add_argument('--'+name+'-sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    run(p.parse_args())
