"""Witness one moving 20 s state import, then independently audit the downstream C3."""
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from Analyze_HeatDriveECC_HHEXStageSequencing import hhex_balance
from Review_HeatDriveECC_HHEXDownstreamColdC1 import cooling_observations
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, compare_packet
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_HHEXDownstreamWarm import (
    COLS, CYCLE_TICKS, EXEC_SCHEMA, FACES, RETURN, arm_output, common_rows, cycle_view,
    entire_replay_is_exact, exact_entry, reacquisition_reference, verified_sources,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    DT, GROUPS, MODEL, REPO, arm_packets, check_command_witness, checked_arm_execution,
    exact, first_sample, info, launch, record, same_record, sha256, verify_protected, window_physics,
)


ENTRY, ARM = 'D_C2_entry', 'D_C003'
SEAM, WINDOW = (20000,20500), (20000,30000)
ENTRY_REVIEW = 'independent_C3_entry_readback.json'
CYCLE_REVIEW = 'independent_C3_readback.json'
ENTRY_SCHEMA = 'ecc_sma_hhex_downstream_C3_entry_readback_v1'
TERMINAL = 'QUARANTINE_HHEX_downstream_C3_operating_point.mat'
NATIVE = GROUPS|{'workspace':37}


def registered_inputs(a):
    c=verified(a.registration,a.registration_sha256)
    if (c['schema']!='ecc_sma_hhex_downstream_warm_C3_registration_v1' or tuple(c['seam_ticks'])!=SEAM
            or tuple(c['absolute_ticks'])!=WINDOW or c['native_step_s']!=DT or c['command_end_tick']!=WINDOW[1]
            or c['minimum_entry_stage1_peak_abs_flow_kg_s']!=.01 or not c['terminal_state_held_in_memory_until_review']
            or c['production_recovery_allowed'] or c['table4_eligible']):
        raise ValueError('Require the one registered downstream warm C3 continuation')
    rr=c['C2_registration'];r2=info(REPO/rr['repo_path'],rr['sha256'])
    r,s,_,x,old,c1=verified_sources(SimpleNamespace(registration=Path(r2['path']),registration_sha256=r2['sha256']))
    former,_,seam,_=reacquisition_reference(r,s,c1,x)
    z=record(c['C2_result']);run=z['cycle_matlab'];p=record(z['cycle_readback']);q=record(z['terminal_decision'])
    root=Path(r['fresh_output_root']).resolve();dest=Path(c['fresh_output_root']).resolve()
    if (z['schema']!='ecc_sma_hhex_downstream_warm_C2_result_v1' or not same_record(z['registration'],r2)
            or Path(c['C2_result']['path']).resolve()!=root/'warm_C2_result.json' or dest==root
            or not z['reused_existing_entry'] or not z['entry_pass'] or not same_record(z['entry_readback'],seam)
            or not z['C2_scope_pass'] or not z['candidate_written'] or z['production_recovery_allowed']
            or z['Table4_eligible'] or not run['completed'] or run['process_exit']!=0 or not run['terminal']['terminal_written']
            or not p['C2_scope_pass'] or not p['C2_original_and_routed_mechanism_pass'] or not p['C2_capacity_pass']
            or not same_record(p['source'],run['execution']) or not same_record(p['registration'],r2)
            or p['post_exit_evidence_only'] or p['restart_eligible'] or not p['reference_C2_physics_ledger_equal']
            or not same_record(p['reference_C2_execution'],former) or not entire_replay_is_exact(p['exact_reference_C2_trajectory'])
            or not q['written'] or q['snapshot_s']!=20 or not q['scope_pass'] or q['restart_eligible']
            or q['production_recovery_allowed'] or q['public_state_group_count']!=73
            or {k:v['width'] for k,v in q['named_public_memory'].items()}!=MEMORY_WIDTHS
            or q['execution_sha256']!=run['execution']['sha256'] or q['readback_sha256']!=z['cycle_readback']['sha256']
            or run['terminal']['terminal_decision_sha256']!=z['terminal_decision']['sha256']
            or not same_record(q,c['C2_operating_point'])
            or Path(q['path']).resolve()!=root/'D_C002'/'QUARANTINE_HHEX_downstream_C2_operating_point.mat'):
        raise ValueError('C3 must use the real, independently captured downstream 20 s complete state')
    path=Path(run['execution']['path']);e,digest=arm_output(path,'D_C002',CYCLE_TICKS,r2['sha256'],s['source_operating_point'],c1)
    if digest!=run['execution']['sha256'] or not same_record(e['reference_C2_execution'],former):
        raise ValueError('The original capture lineage is not the registered physical replay')
    keep=(r2,c['C2_result'],c['C2_operating_point'],run['logfile'],run['execution'],z['cycle_readback'],z['terminal_decision'],
          p['cycle_review'],*e['packets'].values())
    x['protected'].update({j['path']:j['sha256'] for j in keep})
    verify_protected(x['protected'])
    return c,x,c1,old,dict(e=e,result=z,proof=p,q=q,execution=run['execution'])


def checked_run(a,c,c1,source,ref,arm,window):
    path=Path(ref['path']);expected=Path(c['fresh_output_root'])/arm/'execution.json'
    if path.resolve()!=expected.resolve():
        raise ValueError('Unexpected native run path')
    e,digest=checked_arm_execution(path,arm,window,{'C2_execution':source['execution']},a.registration_sha256,
                                  c1,c['C2_operating_point'],source['q']['named_public_memory'],schema=EXEC_SCHEMA)
    if (digest!=ref['sha256'] or e['C2_readback_sha256']!=source['result']['cycle_readback']['sha256']
            or e['return_observation']!=RETURN or e['process_pid']==source['e']['process_pid'] or 'candidate' in e):
        raise ValueError('Wrong source process or premature terminal export')
    return e


def review_entry(a,c,x,c1,source,receipt):
    ref=receipt['execution'];path=Path(ref['path'])
    e=checked_run(a,c,c1,source,ref,ENTRY,SEAM)
    if any(path.parent.glob('QUARANTINE_*.mat')):
        raise ValueError('Entry is read-only with respect to full operating points')
    w=check_command_witness(e,c1['e']['commands'],path.parent)
    e2=source['e'];_,full2,_=arm_packets(e2,Path(source['execution']['path']).parent,*CYCLE_TICKS,groups=NATIVE)
    t,full,clocks=arm_packets(e,path.parent,*SEAM,groups=NATIVE)
    common_rows(x,full)
    entry=compare_packet(full2,first_sample(full),SEAM[0],SEAM[0],reference_origin=CYCLE_TICKS[0])
    physics=window_physics(x,full,t,c['minimum_entry_stage1_peak_abs_flow_kg_s'],stock_faces=FACES)
    passed=exact_entry(entry,len(t),physics['checks'])
    verify_protected(x['protected'])
    result=path.with_name(ENTRY_REVIEW)
    write(result,dict(schema=ENTRY_SCHEMA,registration=info(a.registration,a.registration_sha256),execution=ref,
        C2_operating_point=c['C2_operating_point'],C2_execution=source['execution'],command_witness=w,
        exact_C2_terminal_entry=entry,physical_window=physics,scope_pass=passed,absolute_ticks=list(SEAM),
        process_pid=e['process_pid'],samples=len(t),max_native_clock_roundoff_from_storage_s=clocks,
        sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'],checkpoint_written=False,
        production_recovery_allowed=False,Table4_eligible=False))
    return info(result),passed


def reference_entry(a,c,x,c1,source,ref):
    z=record(ref);p=Path(ref['path']);root=Path(c['fresh_output_root'])/ENTRY
    if (p.resolve()!=(root/ENTRY_REVIEW).resolve() or z['schema']!=ENTRY_SCHEMA
            or not same_record(z['registration'],info(a.registration,a.registration_sha256))
            or not same_record(z['C2_operating_point'],c['C2_operating_point'])
            or not same_record(z['C2_execution'],source['execution']) or z['absolute_ticks']!=list(SEAM)
            or not z['scope_pass'] or not exact_entry(z['exact_C2_terminal_entry'],z['samples'],z['physical_window']['checks'])
            or z['checkpoint_written'] or z['production_recovery_allowed'] or z['Table4_eligible']):
        raise ValueError('No qualified independent moving entry for the downstream C3')
    e=checked_run(a,c,c1,source,z['execution'],ENTRY,SEAM)
    w=check_command_witness(e,c1['e']['commands'],root)
    if not same_record(w,z['command_witness']) or e['process_pid']!=z['process_pid']:
        raise ValueError('Short run or command evidence changed since entry admission')
    _,witness,_=arm_packets(e,root,*SEAM,groups=NATIVE)
    parts=(ref,z['execution'],w,*e['packets'].values())
    x['protected'].update({f['path']:f['sha256'] for f in parts})
    return e,witness


def full_gate(prefix, entry, mechanism, capacity):
    return bool(exact(prefix,COLS) and prefix['window_samples']==SEAM[1]-SEAM[0]+1
                and exact(entry,COLS) and entry['window_samples']==1 and mechanism and capacity)


def preflight(c,x,c1,old,source):
    scope=mechanism_context(old,x)
    _,template,plan,init,design,routes,*_=scope
    e2=source['e'];_,_,_,_,before=cycle_view(x,c1,template,e2,Path(source['execution']['path']))
    replay,_=check_cycle(c1['e'],before,plan,init,design,x['design'],routes,cold_start=False,stock_faces=FACES)
    replay['absolute_window_s']=[10,20]
    if replay!=record(source['proof']['cycle_review']) or len(replay['checks'])!=15 or not all(replay['checks'].values()):
        raise ValueError('The unchanged downstream gate/ledger does not replay the admitted C2')
    verify_protected(x['protected'])


def audit(a,c,x,c1,old,source):
    path=Path(c['fresh_output_root'])/ARM/'execution.json'
    if a.execution.resolve()!=path.resolve():
        raise ValueError('Wrong registered C3 evidence destination')
    ref=info(path,a.execution_sha256);e=record(ref)
    result=dict(schema='ecc_sma_hhex_downstream_C3_readback_v1',registration=info(a.registration,a.registration_sha256),
        source=ref,C2_operating_point=c['C2_operating_point'],C3_scope_pass=False,
        C3_original_and_routed_mechanism_pass=False,C3_capacity_pass=False,full_cycle_mechanism_evaluated=False,
        candidate_may_be_quarantined_for_separate_next_seam_audit=False,restart_eligible=False,
        native_periodic_steady_state_qualified=False,production_recovery_allowed=False,Table4_eligible=False)
    if e['collection_complete']:
        e=checked_run(a,c,c1,source,ref,ARM,WINDOW)
        if not e['terminal_state_held_in_memory_until_review'] or sha256(Path(__file__))!=e['independent_readback_source_sha256']:
            raise ValueError('Wrong verified live-terminal admission contract')
        check_producer(Path(__file__).name,e['execution_commit'],e['independent_readback_source_sha256'])
        se,witness=reference_entry(a,c,x,c1,source,e['entry_readback'])
        if se['process_pid']==e['process_pid'] or se['command_hashes']!=e['command_hashes']:
            raise ValueError('Require the same commands in a separate full-cycle process')
        t,full,clocks=arm_packets(e,path.parent,*WINDOW,groups=NATIVE)
        _,end2,_=arm_packets(source['e'],Path(source['execution']['path']).parent,*CYCLE_TICKS,groups=NATIVE)
        head={k:dict(v,time_s=v['time_s'][:501],values=v['values'][:501]) for k,v in full.items()}
        prefix=compare_packet(witness,head,*SEAM,reference_origin=WINDOW[0])
        entry=compare_packet(end2,first_sample(full),WINDOW[0],WINDOW[0],reference_origin=CYCLE_TICKS[0])
        _,base,plan,init,design,routes,*_=mechanism_context(old,x)
        template=dict(base,tl=c1['tl'],thermal=c1['thermal'],boundary=record(c1['e']['boundary']))
        now=local_cycle(x,common_rows(x,full),WINDOW[0],WINDOW[0],template)
        g,_=check_cycle(c1['e'],now,plan,init,design,x['design'],routes,cold_start=False,stock_faces=FACES)
        if len(g['checks'])!=15 or set(g['checks'])!=set(source['proof']['C2_cycle_checks']):
            raise ValueError('The original warm mechanism checks changed')
        mechanism=bool(all(g['checks'].values()));capacity=bool(g['original_diagnostic_capacity_conditions_met'])
        passed=full_gate(prefix,entry,mechanism,capacity)
        g['absolute_window_s']=[20,30];out=path.with_name('cycle_03_physics_review.json');write(out,g)
        result.update(C3_scope_pass=passed,C3_original_and_routed_mechanism_pass=mechanism,C3_capacity_pass=capacity,
            full_cycle_mechanism_evaluated=True,candidate_may_be_quarantined_for_separate_next_seam_audit=passed,
            exact_C2_terminal_entry=entry,exact_warm_prefix=prefix,C3_cycle_checks=g['checks'],
            C3_failed_cycle_checks=g['failed_mechanism_checks'],cycle_review=info(out),sample_count=len(t),named_channels=len(full),
            max_native_clock_roundoff_from_storage_s=clocks,sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'])
    else:
        result.update(failure=e['failure'],physics_completed=e['physics_completed'],simulation_calls=e['simulation_calls'],
                      solver_event=e.get('solver_event'),sim_error=e.get('sim_error'),capture_issues=e.get('capture_issues'))
    verify_protected(x['protected'])
    result['protected_inputs_unchanged']=True;result['rejected_diagnostic']=not result['C3_scope_pass']
    out=path.with_name(CYCLE_REVIEW);write(out,result)
    print('C3_READBACK_JSON='+json.dumps(info(out)|{'C3_scope_pass':result['C3_scope_pass']}))
    return 0 if result['C3_scope_pass'] else 2


def diagnostics(x,c1,old,source,review,folder):
    r=record(review);e=record(r['source']);_,base,*_=mechanism_context(old,x)
    e2=source['e'];t2,full2,_,template,before=cycle_view(x,c1,base,e2,Path(source['execution']['path']))
    t3,full3,_=arm_packets(e,folder,*WINDOW,groups=NATIVE)
    now=local_cycle(x,common_rows(x,full3),WINDOW[0],WINDOW[0],template)
    route,=(j for j in x['design']['routes'] if j['tag']=='hhex_sma')
    cycles={k:dict(cooling=cooling_observations(d,t,route,full[MODEL,RETURN]['values'][:,0],True),
                   HHEX_transport=hhex_balance(d,t,route,True))
            for k,d,t,full in (('C2',before,t2,full2),('C3',now,t3,full3))}
    path=folder/'C3_diagnostics.json'
    write(path,dict(schema='ecc_sma_hhex_downstream_C3_diagnostics_v1',readback=review,cycles=cycles,
        C2_to_C3_observed_drift=routed_drift(before,now,x['design'],endpoint_seconds=(20,30)),
        C2_transient=compact_numbers(record(source['proof']['cycle_review'])),C3_transient=compact_numbers(record(r['cycle_review'])),
        phase_from_current_cooling_excludes_inherited_entry_peak=True,periodic_gate_evaluated=False,
        production_recovery_allowed=False,Table4_eligible=False))
    return info(path)


def schedule(a,c,x,c1,old,source):
    root=Path(c['fresh_output_root']);root.mkdir()
    args=(REPO,a.registration,a.registration_sha256,root)
    result=dict(schema='ecc_sma_hhex_downstream_C3_result_v1',registration=info(a.registration,a.registration_sha256),
        C2_operating_point=c['C2_operating_point'],entry_pass=False,C3_scope_pass=False,candidate_written=False,
        periodic_gate_evaluated=False,production_recovery_allowed=False,Table4_eligible=False)
    entry=launch(a.matlab,root,ENTRY,(*args,ENTRY,'',''));result['entry_matlab']=entry
    if entry['completed']:
        try:
            ref,passed=review_entry(a,c,x,c1,source,entry)
            result.update(entry_readback=ref,entry_pass=passed)
        except Exception as error:
            result['entry_readback_error']=f'{type(error).__name__}: {error}'
    if result['entry_pass']:
        execution=launch(a.matlab,root,ARM,(*args,ARM,ref['path'],ref['sha256'],sys.executable));result['cycle_matlab']=execution
        folder=root/ARM;review=folder/CYCLE_REVIEW;decision=folder/'terminal_state_decision.json'
        if review.is_file():
            p=info(review);proof=record(p);result.update(cycle_readback=p,C3_scope_pass=proof['C3_scope_pass'])
        if decision.is_file():
            z=info(decision);q=record(z);result['terminal_decision']=z
            if q['written']:
                result['candidate_written']=bool(execution['completed'] and result['C3_scope_pass']
                    and execution['terminal']['terminal_written'] and execution['terminal']['terminal_decision_sha256']==z['sha256']
                    and q['execution_sha256']==execution['execution']['sha256']
                    and same_record(result['cycle_readback'],{'path':q['readback_path'],'sha256':q['readback_sha256']})
                    and q['snapshot_s']==30 and Path(q['path']).resolve()==(folder/TERMINAL).resolve()
                    and sha256(Path(q['path']))==q['sha256'] and not q['restart_eligible'] and not q['production_recovery_allowed'])
        if review.is_file() and proof['full_cycle_mechanism_evaluated']:
            try:
                result['cycle_diagnostics']=diagnostics(x,c1,old,source,p,folder)
            except Exception as error:
                result['cycle_diagnostics_error']=f'{type(error).__name__}: {error}'
    verify_protected(x['protected'])
    output=root/'warm_C3_result.json';write(output,result)
    print('FINAL_JSON='+json.dumps(info(output)|{k:result[k] for k in ('entry_pass','C3_scope_pass','candidate_written')}))
    return 0 if result['candidate_written'] else 2


def main(a):
    c,x,c1,old,source=registered_inputs(a)
    if a.execution:
        return audit(a,c,x,c1,old,source)
    preflight(c,x,c1,old,source)
    if a.preflight:
        print('PREFLIGHT_DOWNSTREAM_C3_VERIFIED: exact C2 capture, 20 s state SHA, 15 original gates and identical ledger.')
        return 0
    return schedule(a,c,x,c1,old,source)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    task=cli.add_mutually_exclusive_group(required=True)
    task.add_argument('--preflight',action='store_true')
    task.add_argument('--execution',type=Path)
    task.add_argument('--matlab',type=Path)
    cli.add_argument('--execution-sha256')
    a=cli.parse_args()
    if bool(a.execution)!=bool(a.execution_sha256):
        cli.error('Audit requires both exact execution path and digest')
    a.registration=a.registration.resolve(strict=True)
    if a.matlab:a.matlab=a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
