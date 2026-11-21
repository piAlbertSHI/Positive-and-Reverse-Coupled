"""One continuous 20 s coupled diagnostic, with a lossless cold-prefix witness."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

import Run_HeatDriveECC_SMAResistiveCoupled as cold
from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedC2 import observed_drift
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, checked_slice, compare_packet
from Review_HeatDriveECC_SMARoutedColdProbe import observed
from Review_HeatDriveECC_SMARoutedCycle import check_cycle
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import MODEL, REPO, info, matlab_string, record, same_record, sha256, verify_protected
from Run_HeatDriveECC_MechanicalMatrix import commit, write


SCHEMA = 'ecc_sma_resistive_coupled_cold_C2_registration_v1'
READBACK = 'independent_C2_readback.json'
TERMINAL = 'terminal_state_decision.json'
POINT = 'QUARANTINE_SMA_resistive_C2_operating_point.mat'
TICKS = [0, 20000]
SEAM = 10000
COUNTS = dict(drive=56, workspace=55, sources=52, storage=650, fittings=16)
PREFIX_LAYOUT = 'C1_packet_order_little_endian_time_then_column_major_values'


def registered(reg):
    s = record(reg)
    if (s['schema']!=SCHEMA or s['absolute_ticks']!=TICKS or s['step_s']!=.001
            or not (s['single_native_simulation'] and s['hold_end_state_in_memory'])
            or any(s[k] for k in ('OP_import','production_recovery_allowed','table4_eligible'))):
        raise ValueError('Only a single continuous 0-20 s diagnostic from the original cold targets is registered')
    root=Path(s['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_resistive_coupled_cold_C2_'):
        raise ValueError('Require a fresh owned C2 directory')
    c1=record(s['C1_admission'])
    p1=record(c1['readback'])
    croot,b,c,parent,_,_,_,_,added,protected=cold.registered_inputs(c1['registration'])
    if (not c1['scope_pass'] or not p1['bounded_scope_pass']
            or not p1['capacity_pass'] or not p1['HHEX_diagnostics']['shared_sink_pass']
            or len(p1['preserved_gate_results'])!=17 or not all(p1['preserved_gate_results'].values())
            or len(p1['checks'])!=7 or not all(p1['checks'].values())
            or any(c1[k] for k in ('checkpoint_written','restart_eligible','production_recovery_allowed','table4_eligible'))
            or record(c1['inputs'])!=b):
        raise ValueError('Require the exact C1 admitted by independent readback, not its failed first review')
    e1=cold.placement.sealed_execution(c1,b,croot)
    cold.verify_model(b,e1,croot)
    orig=record(s['common_C2_comparator'])
    olde=record(orig['cycle_matlab']['execution'])
    oldg=record(orig['cycle_readback'])
    oldd=record(orig['cycle_diagnostics'])
    if (not orig['C2_scope_pass'] or orig['periodic_gate_evaluated'] or orig['production_recovery_allowed']
            or orig['cycle_matlab']['process_exit'] or not oldg['C2_scope_pass']
            or not oldg['signed_HHEX_and_shared_sink_pass'] or len(oldg['C2_cycle_checks'])!=15
            or not all(oldg['C2_cycle_checks'].values())
            or olde['model_sha256']!=parent['e']['model_sha256'] or olde['window_s']!=[10,20]
            or olde['C1_execution_sha256']!=parent['C1_execution']['sha256']
            or olde['original_command_hashes']!=e1['commands']
            or not same_record(oldg['source'],orig['cycle_matlab']['execution'])):
        raise ValueError('Common C2 comparator must have the same historical coupled base and original commands')
    reviewer=info(Path(__file__).resolve())
    protected.update({r['path']:r['sha256'] for r in (reg,reviewer,s['C1_admission'],c1['readback'],
                c1['execution'],c1['inputs'],c1['stdout'],e1['model'],e1['boundary'],e1['topology'],
                e1['thermal_topology'],*e1['packets'].values(),e1['fitting_packet'],
                s['common_C2_comparator'],orig['cycle_matlab']['execution'],orig['cycle_readback'],orig['cycle_diagnostics'])})
    verify_protected(protected)
    b.update(C2_registration=reg,admitted_C1_execution=c1['execution'],C2_reviewer=reviewer)
    return root,b,c,parent,e1,croot,added,oldg,oldd,protected


def take(rows, part):
    return {k:dict(r,time_s=r['time_s'][part],values=r['values'][part]) for k,r in rows.items()}


def prefix_digest(rows):
    d=hashlib.sha256()
    for r in rows.values():
        d.update(np.asarray(r['time_s'],dtype='<f8').tobytes())
        d.update(np.asarray(r['values'],dtype='<f8').tobytes(order='F'))
    return d.hexdigest().upper()


def prefix_pair(before, now, receipt, ref, name):
    if before.keys()!=now.keys():
        raise ValueError('Changed trace identities in '+name)
    for k,r in now.items():
        a=before[k]
        checked_slice(a['time_s'],0,SEAM)
        checked_slice(r['time_s'],SEAM if receipt['prefix_compacted'] else 0,TICKS[-1])
        if a['unit']!=r['unit'] or a['values'].shape[1]!=r['values'].shape[1]:
            raise ValueError('Changed trace dimensions or units: '+name)
    if receipt['prefix_compacted']:
        proof=receipt['prefix']
        if (not same_record(proof['reference'],ref) or proof['layout']!=PREFIX_LAYOUT
                or proof['samples_compared']!=SEAM+1 or proof['native_prefix_sha256']!=prefix_digest(before)):
            raise ValueError('Invalid witness for omitting repeated cold observations: '+name)
        seam=compare_packet(before,take(now,slice(1)),SEAM,SEAM)
        exact=seam['bitwise_matching_trace_keys']==len(before)
        return before,now,dict(bitwise_pass=exact,stored_only_second_cycle=True,
            native_prefix_sha256=proof['native_prefix_sha256'],seam=seam,channels=len(before),samples=SEAM+1,
            scalar_values=int(sum(r['values'].size for r in before.values())))
    first=take(now,slice(SEAM+1))
    p=compare_packet(before,first,0,SEAM,event_ticks=(75,1000,5075,6000))
    return first,take(now,slice(SEAM,None)),p|dict(bitwise_pass=p['bitwise_matching_trace_keys']==len(before),
        stored_only_second_cycle=False,channels=len(before),samples=SEAM+1)


def windows(e, root, e1, croot):
    all_new=e['packets']|{'fittings':e['fitting_packet']}
    all_old=e1['packets']|{'fittings':e1['fitting_packet']}
    for rs in (all_new,all_old):
        if {k:v['columns'] for k,v in rs.items()}!=COUNTS:
            raise ValueError('Require the original 813 channels and all 16 fitting fluxes')
    proof={}
    first={}
    second={}
    for name,ref in all_old.items():
        one,two,p=prefix_pair(observed(croot,ref),observed(root,all_new[name]),all_new[name],ref,name)
        if name!='fittings' and (first.keys()&one.keys() or second.keys()&two.keys()):
            raise ValueError('Observation groups overlap')
        proof[name]=p
        if name=='fittings':
            fitting=two
        else:
            first.update(one)
            second.update(two)
    return first,second,fitting,dict(by_group=proof,bitwise_pass=all(p['bitwise_pass'] for p in proof.values()),
        scalar_values=sum(p['scalar_values'] for p in proof.values()),
        compacted_groups=sum(p['stored_only_second_cycle'] for p in proof.values()),
        compared_channels=sum(COUNTS.values()),compared_native_samples=SEAM+1)


def stock_history(d, paths):
    r=[]
    for role, members in paths.items():
        fields={}
        for label,unit,key in (('mass','kg','stored_mass'),('internal_or_declared_expanded_energy','J','stored_energy')):
            z=sum(native_value(d,p,key,unit) for p in members)
            fields[label]=dict(unit=unit,start=float(z[0]),end=float(z[-1]),delta=float(z[-1]-z[0]),
                 swing=float(np.ptp(z)),stage_deltas=np.diff(z[[0,3500,5000,8500,10000]]).tolist())
        r.append(dict(role=role,paths=members,storage=fields))
    return r


def cycle_reviews(e,c,parent,b,t,h,added,first,second,fits,expected_names):
    x=c.x;pl=cold.placement
    _,template,plan,init,original,route,*_=mechanism_context(c.old,x)
    boundary=record(e['boundary'])
    if boundary!=record(parent['e']['boundary']):
        raise ValueError('Original measured heat source/port definitions changed')
    put={(p,k) for p in added for k in pl.STORAGE}
    probes={(MODEL,row['signal']) for row in b['taps']}
    want=parent['data'].keys()|put|probes
    if first.keys()!=want or second.keys()!=want:
        raise ValueError('Original thermal, liquid and command observation identities changed')
    ret=(MODEL,pl.RETURN)
    spec=dict(template,contract=e['control_volumes'],tl=t,thermal=h,boundary=boundary,
              assignment=template['assignment']|{r['path']:template['assignment'][r['parent']] for r in b['chambers']})
    where=dict(x,groups=dict(x['groups'],native=set(x['groups']['native'])|put,
                            workspace=set(x['groups']['workspace'])|probes))
    def at(data,tick):
        raw={k:v for k,v in data.items() if k!=ret}
        return local_cycle(dict(where,full=raw),raw,tick,tick,spec)
    prev,now=at(first,0),at(second,SEAM)
    g,_=check_cycle(e,now,plan,init,original,x['design'],route,cold_start=False,stock_faces=pl.FACES,
                    additional_endpoint_chambers=sorted(added))
    if set(g['checks'])!=set(expected_names) or len(g['checks'])!=15:
        raise ValueError('The original warm-C2 mechanism coverage must be unchanged')
    if set(fits)!={(r['path'],k) for r in b['fittings'] for k in cold.FLUX_FIELDS}:
        raise ValueError('Incomplete absolute fitting flow observations')
    fits={k:dict(r,time_s=now['time']) for k,r in fits.items()}
    hydraulic=cold.focus(now,None,b,x['design'],None,hydraulic_observations=fits,action_tags=e['storage_tags'])
    diag=pl.diagnostics(c,now['time'],now,second[ret]['values'][:,0])
    drift=observed_drift(prev,now,expected_storages=100)
    names={p.rsplit('/',1)[-1]:[r['path'] for r in b['chambers'] if r['parent']==p] for p in pl.FLOW_ORDER}
    names|={r['tag']:[r['block_path']] for r in x['design']['routes']}
    previous,second_stocks=(stock_history(d,names) for d in (prev,now))
    phase=signal(now,'ECC_constitutive21_output')[:,42:84]
    cool_slice=slice(5001,8500)
    excursion=dict(stage3_mean_SMA_martensite_peak=float(phase[cool_slice,:21].mean(1).max()),
                   stage3_tail_mean_SMA_martensite=float(phase[8499,:21].mean()))
    return g,hydraulic,diag,drift,previous,second_stocks,excursion


def audit(inp, execution):
    b=record(inp)
    root,expected,c,parent,e1,croot,added,oldg,oldd,protected=registered(b['C2_registration'])
    if b!=expected or Path(inp['path']).resolve()!=root/'inputs.json' or Path(execution['path']).resolve()!=root/'execution.json':
        raise ValueError('Wrong independent C2 source and registration')
    e=record(execution)
    if (e['schema']!='ecc_sma_resistive_coupled_cold_C2_execution_v1' or e['input_sha256']!=inp['sha256']
            or e['C2_registration_sha256']!=b['C2_registration']['sha256']
            or e['admitted_C1_execution_sha256']!=b['admitted_C1_execution']['sha256']
            or e['C2_reviewer_sha256']!=b['C2_reviewer']['sha256']
            or e['simulation_calls']!=1 or not all(e[k] for k in
                  ('physics_completed','collection_complete','independent_preflight_pass','reused_unintegrated_model'))
            or e['solver_event']!='ReachedStopTime' or e['sim_error'] or e['failure']
            or e['terminal_memory_disposition']!='hold_until_independent_two_cycle_audit'
            or e['model']['sha256']!=e1['model']['sha256']):
        raise ValueError('No sealed continuous C2 integration on the admitted model')
    check_producer(Path(__file__).name,e['execution_commit'],e['C2_reviewer_sha256'])
    t,h=cold.verify_model(b,e,root,window_s=(0,20))
    first,second,fits,prefix=windows(e,root,e1,croot)
    g,hyd,diag,drift,f1,f2,exc=cycle_reviews(e,c,parent,b,t,h,added,first,second,fits,oldg['C2_cycle_checks'])
    mechanism=all(g['checks'].values());capacity=bool(g['original_diagnostic_capacity_conditions_met'])
    signed=bool(diag['shared_sink_pass']); hydraulics=all(hyd['checks'].values())
    passed=bool(prefix['bitwise_pass'] and mechanism and capacity and signed and hydraulics)
    six=drift['legacy_formula_on_observed_beds_and_sink_stocks']
    p=dict(schema='ecc_sma_resistive_coupled_C2_readback_v1',registration=b['C2_registration'],source=execution,
        C1_prefix=prefix,C2_original_mechanism_pass=mechanism,C2_original_capacity_pass=capacity,
        C2_signed_HHEX_and_sink_pass=signed,C2_resistive_checks_pass=hydraulics,
        scope_pass=passed,candidate_may_be_quarantined_for_same_model_handoff_test=passed,
        native_full_cycle_review=g,hydraulic_and_connectors=hyd,HHEX_diagnostics=diag,
        C2_transient=compact_numbers(g),C2_new_cooling_phase=exc,C1_to_C2_drift=drift,
        C1_stocks=f1,C2_stocks=f2,all_six_original_statistics_within_limits=all(r['within_limit'] for r in six.values()),
        common_C2_comparison=dict(individual_stock_return=oldd['C2']['individual_stock_return'],
            transient=oldd['C2_transient'],drift=oldd['C1_to_C2_drift']['legacy_formula_on_observed_beds_and_sink_stocks']),
        no_physical_state_loaded=True,restart_eligible=False,production_recovery_allowed=False,
        periodic_gate_evaluated=False,table4_eligible=False)
    verify_protected(protected)
    path=root/READBACK;write(path,p)
    print('C2_READBACK_JSON='+json.dumps(info(path)|{'scope_pass':passed}),flush=True)
    return 0 if passed else 2


def run(reg, matlab):
    root,b,*other=registered(reg)
    protected=other[-1]
    del other
    check_producer(Path(__file__).name,commit(),b['C2_reviewer']['sha256'])
    root.mkdir(exist_ok=False)
    p=root/'inputs.json';write(p,b);inp=info(p)
    args=','.join(map(matlab_string,(REPO,p,inp['sha256'],sys.executable)))
    body=f"addpath({matlab_string(REPO/'verification')}); {cold.RUNNER}({args});"
    print(f'One foreground native integration, 0-20 s: {root}',flush=True)
    logfile=root/'matlab_stdout.log'
    with logfile.open('xb') as out:
        rc=subprocess.run([str(matlab),'-wait','-batch',body],cwd=root,stdout=out,
                          stderr=subprocess.STDOUT).returncode
    result=dict(schema='ecc_sma_resistive_coupled_C2_result_v1',registration=reg,inputs=inp,stdout=info(logfile),
                matlab_exit=rc,scope_pass=False,candidate_written=False,restart_eligible=False,
                production_recovery_allowed=False,periodic_gate_evaluated=False,table4_eligible=False)
    try:
        execution=info(root/'execution.json');result['execution']=execution
        e=record(execution);result['simulation_calls']=e['simulation_calls']
        logs=logfile.read_text(encoding='utf-8',errors='replace').splitlines()
        terminal,=(json.loads(line.split('=',1)[1]) for line in logs if line.startswith('FINAL_JSON='))
        if not same_record(terminal,execution) or not same_record(info(root/TERMINAL),terminal['terminal']):
            raise ValueError('Terminal provenance changed')
        d=record(terminal['terminal']);result['terminal_decision']=terminal['terminal']
        if d['execution_sha256']!=execution['sha256'] or d['registration_sha256']!=reg['sha256']:
            raise ValueError('Terminal decision is disconnected from the actual native result')
        if 'readback' in d:
            g=record(d['readback']);result['readback']=d['readback']
            if not same_record(g['source'],execution) or not same_record(g['registration'],reg):
                raise ValueError('Independent readback is for a different solved model')
            result['scope_pass']=bool(rc==0 and g['scope_pass'])
        if d['written']:
            op=d['operating_point']
            if (not result['scope_pass'] or not d['scope_pass'] or d['snapshot_s']!=20
                    or not same_record(op,info(root/POINT)) or d['production_recovery_allowed']
                    or {k:v['width'] for k,v in d['named_public_memory'].items()}!=MEMORY_WIDTHS):
                raise ValueError('The ending state was not independently admitted')
            result.update(candidate_written=True,quarantined_operating_point=op)
        elif d['reason']:
            result['terminal_reason']=d['reason']
        if rc:
            result['failure']=e['failure'] or e.get('sim_error','') or 'Nonzero MATLAB exit'
    except Exception as failure:
        result.update(scope_pass=False,candidate_written=False,failure=str(failure))
    verify_protected(protected)
    if not result['scope_pass']:
        write(root/'REJECTED_DO_NOT_RESUME.json',result)
    path=root/'result.json';write(path,result)
    print('FINAL_JSON='+json.dumps(info(path)|{'scope_pass':result['scope_pass'],
          'candidate_written':result['candidate_written'],'matlab_exit':rc}),flush=True)
    return 0 if result['scope_pass'] and result['candidate_written'] else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--registration',nargs=2,metavar=('PATH','SHA256'))
    mode.add_argument('--audit',nargs=4,metavar=('INPUTS','SHA256','EXECUTION','SHA256'))
    parser.add_argument('--matlab',type=Path)
    cli=parser.parse_args()
    if cli.audit:
        a,h,x,y=cli.audit
        raise SystemExit(audit(info(Path(a),h),info(Path(x),y)))
    elif cli.matlab:
        a,h=cli.registration
        raise SystemExit(run(info(Path(a),h),cli.matlab.resolve(strict=True)))
    else:
        parser.error('--matlab is required for a new native solve')
