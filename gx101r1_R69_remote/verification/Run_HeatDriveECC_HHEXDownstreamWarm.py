"""Prove the relocated 10 s entry, then run and independently audit one warm C2."""
import argparse
import json
from pathlib import Path
import sys

from Review_HeatDriveECC_HHEXDownstreamColdC1 import (
    RETURN, cooling_observations, model_checks, prerequisites as cold_prerequisites,
)
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, compare_packet
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    GROUPS, MODEL, REPO, arm_packets, checked_arm_execution, exact, first_sample, info, launch, record,
    same_record, sha256, verify_protected, window_physics,
)


ENTRY, CYCLE = 'D_entry', 'D_C002'
ENTRY_TICKS, CYCLE_TICKS = (10000,10500), (10000,20000)
COLS = 751
FACES = {'shex':'A', 'hhex_sma':'B'}
ENTRY_REVIEW = 'independent_entry_readback.json'
CYCLE_REVIEW = 'independent_C2_readback.json'
EXEC_SCHEMA = 'ecc_sma_hhex_downstream_warm_execution_v1'
ENTRY_SCHEMA = 'ecc_sma_hhex_downstream_C1_entry_readback_v1'
TERMINAL = 'QUARANTINE_HHEX_downstream_C2_operating_point.mat'


def verified_sources(a):
    r=verified(a.registration,a.registration_sha256)
    if (r['schema']!='ecc_sma_hhex_downstream_warm_C2_registration_v1' or tuple(r['absolute_ticks'])!=CYCLE_TICKS
            or r['native_step_s']!=.001 or r['minimum_entry_stage1_peak_abs_flow_kg_s']!=.01
            or not r['terminal_state_held_in_memory_until_review']
            or r['production_recovery_allowed'] or r['table4_eligible']):
        raise ValueError('Require the one registered relocated warm C2')
    a1=r['entry_registration']
    entry_path=REPO/a1['repo_path']
    s=verified(entry_path,a1['sha256'])
    if (s['schema']!='ecc_sma_hhex_downstream_C1_entry_registration_v1' or tuple(s['absolute_ticks'])!=ENTRY_TICKS
            or s['native_step_s']!=.001 or s['required_trace_identities']!=COLS or s['unchanged_command_count']!=28
            or s['clock_reference_s']!=0 or s['checked_stocks_shared_faces']!=FACES
            or s['periodic_gate_eligible'] or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Wrong bounded phase-1 entry registration')
    sr=s['source_registration']
    c1req=argparse.Namespace(registration=REPO/sr['repo_path'],registration_sha256=sr['sha256'])
    c,screen,old,x,_,parent,_=cold_prerequisites(c1req)
    z=record(s['source_result'])
    e,proof,q=(record(z[k]) for k in ('execution','readback','terminal_decision'))
    if (not z['C1_scope_pass'] or not z['candidate_written'] or z['matlab_exit']!=0
            or not same_record(z['registration'],info(c1req.registration,sr['sha256']))
            or z['native_periodic_steady_state_qualified'] or z['production_recovery_allowed']
            or not e['collection_complete'] or not e['physics_completed'] or e['complete_state_imported']
            or e['simulation_calls']!=1 or not e['independent_entry_preflight_pass']
            or not proof['C1_scope_pass'] or not proof['C1_original_and_routed_mechanism_pass']
            or not proof['C1_capacity_pass'] or proof['restart_eligible'] or proof['named_channels']!=COLS
            or not same_record(proof['source'],z['execution']) or not q['written'] or q['snapshot_s']!=10
            or q['restart_eligible'] or q['production_recovery_allowed'] or not same_record(q,s['source_operating_point'])
            or q['public_state_group_count']!=73 or {k:v['width'] for k,v in q['named_public_memory'].items()}!=MEMORY_WIDTHS
            or q['execution_sha256']!=z['execution']['sha256'] or q['readback_sha256']!=z['readback']['sha256']):
        raise ValueError('The complete 10 s origin did not qualify its isolated handoff')
    tl,thermal,faces,_=model_checks(c1req,c,screen,x,parent,e)
    if faces!=FACES:
        raise ValueError('Relocated stock faces changed')
    rr=r['source_receipt']
    receipt=verified(REPO/rr['repo_path'],rr['sha256'])
    keep={str(Path(run['root'])/k):v for run in receipt['runs'] for k,v in run['key_sha256'].items()}
    for h in (s['source_result'],s['source_operating_point'],z['readback'],z['terminal_decision'],e['boundary']):
        keep[h['path']]=h['sha256']
    keep.update({run['stdout']['path']:run['stdout']['sha256'] for run in receipt['runs']})
    verify_protected(keep)
    x['protected'].update(keep)
    root=Path(z['execution']['path']).parent
    t,first,_=arm_packets(e,root,0,10000,groups=GROUPS|{'workspace':37})
    common_rows(x,first)
    return r,s,entry_path,x,old,dict(e=e,q=q,t=t,data=first,tl=tl,thermal=thermal,
                                   C1_execution=z['execution'],review=proof)


def common_rows(x,full):
    k=(MODEL,RETURN)
    if full.keys()!=x['full'].keys()|{k} or full[k]['values'].shape[1]!=1 or full[k]['unit']!='model-signal':
        raise ValueError('Require all original names and the actual V6 return temperature')
    return {n:v for n,v in full.items() if n!=k}


def exact_entry(first, samples, bounded):
    return bool(exact(first,COLS) and first['window_samples']==1 and samples==501
                and len(bounded)==6 and all(bounded.values()))


def arm_output(path, arm, interval, reg, src, c1):
    e,digest=checked_arm_execution(path,arm,interval,c1,reg,c1,src,c1['q']['named_public_memory'],
                                   origin=1,schema=EXEC_SCHEMA,extended=False)
    if e['return_observation']!=RETURN or 'candidate' in e:
        raise ValueError('Unregistered return-probe change or early operating-point serialization')
    return e,digest


def review_entry(r,s,entry_reg,x,c1,receipt):
    path=Path(receipt['execution']['path'])
    source=s['source_operating_point']
    e,digest=arm_output(path,ENTRY,ENTRY_TICKS,r['entry_registration']['sha256'],source,c1)
    if digest!=receipt['execution']['sha256'] or any(path.parent.glob('QUARANTINE_*.mat')):
        raise ValueError('Wrong immutable entry execution')
    t,full,roundoff=arm_packets(e,path.parent,*ENTRY_TICKS,groups=GROUPS|{'workspace':37})
    common_rows(x,full)
    proof=compare_packet(c1['data'],first_sample(full),ENTRY_TICKS[0],ENTRY_TICKS[0])
    physics=window_physics(x,full,t,r['minimum_entry_stage1_peak_abs_flow_kg_s'],stock_faces=FACES)
    passed=exact_entry(proof,len(t),physics['checks'])
    f=path.with_name(ENTRY_REVIEW)
    verify_protected(x['protected'])
    write(f,dict(schema=ENTRY_SCHEMA,registration=info(entry_reg,r['entry_registration']['sha256']),
        execution=info(path,digest),source_C1_operating_point_sha256=source['sha256'],
        source_C1_execution=c1['C1_execution'],first_frame=proof,physical_window=physics,
        absolute_ticks=list(ENTRY_TICKS),samples=len(t),process_pid=e['process_pid'],
        max_native_clock_roundoff_from_storage_s=roundoff,sim_wall_s=e['sim_wall_s'],
        vendor_wall_s=e['vendor_wall_s'],scope_pass=passed,entry_saved_operating_point=False,
        production_recovery_allowed=False,Table4_eligible=False))
    return f,passed


def reference_entry(r,s,entry_reg,x,c1,ref):
    q=record(ref)
    expected=Path(s['fresh_output_root'])/ENTRY/ENTRY_REVIEW
    if (Path(ref['path']).resolve()!=expected.resolve() or q['schema']!=ENTRY_SCHEMA or not q['scope_pass']
            or not same_record(q['registration'],info(entry_reg,r['entry_registration']['sha256']))
            or q['source_C1_operating_point_sha256']!=s['source_operating_point']['sha256']
            or not same_record(q['source_C1_execution'],c1['C1_execution']) or q['production_recovery_allowed']
            or q['entry_saved_operating_point'] or not exact_entry(q['first_frame'],q['samples'],q['physical_window']['checks'])):
        raise ValueError('The separate warm entry did not qualify')
    p=Path(q['execution']['path'])
    if p.resolve()!=expected.with_name('execution.json').resolve():
        raise ValueError('The warm evidence is not from the declared short entry')
    e,digest=arm_output(p,ENTRY,ENTRY_TICKS,r['entry_registration']['sha256'],s['source_operating_point'],c1)
    if digest!=q['execution']['sha256'] or e['process_pid']!=q['process_pid']:
        raise ValueError('Changed warm witness')
    _,full,_=arm_packets(e,p.parent,*ENTRY_TICKS,groups=GROUPS|{'workspace':37})
    return e,full


def reacquisition_reference(r,s,c1,x):
    spec=r['terminal_reacquisition']
    origin=spec['original_registration']
    original_info=info(REPO/origin['repo_path'],origin['sha256'])
    original=record(original_info)
    descriptive={'fresh_output_root','scope','storage','terminal_reacquisition'}
    if ({k:v for k,v in r.items() if k not in descriptive}!={k:v for k,v in original.items() if k not in descriptive}
            or 'terminal_reacquisition' in original or Path(r['fresh_output_root']).resolve() in {
                Path(original['fresh_output_root']).resolve(),Path(s['fresh_output_root']).resolve()}):
        raise ValueError('The reacquisition changed the registered model, time or entry contract')
    post=record(spec['post_exit_result'])
    prior=record(post['original_run_result']);proof=record(post['cycle_readback']);decision=record(post['terminal_decision'])
    ex=prior['cycle_matlab']['execution'];path=Path(ex['path'])
    if (post['schema']!='ecc_sma_hhex_warm_C2_post_exit_result_v1' or not post['C2_scope_pass']
            or post['new_simulation_calls']!=0 or post['candidate_written'] or post['restart_eligible']
            or post['production_recovery_allowed'] or post['Table4_eligible']
            or not same_record(prior['registration'],original_info) or not prior['entry_pass'] or prior['candidate_written']
            or not same_record(prior['terminal_decision'],post['terminal_decision']) or prior['cycle_matlab']['completed']
            or prior['cycle_matlab']['process_exit']!=1 or decision['written'] or decision['readback_exit']!=1
            or not decision['readback_message'].strip().endswith("KeyError: 'cycle_review'")
            or decision['execution_sha256']!=ex['sha256'] or not same_record(proof['source'],ex)
            or path.resolve()!=(Path(original['fresh_output_root'])/CYCLE/'execution.json').resolve()
            or any(path.parent.glob('QUARANTINE_*.mat'))
            or proof['schema']!='ecc_sma_hhex_downstream_warm_C2_readback_v1'
            or not same_record(proof['registration'],original_info) or not proof['post_exit_evidence_only']
            or not proof['C2_scope_pass'] or not proof['C2_original_and_routed_mechanism_pass'] or not proof['C2_capacity_pass']
            or proof['candidate_may_be_quarantined_for_separate_next_seam_audit'] or proof['restart_eligible']
            or proof['sample_count']!=CYCLE_TICKS[1]-CYCLE_TICKS[0]+1 or proof['named_channels']!=COLS):
        raise ValueError('Require the sealed completed C2 that lost only the terminal export')
    check_producer(Path(__file__).name,post['readback_commit'],post['readback_source_sha256'])
    e,digest=arm_output(path,CYCLE,CYCLE_TICKS,origin['sha256'],s['source_operating_point'],c1)
    if ex['sha256']!=digest or not same_record(e['entry_readback'],prior['entry_readback']):
        raise ValueError('Original C2 execution or short witness changed')
    files=(original_info,spec['post_exit_result'],post['original_run_result'],post['terminal_decision'],post['cycle_readback'],
           proof['cycle_review'],ex,prior['entry_readback'],prior['cycle_matlab']['logfile'],*e['packets'].values())
    x['protected'].update({f['path']:f['sha256'] for f in files})
    return ex,e,prior['entry_readback'],proof['cycle_review']


def entire_replay_is_exact(parity):
    return bool(exact(parity,COLS) and parity['window_samples']==CYCLE_TICKS[1]-CYCLE_TICKS[0]+1)


def cycle_view(x,c1,template,e,path):
    t,full,clock=arm_packets(e,path.parent,*CYCLE_TICKS,groups=GROUPS|{'workspace':37})
    shifted=dict(template,tl=c1['tl'],thermal=c1['thermal'],boundary=record(c1['e']['boundary']))
    now=local_cycle(x,common_rows(x,full),10000,10000,shifted)
    return t,full,clock,shifted,now


def audit(a,r,s,entry_reg,x,old,c1,source,output,*,prior_cycle=None):
    path=Path(r['fresh_output_root'])/CYCLE/'execution.json'
    if Path(source['path']).resolve()!=path.resolve():
        raise ValueError('Wrong immutable warm C2 execution')
    e=record(source)
    post_exit=prior_cycle is not None
    reacquisition='terminal_reacquisition' in r
    if reacquisition and post_exit:
        raise ValueError('The reacquisition requires live terminal admission')
    result=dict(schema='ecc_sma_hhex_downstream_warm_C2_readback_v1',source=source,
                registration=info(a.registration,a.registration_sha256),C2_scope_pass=False,
                C2_original_and_routed_mechanism_pass=False,C2_capacity_pass=False,full_cycle_mechanism_evaluated=False,
                candidate_may_be_quarantined_for_separate_next_seam_audit=False,restart_eligible=False,
                native_periodic_steady_state_qualified=False,independent_steady_window_verified=False,
                post_exit_evidence_only=post_exit,production_recovery_allowed=False,Table4_eligible=False)
    if e['collection_complete']:
        e,digest=arm_output(path,CYCLE,CYCLE_TICKS,a.registration_sha256,s['source_operating_point'],c1)
        if (digest!=source['sha256'] or not e['terminal_state_held_in_memory_until_review'] or
                (not post_exit and sha256(Path(__file__))!=e['independent_readback_source_sha256'])):
            raise ValueError('Changed warm-cycle observer or memory policy')
        check_producer(Path(__file__).name,e['execution_commit'],e['independent_readback_source_sha256'])
        h,witness=reference_entry(r,s,entry_reg,x,c1,e['entry_readback'])
        if h['process_pid']==e['process_pid']:
            raise ValueError('Warm C2 did not use a fresh process')
        _,template,plan,init,design,expected,prior,_=mechanism_context(old,x)
        t,full,clock,_,now=cycle_view(x,c1,template,e,path)
        newhead={k:dict(row,time_s=row['time_s'][:501],values=row['values'][:501]) for k,row in full.items()}
        prefix=compare_packet(witness,newhead,*ENTRY_TICKS,reference_origin=10000)
        first=compare_packet(c1['data'],first_sample(full),10000,10000)
        g,_=check_cycle(c1['e'],now,plan,init,design,x['design'],expected,cold_start=False,stock_faces=FACES)
        if len(g['checks'])!=15 or set(g['checks'])!=set(prior['checks']):
            raise ValueError('A registered original warm mechanism gate changed')
        m=bool(all(g['checks'].values()))
        cap=bool(g['original_diagnostic_capacity_conditions_met'])
        passed=bool(exact(prefix,COLS) and prefix['window_samples']==501 and exact(first,COLS) and m and cap)
        cycle=path.with_name('cycle_02_physics_review.json')
        g['absolute_window_s']=[10,20]
        if reacquisition:
            origin,old_run,old_entry,ledger=reacquisition_reference(r,s,c1,x)
            if old_run['process_pid']==e['process_pid'] or not same_record(e['entry_readback'],old_entry):
                raise ValueError('Reacquisition changed the independent witness or reused a process')
            if not same_record(e['reference_C2_execution'],origin):
                raise ValueError('The worker did not bind the original C2 before integration')
            _,original,_=arm_packets(old_run,Path(origin['path']).parent,*CYCLE_TICKS,groups=GROUPS|{'workspace':37})
            parity=compare_packet(original,full,*CYCLE_TICKS,reference_origin=CYCLE_TICKS[0])
            same_ledger=record(ledger)==g
            passed=passed and entire_replay_is_exact(parity) and same_ledger
            result.update(reference_C2_execution=origin,reference_C2_physics_ledger=ledger,
                          exact_reference_C2_trajectory=parity,reference_C2_physics_ledger_equal=same_ledger)
        if post_exit:
            if Path(prior_cycle['path']).resolve()!=cycle.resolve() or record(prior_cycle)!=g:
                raise ValueError('Post-exit readback differs from the original physical ledger')
        else:
            write(cycle,g)
        result.update(C2_scope_pass=passed,C2_original_and_routed_mechanism_pass=m,C2_capacity_pass=cap,
            candidate_may_be_quarantined_for_separate_next_seam_audit=passed and not post_exit,rejected_diagnostic=not passed,
            full_cycle_mechanism_evaluated=True,C2_cycle_checks=g['checks'],C2_failed_cycle_checks=g['failed_mechanism_checks'],
            exact_C1_terminal_entry=first,exact_warm_prefix=prefix,cycle_review=info(cycle),
            max_native_clock_roundoff_from_storage_s=clock,sample_count=len(t),named_channels=len(full),
            sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'])
    else:
        result.update(rejected_diagnostic=True,failure=e['failure'],simulation_calls=e['simulation_calls'],
                      physics_completed=e['physics_completed'],stop_event=e.get('solver_event'),
                      sim_error=e.get('sim_error'),capture_issues=e.get('capture_issues'))
    verify_protected(x['protected'])
    result['protected_inputs_unchanged']=True
    write(output,result)
    return result


def write_diagnostics(output,proof,x,old,c1):
    source=proof['source']
    e=record(source)
    former,template,_,_,_,_,prior,_=mechanism_context(old,x)
    t,full,_,shifted,now=cycle_view(x,c1,template,e,Path(source['path']))
    before=local_cycle(x,common_rows(x,c1['data']),0,0,shifted)
    route=next(z for z in x['design']['routes'] if z['tag']=='hhex_sma')
    old_return=read_trace(former['workspace'],MODEL,'cv_hhex_sma_b_T_K','model-signal',former['time'])[:,0]
    comp=dict(upstream_C2=cooling_observations(former,former['time'],route,old_return,False),
              downstream_C1=cooling_observations(before,c1['t'],route,c1['data'][MODEL,RETURN]['values'][:,0],True),
              downstream_C2=cooling_observations(now,t,route,full[MODEL,RETURN]['values'][:,0],True))
    write(output,dict(schema='ecc_sma_hhex_downstream_warm_C2_diagnostics_v1',source=source,
        cycle_review=proof['cycle_review'],downstream_C1_to_C2_drift=routed_drift(before,now,x['design']),
        C2_cooling_comparisons=comp,C1_transient=c1['review']['downstream_transient'],
        upstream_C2_transient=compact_numbers(prior),C2_transient=compact_numbers(record(proof['cycle_review'])),
        periodic_gate_evaluated=False,production_recovery_allowed=False,Table4_eligible=False))


def attach_diagnostics(result,root,proof,x,old,c1):
    if not proof['full_cycle_mechanism_evaluated']:
        return
    path=root/'C2_diagnostics.json'
    try:
        write_diagnostics(path,proof,x,old,c1)
        result['cycle_diagnostics']=info(path)
    except Exception as error:
        result['cycle_diagnostics_error']=f'{type(error).__name__}: {error}'


def schedule(a,r,s,entry_reg,x,old,c1):
    entry_root=Path(s['fresh_output_root'])
    cycle_root=Path(r['fresh_output_root'])
    if cycle_root.exists():
        raise FileExistsError('Require a fresh cycle root; do not rerun a completed stage')
    result=dict(schema='ecc_sma_hhex_downstream_warm_C2_result_v1',registration=info(a.registration,a.registration_sha256),
        entry_pass=False,C2_scope_pass=False,candidate_written=False,periodic_gate_evaluated=False,
        production_recovery_allowed=False,Table4_eligible=False)
    if 'terminal_reacquisition' in r:
        origin,_,b,_=reacquisition_reference(r,s,c1,x)
        reference_entry(r,s,entry_reg,x,c1,b)
        verify_protected(x['protected'])
        result.update(entry_pass=True,entry_readback=b,reference_C2_execution=origin,reused_existing_entry=True)
    else:
        if entry_root.exists():
            raise FileExistsError('Require a fresh entry root; use a sealed reacquisition for an existing witness')
        entry_root.mkdir()
        receipt=launch(a.matlab,entry_root,ENTRY,(REPO,entry_reg,r['entry_registration']['sha256'],entry_root,ENTRY,'',''))
        result['entry_matlab']=receipt
        if receipt['completed']:
            try:
                f,passed=review_entry(r,s,entry_reg,x,c1,receipt)
                result['entry_readback']=info(f)
                result['entry_pass']=passed
            except Exception as error:
                result['entry_readback_error']=f'{type(error).__name__}: {error}'
    if result['entry_pass']:
        cycle_root.mkdir()
        b=result['entry_readback']
        execution=launch(a.matlab,cycle_root,CYCLE,(REPO,a.registration,a.registration_sha256,cycle_root,CYCLE,
                                                  b['path'],b['sha256'],sys.executable))
        result['cycle_matlab']=execution
        scope=cycle_root/CYCLE
        read,decision=scope/CYCLE_REVIEW,scope/'terminal_state_decision.json'
        if read.is_file():
            result['cycle_readback']=info(read)
            proof=record(result['cycle_readback'])
            result['C2_scope_pass']=proof['C2_scope_pass']
        if decision.is_file():
            result['terminal_decision']=info(decision)
            q=record(result['terminal_decision'])
            if q['written']:
                result['candidate_written']=bool(execution['completed'] and result['C2_scope_pass']
                    and execution['terminal']['terminal_written']
                    and q['execution_sha256']==execution['execution']['sha256']
                    and execution['terminal']['terminal_decision_sha256']==result['terminal_decision']['sha256']
                    and same_record(result['cycle_readback'],{'path':q['readback_path'],'sha256':q['readback_sha256']})
                    and q['snapshot_s']==20 and Path(q['path']).resolve()==(scope/TERMINAL).resolve()
                    and sha256(Path(q['path']))==q['sha256'] and not q['restart_eligible'] and not q['production_recovery_allowed'])
        if read.is_file():
            attach_diagnostics(result,scope,proof,x,old,c1)
    verify_protected(x['protected'])
    out=(cycle_root if cycle_root.exists() else entry_root)/'warm_C2_result.json'
    write(out,result)
    print('FINAL_JSON='+json.dumps(info(out)|{k:result[k] for k in ('entry_pass','C2_scope_pass','candidate_written')}))
    return 0 if result['candidate_written'] else 2


def recover(a,r,s,entry_reg,x,old,c1):
    h=verified(a.recover_post_exit,a.recovery_sha256)
    producer,readback_source=commit(),sha256(Path(__file__))
    check_producer(Path(__file__).name,producer,readback_source)
    run_root=Path(r['fresh_output_root'])
    scope=run_root/CYCLE
    lineage,terminal=h['original_run_result'],h['terminal_decision']
    run,decision=record(lineage),record(terminal)
    source=run['cycle_matlab']['execution']
    if (h['schema']!='ecc_sma_hhex_warm_C2_post_exit_recovery_v1' or h['launch_allowed']
            or not same_record(run['registration'],info(a.registration,a.registration_sha256))
            or not run['entry_pass'] or run['C2_scope_pass'] or run['candidate_written']
            or run['cycle_matlab']['process_exit']!=1 or run['cycle_matlab']['completed']
            or Path(lineage['path']).resolve()!=(run_root/'warm_C2_result.json').resolve()
            or not same_record(terminal,run['terminal_decision'])
            or Path(terminal['path']).resolve()!=(scope/'terminal_state_decision.json').resolve()
            or decision['written'] or decision['restart_eligible'] or decision['scope_pass']
            or decision['execution_sha256']!=source['sha256'] or decision['readback_exit']!=1
            or not decision['readback_message'].strip().endswith("KeyError: 'cycle_review'")
            or (scope/CYCLE_REVIEW).exists() or any(scope.glob('QUARANTINE_*.mat'))):
        raise ValueError('Not the completed warm C2 with a report error and no exported state')
    original=record(source)
    if (not original['collection_complete'] or not original['physics_completed']
            or not same_record(original['entry_readback'],run['entry_readback'])):
        raise ValueError('Recovery cannot qualify an incomplete physical integration')
    keep={k['path']:k['sha256'] for k in (lineage,terminal,h['prior_cycle_review'],run['cycle_matlab']['logfile'])}
    verify_protected(keep)
    x['protected'].update(keep)
    root=Path(h['fresh_output_root'])
    root.mkdir()
    output=root/CYCLE_REVIEW
    proof=audit(a,r,s,entry_reg,x,old,c1,source,output,prior_cycle=h['prior_cycle_review'])
    manifest=dict(schema='ecc_sma_hhex_warm_C2_post_exit_result_v1', C2_scope_pass=proof['C2_scope_pass'],
        original_run_result=lineage,terminal_decision=terminal,recovery_registration=info(a.recover_post_exit,a.recovery_sha256),
        readback_commit=producer,readback_source_sha256=readback_source,
        cycle_readback=info(output),new_simulation_calls=0,candidate_written=False,
        restart_eligible=False,periodic_gate_evaluated=False,production_recovery_allowed=False,Table4_eligible=False)
    attach_diagnostics(manifest,root,proof,x,old,c1)
    verify_protected(x['protected'])
    out=root/'post_exit_result.json'
    write(out,manifest)
    print('FINAL_JSON='+json.dumps(info(out)|{k:manifest[k] for k in ('C2_scope_pass','new_simulation_calls','candidate_written')}))
    return 0 if proof['C2_scope_pass'] else 2


def main(a):
    r,s,entry_reg,x,old,c1=verified_sources(a)
    if a.execution:
        output=a.execution.with_name(CYCLE_REVIEW)
        proof=audit(a,r,s,entry_reg,x,old,c1,info(a.execution,a.execution_sha256),output)
        print('C2_READBACK_JSON='+json.dumps(info(output)|{'C2_scope_pass':proof['C2_scope_pass']}))
        return 0 if proof['C2_scope_pass'] else 2
    if a.recover_post_exit:
        return recover(a,r,s,entry_reg,x,old,c1)
    if a.preflight:
        if 'terminal_reacquisition' in r:
            src,prior_execution,b,_=reacquisition_reference(r,s,c1,x)
            _,entry=reference_entry(r,s,entry_reg,x,c1,b)
            _,full,_=arm_packets(prior_execution,Path(src['path']).parent,*CYCLE_TICKS,groups=GROUPS|{'workspace':37})
            if not entire_replay_is_exact(compare_packet(full,full,*CYCLE_TICKS,reference_origin=CYCLE_TICKS[0])):
                raise ValueError('The sealed reference cannot support an exact replay check')
            verify_protected(x['protected'])
            print(f'PREVIOUS_ENTRY_AND_FULL_C2_AVAILABLE: {len(entry)} and {len(full)} trace identities; no entry rerun.')
        print(f'PREFLIGHT_DOWNSTREAM_C2_VERIFIED: {len(c1["data"])} C1 traces, one complete 10 s point, immutable model and commands.')
        return 0
    return schedule(a,r,s,entry_reg,x,old,c1)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--execution',type=Path)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--preflight',action='store_true')
    mode.add_argument('--recover-post-exit',type=Path)
    cli.add_argument('--execution-sha256')
    cli.add_argument('--recovery-sha256')
    a=cli.parse_args()
    if bool(a.execution)!=bool(a.execution_sha256):
        cli.error('An independent readback needs the exact execution digest')
    if bool(a.recover_post_exit)!=bool(a.recovery_sha256):
        cli.error('Post-exit recovery needs the exact recovery registration digest')
    a.registration=a.registration.resolve(strict=True)
    raise SystemExit(main(a))
