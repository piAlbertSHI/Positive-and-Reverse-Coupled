"""One cold HHEX relocation experiment, with a typed net audit before integration."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np

from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, incomplete_evidence
from Run_HeatDriveECC_HHEXOrderFixture import checked_inputs
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    GROUPS, MODEL, REPO, arm_packets, info, matlab_string, record, same_record, sha256, verify_protected,
)


RUNNER = 'Run_HeatDriveECC_SMARoutedColdProbe'
READBACK = 'independent_downstream_C1_readback.json'
EXECUTION = 'HHEX_downstream_C1_execution.json'
CANDIDATE = 'QUARANTINE_HHEX_downstream_C1_operating_point.mat'
REGISTRATION = 'ecc_sma_hhex_downstream_cold_C1_registration_v1'
RUN_SCHEMA = 'ecc_sma_hhex_downstream_cold_C1_execution_v1'
RETURN = 'probe_sma_stage3_v6_hhex_side_T_K'


def prerequisites(a):
    r=verified(a.registration,a.registration_sha256)
    if (r['schema']!=REGISTRATION or r['window_s']!=[0,10] or r['native_step_s']!=.001
            or not r['terminal_state_held_in_memory_until_audit'] or not r['cold_coordinates_unchanged']
            or r['production_recovery_allowed'] or r['table4_eligible'] or r['return_observation']!=RETURN):
        raise ValueError('Require the registered isolated cold downstream intervention')
    c=r['coupled_screen_inputs']
    si=verified(REPO/c['repo_path'],c['sha256'])
    s=si['V6_registration']
    q=argparse.Namespace(registration=REPO/s['repo_path'],registration_sha256=s['sha256'])
    _,old,x,*_=checked_inputs(q)
    screen=record(r['coupled_screen'])
    f=record(si['V6_readback'])
    if (screen['schema']!='ecc_sma_hhex_order_coupled_screen_v1' or screen['inputs']['sha256']!=c['sha256']
            or not same_record(screen['accepted_V6_fixed_boundary_fixture'],si['V6_readback'])
            or not f['matched_fixture_physics_pass'] or not f['comparison']['Downstream']['positive_late_outlet_and_tail_gain_both_steps']
            or screen['full_coupled_simulation_called'] or screen['failure_endpoint_tolerance_changed']
            or screen['from_history_state_imported'] or screen['production_recovery_allowed']):
        raise ValueError('Require the measured bounded fixture and unchanged pressure screen')
    p=r['parent_C1_registration']
    parent_plan=verified(REPO/p['repo_path'],p['sha256'])
    e=record(r['parent_C1_execution']);g=record(r['parent_C1_readback'])
    linked=record(r['fixture_receipt'] | {'path':REPO/r['fixture_receipt']['repo_path']})
    keep={str(Path(root['path'])/name):digest for root in linked['runs'] for name,digest in root['key_sha256'].items()}
    if 'reuse_staged_model' in r:
        z=r['reuse_staged_model'];reg=z['previous_registration']
        previous=verified(REPO/reg['repo_path'],reg['sha256'])
        unrun=record(z['previous_execution']);outcome=record(z['previous_result'])
        fixed={k:v for k,v in r.items() if k not in ('reuse_staged_model','fresh_output_root')}
        if (fixed!={k:v for k,v in previous.items() if k!='fresh_output_root'}
                or unrun['cycle_registration_sha256']!=reg['sha256'] or unrun['simulation_calls']!=0
                or unrun['collection_complete'] or unrun['physics_completed']
                or outcome['matlab_exit']!=1 or outcome['candidate_written'] or outcome['C1_scope_pass']
                or not same_record(outcome['execution'],z['previous_execution'])
                or not same_record(z['model'],{'path':unrun['model_path'],'sha256':unrun['model_sha256']})
                or Path(z['model']['path']).resolve().parent!=Path(previous['fresh_output_root']).resolve()
                or Path(r['fresh_output_root']).resolve()==Path(previous['fresh_output_root']).resolve()):
            raise ValueError('The reused file is not the exact original unintegrated model')
        for item in (z['model'],z['previous_execution'],z['previous_result'],outcome['logfile'],
                     unrun['topology'],unrun['thermal_topology']):
            keep[item['path']]=item['sha256']
    for item in (r['coupled_screen'],si['V6_readback'],r['parent_C1_execution'],r['parent_C1_readback'],*e['packets'].values()):
        keep[item['path']]=item['sha256']
    verify_protected(keep);x['protected'].update(keep)
    cmp=record(old['C2_readback'])
    if (not e['collection_complete'] or not e['physics_completed'] or e['full_state_imported_or_saved']
            or e['window_s']!=[0,10] or e['model_sha256']!=parent_plan['model']['sha256']
            or e['model_sha256']!=x['e']['model_sha256'] or not same_record(parent_plan['design'],old['design'])
            or e['commands']!=x['e']['commands'] or e['control_volumes']!=x['e']['control_volumes']
            or not g['C1_scope_pass'] or not g['original_diagnostic_capacity_conditions_met']
            or not same_record(g['source'],r['parent_C1_execution']) or not g['prefix_reproducibility']['bitwise_entire_prefix']
            or len(g['checks'])!=17 or not all(g['checks'].values())
            or not cmp['exact_C1_prefix']['bitwise_entire_prefix']):
        raise ValueError('Wrong accepted original cold model and cycle')
    check_producer(RUNNER+'.m',e['execution_commit'],e['producer_sha256'])
    return r,screen,old,x,parent_plan,e,g


def net_set(t, kind):
    return set(map(frozenset,wire_nets(t,**(LIQUID_WIRE if kind=='liquid' else {}))))


def expected_liquid_nets(original, edit):
    """Apply a registered root rewire and keep every attached descendant on its root."""
    root=lambda n:{k for k in n if k.split(':',1)[0].count('/')==1}
    old=[frozenset(keys) for keys in edit['previous_root_nets']]
    new=[set(keys) for keys in edit['target_root_nets']]
    union=set.union(*new)
    if (len(old)!=3 or len(new)!=3 or set.union(*map(set,old))!=union
            or sum(map(len,new))!=len(union) or min(map(len,new))<2):
        raise ValueError('Three-port-net relocation has an unexpected terminal set')
    untouched=original.copy()
    for group in old:
        hit,=(net for net in untouched if root(net)==group)
        untouched.remove(hit)
        interior=hit-group
        if interior:
            anchors=[n for n in group if n.endswith((':Conn3',':Conn4'))]
            if len(anchors)!=1:
                raise ValueError('A changed net has unknown hierarchical attachments')
            target,=(n for n in new if anchors[0] in n)
            target.update(interior)
    return untouched|set(map(frozenset,new))


def protected_xml(path):
    """Compare scientific XML, not regenerated save metadata or named property order."""
    root_name='simulink/systems/system_root.xml'
    with ZipFile(path) as z:
        names=[n for n in z.namelist() if (n.startswith('simulink/systems/') and n.endswith(('.xml','.rels')))
               or n=='simulink/blockdiagram.xml' or (n.startswith('simulink/configSet') and n.endswith('.xml'))]
        if root_name not in names or 'simulink/configSet0.xml' not in names:
            raise ValueError('Missing compiled systems or active configuration XML')
        result={}
        for name in names:
            r=ET.fromstring(z.read(name))
            if name==root_name:
                for child in list(r):
                    if ((child.tag=='Line' and child.get('LineType')=='Connection') or
                        (child.tag=='P' and child.get('Name') in ('Location','ZoomFactor'))):
                        r.remove(child)
                for line in r.findall('Line'):
                    for parent in line.iter():
                        for q in list(parent):
                            if q.tag=='P' and q.get('Name') in ('ZOrder','Points'):
                                parent.remove(q)
            elif name=='simulink/blockdiagram.xml':
                for owner in r.iter('UserParameters'):
                    checksum=owner.find("P[@Name='PhysicalModelingChecksum']")
                    if checksum is not None and re.fullmatch(r'[0-9]+',checksum.text or ''):
                        checksum.text='REGENERATED_CONNECTION_CHECKSUM'
                for owner in r.iter('ConfigManagerSettings'):
                    revision=owner.find("P[@Name='ModelVersionFormat']")
                    if revision is not None and re.fullmatch(r'%<AutoIncrement:[0-9]+\.[0-9]+>',revision.text or ''):
                        revision.text='%<AutoIncrement:SAVE_REVISION>'
            elif name=='simulink/configSet0.xml':
                for obj in r.iter('Object'):
                    if obj.get('ClassName')=='simmechanics.DiagnosticsConfigSet':
                        slots=[j for j,k in enumerate(obj) if k.tag=='P' and k.get('Name','').startswith('SimMechanics')]
                        fields=sorted((obj[j] for j in slots),key=lambda k:k.get('Name'))
                        if len({k.get('Name') for k in fields})!=len(fields):
                            raise ValueError('Duplicate named diagnostic property')
                        for j,k in zip(slots,fields):
                            obj[j]=k
            text=ET.canonicalize(ET.tostring(r,encoding='unicode'),strip_text=True)
            result[name]=hashlib.sha256(text.encode()).hexdigest()
    return result


def model_checks(a,r,screen,x,parent,e):
    output=Path(r['fresh_output_root']).resolve()
    model=Path(e['model_path']).resolve()
    proto=Path(parent['model_path']).resolve()
    reuse=r.get('reuse_staged_model')
    model_admitted=(same_record(reuse['model'],{'path':e['model_path'],'sha256':e['model_sha256']})
                    if reuse else model==output/proto.name)
    if (e['schema']!=RUN_SCHEMA or e['cycle_registration_sha256']!=a.registration_sha256
            or e['window_s']!=r['window_s'] or e['registration_sha256']!=parent['registration_sha256']
            or e['upstream_C1_execution_sha256']!=r['parent_C1_execution']['sha256']
            or e['upstream_C1_readback_sha256']!=r['parent_C1_readback']['sha256']
            or e['relocation_screen_sha256']!=r['coupled_screen']['sha256'] or e['complete_state_imported']
            or not e['terminal_state_held_in_memory_until_audit'] or e['same_sealed_cold_model_without_rebuild']
            or not e['root_liquid_nets_match_registered_intervention'] or e['restart_eligible'] or e['Table4_eligible']
            or e['material_law_changed'] or e['control_program_changed'] or not same_record(e['source_model'],info(proto,parent['model_sha256']))
            or e['commands']!=parent['commands'] or e['numerics']['after']!=parent['numerics']['after']
            or e['pump_power_spec']!=parent['pump_power_spec'] or e['retained_public_targets']!=parent['retained_public_targets']
            or e['control_volumes']!=parent['control_volumes'] or e['rate_limited']!=parent['rate_limited']
            or e['sealed_component_library']!=parent['sealed_component_library'] or e['return_observation']!=RETURN
            or not model_admitted or bool(e.get('reused_unintegrated_model',False))!=bool(reuse)
            or sha256(model)!=e['model_sha256'] or e['model_sha256']==parent['model_sha256']
            or e['simulation_input_overrides']!=['StopTime=10','CaptureErrors=on','SaveFinalState=on',
                                                  'SaveOperatingPoint=on','FinalStateName=routed_pending_terminal']):
        raise ValueError('The attempted relocation changed something outside the registered setup')
    for k,field in ((RUNNER+'.m','producer_sha256'),(Path(__file__).name,'independent_readback_source_sha256'),
                    ('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(k,e['execution_commit'],e[field])
    if sha256(Path(__file__))!=e['independent_readback_source_sha256']:
        raise ValueError('Changed independent C1 auditor')
    old,new=protected_xml(proto),protected_xml(model)
    diff=sorted(n for n in old.keys()|new.keys() if old.get(n)!=new.get(n))
    if diff:
        raise ValueError('Unauthorized persisted system, block, signal, or configuration differences: '+', '.join(diff))
    liquid=record(e['topology']);thermal=record(e['thermal_topology'])
    input_tl=record(parent['topology']);target=expected_liquid_nets(net_set(input_tl,'liquid'),screen['root_edit_contract'])
    actual=net_set(liquid,'liquid')
    if actual!=target or net_set(thermal,'thermal')!=net_set(record(parent['thermal_topology']),'thermal'):
        raise ValueError('Unexpected typed net difference beyond the three authorized liquid nets')
    faces={}
    for stock in x['design']['routes']:
        h,s=stock['pipe_temperature_proxy_path'],stock['block_path']
        face,=(f for f in 'AB' if any({h+':'+f,s+':'+f}<=n for n in actual))
        faces[stock['tag']]=face
    if faces!={'shex':'A','hhex_sma':'B'}:
        raise ValueError('Audited stock/HHEX faces do not match the registered rewire')
    return liquid,thermal,faces,len(old)


def cooling_observations(cycle,t,stock,ret,stock_moved):
    a,b=5000,8500
    i=slice(a+1,b+1)
    get=lambda p,k,u:read_trace(cycle['native'],p,k,u,cycle['time'])
    h=stock['pipe_temperature_proxy_path']
    p=stock['block_path'] if stock_moved else h
    mdot=get(p,'mdot_A' if stock_moved else 'mdot_B','kg/s')
    dt=np.diff(t[a:b+1])
    w=np.maximum(-mdot[i],0.)*dt
    if w.sum()<=0:
        raise ValueError('No actual outflow in the return stage')
    sol=read_trace(cycle['workspace'],MODEL,'ECC_constitutive21_output','model-signal',cycle['time'])[:,42:63]
    mean=sol.mean(1)
    return dict(active_return_mass_kg=float(w.sum()),measured_mass_weighted_return_K=float(w@ret[i]/w.sum()),
        tail_return_K=float(w[-500:]@ret[b-499:b+1]/w[-500:].sum()),
        HHEX_liquid_stage3_removed_heat_J=float(-dt@get(h,'Q_H','W')[i]),
        SMA_mean_xM_at_8p499_s=float(mean[8499]),SMA_new_cooling_max_mean_xM=float(mean[5001:10000].max()),
        SMA_mean_xM_at_9p999_s=float(mean[9999]),SMA_mean_xM_at_exact_end=float(mean[-1]),
        SMA_min_node_xM_at_9p999_s=float(sol[9999].min()),HHEX_stock_net_cycle_delta_J=float(
            np.diff(get(stock['block_path'],'stored_energy','J')[[0,-1]])[0]),
        full_window_inherited_phase_peak_not_used_as_new_cooling_conversion=True)


def audit(a,r,screen,old,x,parent,g):
    p=Path(r['fresh_output_root'])/EXECUTION
    if a.execution.resolve()!=p.resolve() or a.output.resolve()!=p.with_name(READBACK).resolve():
        raise ValueError('Wrong immutable C1 audit destination')
    e=verified(p,a.execution_sha256)
    out=dict(schema='ecc_sma_hhex_downstream_cold_C1_readback_v1',source=info(p,a.execution_sha256),
             registration=info(a.registration,a.registration_sha256),C1_scope_pass=False,
             full_cycle_mechanism_evaluated=False,C1_original_and_routed_mechanism_pass=False,C1_capacity_pass=False,
             candidate_may_be_quarantined_for_same_model_handoff_test=False,
             restart_eligible=False,production_recovery_allowed=False,Table4_eligible=False,
             native_periodic_steady_state_qualified=False,independent_steady_window_verified=False)
    if not e['collection_complete']:
        out.update(incomplete_evidence(e,p),rejected_diagnostic=True)
    else:
        if not e['independent_entry_preflight_pass'] or e['simulation_calls']!=1 or not e['physics_completed'] or e['capture_issues']:
            raise ValueError('Require one completed and preflighted native simulation')
        tl,thermal,faces,parts=model_checks(a,r,screen,x,parent,e)
        t,full,clocks=arm_packets(e,p.parent,0,10000,groups=GROUPS|{'workspace':37})
        extra=full.pop((MODEL,RETURN))
        temp=extra['values']
        if temp.shape!=(10001,1) or extra['unit']!='model-signal':
            raise ValueError('Missing the actual single V6-face return observation')
        _,template,plan,init,design,expected,_,_=mechanism_context(old,x)
        original=local_cycle(x,x['full'],0,0,template)
        changed=dict(template,tl=tl,thermal=thermal,boundary=record(e['boundary']))
        if changed['boundary']!=template['boundary']:
            raise ValueError('The actual pressure/thermal sources changed')
        cycle=local_cycle(x,full,0,0,changed)
        checked,_=check_cycle(e,cycle,plan,init,design,x['design'],expected,cold_start=True,stock_faces=faces)
        if set(checked['checks'])!=set(g['checks']) or len(checked['checks'])!=17:
            raise ValueError('The original four-stage cold mechanism gates changed')
        m=all(checked['checks'].values())
        c=checked['original_diagnostic_capacity_conditions_met']
        n=next(z for z in x['design']['routes'] if z['tag']=='hhex_sma')
        old_return=read_trace(original['workspace'],MODEL,'cv_hhex_sma_b_T_K','model-signal',original['time'])[:,0]
        cp=dict(upstream=cooling_observations(original,original['time'],n,old_return,False),
                downstream=cooling_observations(cycle,t,n,temp[:,0],True))
        cr=p.with_name('cycle_01_physics_review.json')
        write(cr,checked)
        out.update(C1_scope_pass=bool(m and c),full_cycle_mechanism_evaluated=True,
            C1_original_and_routed_mechanism_pass=m,C1_capacity_pass=c,
            candidate_may_be_quarantined_for_same_model_handoff_test=bool(m and c),rejected_diagnostic=not (m and c),
            whole_cycle_review=info(cr),C1_cycle_checks=checked['checks'],C1_failed_checks=checked['failed_mechanism_checks'],
            sample_count=len(t),named_channels=len(full)+1,physical_system_documents_matched=parts,
            max_clock_roundoff_from_storage_s=clocks,verified_common_faces=faces,
            cold_C1_comparison=cp,upstream_transient=compact_numbers(g),downstream_transient=compact_numbers(checked),
            sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'])
    verify_protected(x['protected'])
    out['protected_inputs_unchanged']=True
    write(a.output,out)
    print('C1_READBACK_JSON='+json.dumps(info(a.output)|{'C1_scope_pass':out['C1_scope_pass']}))
    return 0 if out['C1_scope_pass'] else 2


def launch(a,r,x,parent_plan):
    root=Path(r['fresh_output_root'])
    if root.exists():
        raise FileExistsError(root)
    d=parent_plan['design']
    args=(REPO,d['path'],d['sha256'],root,a.registration,a.registration_sha256,sys.executable,'HHEX_downstream_C1')
    body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log=root.with_name(root.name+'.matlab_stdout.log')
    with log.open('xb') as stream:
        code=subprocess.run([str(a.matlab),'-wait','-batch',body],cwd=root.parent,stdout=stream,
                            stderr=subprocess.STDOUT,check=False).returncode
    check=dict(schema='ecc_sma_hhex_downstream_cold_C1_result_v1',registration=info(a.registration,a.registration_sha256),
              matlab_exit=code,logfile=info(log),C1_scope_pass=False,candidate_written=False,
              native_periodic_steady_state_qualified=False,production_recovery_allowed=False,Table4_eligible=False)
    p=root/EXECUTION
    if p.is_file():
        check['execution']=info(p)
    q=root/READBACK
    if q.is_file():
        check['readback']=info(q);verdict=record(check['readback'])
        check['C1_scope_pass']=verdict['C1_scope_pass']
    d=root/'terminal_state_decision.json'
    if d.is_file():
        check['terminal_decision']=info(d)
        terminal=record(check['terminal_decision'])
        if terminal['written']:
            dest=root/CANDIDATE
            check['candidate_written']=bool(code==0 and check['C1_scope_pass'] and
                terminal['execution_sha256']==check['execution']['sha256'] and terminal['snapshot_s']==10 and
                same_record(check['readback'],{'path':terminal['readback_path'],'sha256':terminal['readback_sha256']}) and
                Path(terminal['path']).resolve()==dest.resolve() and sha256(dest)==terminal['sha256'] and
                not terminal['restart_eligible'] and not terminal['production_recovery_allowed'])
    verify_protected(x['protected'])
    path=(root/'C1_result.json') if root.is_dir() else root.with_name(root.name+'.failed.json')
    write(path,check)
    print('FINAL_JSON='+json.dumps(info(path)|dict(C1_scope_pass=check['C1_scope_pass'],candidate_written=check['candidate_written'])))
    return 0 if check['candidate_written'] else 2


def main(a):
    r,screen,old,x,parent_plan,parent,g=prerequisites(a)
    if a.preflight_model:
        model_readback=verified(a.preflight_model,a.preflight_model_sha256)
        _,_,faces,parts=model_checks(a,r,screen,x,parent,model_readback)
        print(f'PREFLIGHT_HHEX_DOWNSTREAM_MODEL_VERIFIED: {parts} XML documents; {faces}.')
        return 0
    if a.execution:
        return audit(a,r,screen,old,x,parent,g)
    _,template,plan,init,design,expected,_,_=mechanism_context(old,x)
    original=local_cycle(x,x['full'],0,0,template)
    replay,_=check_cycle(parent,original,plan,init,design,x['design'],expected,cold_start=True)
    if (replay['checks']!=g['checks'] or not replay['original_diagnostic_capacity_conditions_met']
            or compact_numbers(replay)!=compact_numbers(g)):
        raise ValueError('The original 17 gate and metric checks did not independently replay')
    if a.preflight:
        print('PREFLIGHT_HHEX_DOWNSTREAM_INPUTS_VERIFIED: original 17 C1 gates, metrics, pressure screen and exact roots.')
        return 0
    return launch(a,r,x,parent_plan)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registration',type=Path,required=True)
    p.add_argument('--registration-sha256',required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--preflight',action='store_true')
    mode.add_argument('--preflight-model',type=Path)
    mode.add_argument('--execution',type=Path)
    mode.add_argument('--matlab',type=Path)
    p.add_argument('--preflight-model-sha256')
    p.add_argument('--execution-sha256')
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    if bool(a.preflight_model)!=bool(a.preflight_model_sha256) or bool(a.execution)!=bool(a.execution_sha256 and a.output):
        p.error('Reviews require exact digests and an audit output path')
    a.registration=a.registration.resolve(strict=True)
    raise SystemExit(main(a))
