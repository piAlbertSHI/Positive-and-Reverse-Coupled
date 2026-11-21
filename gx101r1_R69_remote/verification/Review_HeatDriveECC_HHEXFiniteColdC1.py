"""Launch one closed cold bundle C1, with independent structural and native state admission."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import convert, native_value, signal, sources
from Analyze_HeatDriveECC_HHEXDownstreamC3Cause import budget
from Analyze_HeatDriveECC_HHEXStageSequencing import hhex_balance
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J
from Audit_HeatDriveECC_SENativeHHEXInterface import exchange_check
from Audit_HeatDriveECC_TLDomainInventory import literal_vector
from Review_HeatDriveECC_HHEXDownstreamColdC1 import (
    RUNNER, cooling_observations, model_checks as baseline_model_checks, net_set, protected_xml,
    prerequisites as baseline_prerequisites,
)
from Review_HeatDriveECC_SECompliantCycle import SE_SOURCE_ROLES, check_producer
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, incomplete_evidence
from Run_HeatDriveECC_HHEXDownstreamWarm import FACES, RETURN, common_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    GROUPS, MODEL, REPO, arm_packets, info, matlab_string, record, same_record, sha256, verify_protected,
)


RUN_SCHEMA = 'ecc_sma_hhex_finite_bundle_cold_C1_execution_v1'
REG_SCHEMA = 'ecc_sma_hhex_finite_bundle_cold_C1_registration_v1'
EXECUTION = 'HHEX_finite_bundle_C1_execution.json'
READBACK = 'independent_finite_bundle_C1_readback.json'
CANDIDATE = 'QUARANTINE_HHEX_finite_bundle_C1_operating_point.mat'
COLS = GROUPS | {'workspace':37}
OVERRIDES = ['StopTime=10','CaptureErrors=on','SaveFinalState=on',
             'SaveOperatingPoint=on','FinalStateName=routed_pending_terminal']
ORIGINAL = {'Dh':'D_e','Nu_lam':'nuh'}
UNITS = {'Dh':'m','Nu_lam':'1'}


def permitted_document(document, old, requested, *, source):
    root = ET.fromstring(document)
    b, = root.findall("./Block[@Name='SMAHotPipe']")
    p = {}
    for name in (*ORIGINAL, *(k+'_unit' for k in ORIGINAL)):
        item, = [n for n in b.iter('P') if n.get('Name')==name]
        p[name] = item
    for name,unit in UNITS.items():
        if p[name+'_unit'].text != unit:
            raise ValueError('The edited pipe mask changed unit')
        s = p[name].text
        if source:
            if s != old[name]:
                raise ValueError('Original pipe did not have the registered mask expression')
        else:
            value = literal_vector(s)
            if len(value)!=1 or float(value[0])!=requested[name]:
                raise ValueError(f'Wrong stored numeric value for {name}')
        p[name].text = f'REGISTERED_CHANGE_{name}'
    return ET.canonicalize(ET.tostring(root,encoding='unicode'),strip_text=True)


def model_documents(before, after, requested):
    """Use the existing metadata normalizer, with one extra permitted local mask change."""
    old,new = protected_xml(before),protected_xml(after)
    diffs = {n for n in old.keys()|new.keys() if old.get(n)!=new.get(n)}
    if (old.keys()!=new.keys() or len(diffs)!=1 or
            not all(n.startswith('simulink/systems/') and n.endswith('.xml') for n in diffs)):
        raise ValueError('Unexpected model-document changes: '+', '.join(sorted(diffs)))
    document, = diffs
    with ZipFile(before) as z, ZipFile(after) as q:
        a = permitted_document(z.read(document),ORIGINAL,requested,source=True)
        b = permitted_document(q.read(document),ORIGINAL,requested,source=False)
    if a!=b:
        raise ValueError('Other scientific XML changed inside the authorized HHEX document')
    return dict(matched_documents=len(old),two_parameter_document=document,other_scientific_XML_equal=True)


def prerequisites(reg):
    r = record(reg)
    if (r['schema']!=REG_SCHEMA or r['production_recovery_allowed'] or r['table4_eligible']
            or r['whole_device_target_cycle_count']!=1):
        raise ValueError('Require the registered single native cold C1')
    sr = info(REPO/r['source_contract']['path'],r['source_contract']['sha256'])
    s = record(sr)
    if (s['schema']!='ecc_sma_hhex_finite_bundle_cold_C1_source_contract_v1'
            or s['one_native_cold_window_s']!=[0,10] or s['step_s']!=.001
            or not s['cold_state_only_from_original_public_recipe'] or s['may_import_complete_operating_point']
            or s['may_use_prescribed_component_drives_in_closed_loop']
            or not s['hold_terminal_in_memory_until_independent_native_review']
            or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Invalid cold-design source scope')
    component = record(s['component_readback'])
    if (not component['candidate_for_independent_cold_C1_design_review'] or not component['component_physics_pass']
            or component['minimum_late_margin_after_native_scope_and_step_allowance_J']<=0
            or component['closed_loop_mechanism_or_steady_evaluated'] or component['production_recovery_allowed']):
        raise ValueError('Require actual paired finite/shared-sink component passage, not just the screen')
    edit = s['only_allowed_physical_edit']
    if (edit['parameters']!={'Dh':component['geometry']['hydraulic_diameter_m'],'Nu_lam':component['geometry']['laminar_Nu']}
            or edit['parameters']['Nu_lam']!=3.66 or not edit['preserve_units_of_both']):
        raise ValueError('The closed candidate is not the single approved fixture geometry')
    br = s['baseline_registration']
    z = SimpleNamespace(registration=REPO/br['path'],registration_sha256=br['sha256'])
    cfg,screen,old,x,upstream,up,up_proof = baseline_prerequisites(z)
    base,proof = (record(s[k]) for k in ('baseline_execution','baseline_readback'))
    if (not base['collection_complete'] or not base['physics_completed'] or base['complete_state_imported']
            or base['simulation_calls']!=1 or not base['independent_entry_preflight_pass']
            or not proof['C1_scope_pass'] or not proof['C1_capacity_pass']
            or len(proof['C1_cycle_checks'])!=17 or not all(proof['C1_cycle_checks'].values())
            or not same_record(proof['source'],s['baseline_execution'])
            or not same_record(proof['registration'],info(z.registration,z.registration_sha256))
            or not same_record(s['reference_model'],{'path':base['model_path'],'sha256':base['model_sha256']})
            or len(base['retained_public_targets'])!=s['preflight']['retained_public_cold_coordinate_count']
            or len(base['commands'])!=s['preflight']['retained_original_drive_channels']):
        raise ValueError('Wrong original finite C1 cold recipe or mechanism baseline')
    tl,thermal,faces,_ = baseline_model_checks(z,cfg,screen,x,up,base)
    pipe, = (a for a in base['control_volumes']['storage_blocks'] if a['block_path']==edit['block_path'])
    geom = component['geometry']
    if (pipe['source_file']!='foundation.thermal_liquid.elements.pipe'
            or pipe['mask_parameters']['area']['value']!=geom['bore_area_m2']
            or pipe['mask_parameters']['length']['value']!=geom['length_m'] or faces!=FACES):
        raise ValueError('The retained HHEX volume, source block or stock attachment differs')
    keep = [reg,sr,s['component_readback'],component['binding'],component['execution'],component['screen'],
            s['reference_model'],s['baseline_execution'],s['baseline_readback'],base['topology'],base['thermal_topology'],
            base['boundary'],proof['whole_cycle_review'],*base['packets'].values()]
    x['protected'].update({i['path']:i['sha256'] for i in keep})
    verify_protected(x['protected'])
    return SimpleNamespace(reg=reg,r=r,source=s,component=component,cfg=cfg,upstream=upstream,base=base,proof=proof,
                           tl=tl,thermal=thermal,old=old,x=x,edit=edit)


def model_checks(c, e):
    root = Path(c.r['fresh_output_root']).resolve()
    model = Path(e['model_path']).resolve()
    original = Path(c.source['reference_model']['path']).resolve()
    base = c.base
    preserve = ('window_s','reference_execution_sha256','registration_sha256','commands','numerics',
                'retained_public_targets','unchanged_other_cold_target_count','return_observation',
                'control_volumes','pump_power_spec','rate_limited','sealed_component_library',
                'prefix_execution_sha256','prefix_readback_sha256','component_source_sha256')
    if (e['schema']!=RUN_SCHEMA or e['cycle_registration_sha256']!=c.reg['sha256']
            or e['finite_bundle_source_contract_sha256']!=c.r['source_contract']['sha256']
            or e['baseline_C1_execution_sha256']!=c.source['baseline_execution']['sha256']
            or e['component_readback_sha256']!=c.source['component_readback']['sha256']
            or model!=root/original.name or model==original or not same_record(e['source_model'],c.source['reference_model'])
            or e['model_sha256']==base['model_sha256'] or sha256(model)!=e['model_sha256']
            or e['complete_state_imported'] or e['restart_eligible'] or e['Table4_eligible']
            or not e['terminal_state_held_in_memory_until_audit'] or e['reused_unintegrated_model']
            or not e['root_liquid_nets_match_registered_intervention'] or e['same_sealed_cold_model_without_rebuild']
            or e['material_law_changed'] or e['control_program_changed']
            or e['simulation_input_overrides']!=OVERRIDES or any(e[k]!=base[k] for k in preserve)):
        raise ValueError('The new closed cold model changed an unauthorized contract')
    if e['finite_bundle_mask']!=dict(block_path=c.edit['block_path'],old=ORIGINAL,new=c.edit['parameters'],units=UNITS):
        raise ValueError('Runtime mask values differ from the actual fixture')
    for k,v in ((RUNNER+'.m','producer_sha256'),(Path(__file__).name,'independent_readback_source_sha256'),
                ('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(k,e['execution_commit'],e[v])
    if sha256(Path(__file__))!=e['independent_readback_source_sha256']:
        raise ValueError('Independent reviewer changed after registration')
    doc = model_documents(original,model,c.edit['parameters'])
    tl,therm = (record(e[k]) for k in ('topology','thermal_topology'))
    if net_set(tl,'liquid')!=net_set(c.tl,'liquid') or net_set(therm,'thermal')!=net_set(c.thermal,'thermal'):
        raise ValueError('There must be no physical rewire')
    return tl,therm,doc


def cycle_from(c,e,ref,tl,thermal):
    _,template,plan,init,design,expected,*_ = mechanism_context(c.old,c.x)
    path = Path(ref['path'])
    t,full,clocks = arm_packets(e,path.parent,0,10000,groups=COLS)
    bound = record(e['boundary'])
    if bound!=record(c.base['boundary']):
        raise ValueError('Closed heat and pressure source identity or mode changed')
    now = local_cycle(c.x,common_rows(c.x,full),0,0,dict(template,tl=tl,thermal=thermal,boundary=bound))
    g,_ = check_cycle(e,now,plan,init,design,c.x['design'],expected,cold_start=True,stock_faces=FACES)
    if len(g['checks'])!=17 or g['checks'].keys()!=c.proof['C1_cycle_checks'].keys():
        raise ValueError('The independent original 17 C1 gates changed')
    return t,now,full[(MODEL,RETURN)]['values'][:,0],clocks,g


def diagnostics(c, t, now, ret):
    routes = c.x['design']['routes']
    route, = (a for a in routes if a['tag']=='hhex_sma')
    pipe = route['pipe_temperature_proxy_path']
    parent = pipe.rsplit('/',1)[0]
    val = lambda p,k,u: native_value(now,p,k,u)
    h = parent+'/HotSinkMass'
    row, = (v for v in now['contract']['storage_blocks'] if v['block_path']==h)
    a = row['mask_parameters']
    cap = np.prod([float(convert(a[k]['value'],a[k]['unit'],u))
                   for k,u in (('mass','kg'),('sp_heat','J/(K*kg)'))])
    amb, = (v for v in sources(now,expected_roles=SE_SOURCE_ROLES) if v['path']==parent+'/AmbientTempSource')
    sink = exchange_check(now['time'],now['options']['schedule']['stage_end_s'],cap,val(h,'T','K'),val(h,'Q','W'),
                          amb['power'],val(pipe,'Q_H','W'),val(parent+'/HotPipe','Q_H','W'))
    s = lambda k:signal(now,k)[:,0]
    p_a,p_b = (s(f'cv_hhex_sma_{f}_P_Pa') for f in 'ab')
    pa,pb = (1e6*s(f'pump_pressure_sma_port_{f}_MPa') for f in 'ab')
    pressure = dict(cold_half_HHEX_absolute_a_Pa=[float(p_a[5001:].min()),float(p_a[5001:].max())],
                    cold_half_HHEX_absolute_b_Pa=[float(p_b[5001:].min()),float(p_b[5001:].max())],
                    cold_half_signed_drop_min_max_Pa=[float((p_a-p_b)[5001:].min()),float((p_a-p_b)[5001:].max())],
                    pump_differential_min_max_Pa=[float((pb-pa).min()),float((pb-pa).max())],
                    native_face_pressure_midpoint_error_Pa=float(np.max(abs((p_a+p_b)/2-val(pipe,'p_I','Pa')))))
    stock = {}
    for r in routes:
        p = r['block_path']
        stock[r['tag']] = dict(delta_mass_kg=float(np.diff(val(p,'stored_mass','kg')[[0,-1]])[0]),
                               delta_expanded_energy_J=float(np.diff(val(p,'stored_energy','J')[[0,-1]])[0]))
    local = hhex_balance(now,t,route,True)
    return dict(cooling=cooling_observations(now,t,route,ret,True),individual_stock_return=stock,
                no_pair_periodic_drift_evaluated=True,pressure=pressure,shared_sink=sink,
                shared_sink_pass=bool(sink['local_port_power_disagreement_max_W']<=1e-8 and
                    abs(sink['BE_full_cycle_residual_J'])<=ENERGY_ATOL_J
                    and sink['BE_max_step_residual_J']<=ENERGY_ATOL_J),
                signed_cold_half_HHEX=budget(local['stages']['3_and_4']))


def audit(a,c):
    root = Path(c.r['fresh_output_root']).resolve()
    if a.execution.resolve()!=root/EXECUTION or a.output.resolve()!=root/READBACK:
        raise ValueError('Unexpected native evidence destination')
    ref = info(a.execution,a.execution_sha256)
    e = record(ref)
    r = dict(schema='ecc_sma_hhex_finite_bundle_cold_C1_readback_v1',registration=c.reg,source=ref,
             C1_scope_pass=False,C1_original_and_routed_mechanism_pass=False,C1_capacity_pass=False,
             full_cycle_mechanism_evaluated=False,candidate_may_be_quarantined_for_same_model_handoff_test=False,
             restart_eligible=False,production_recovery_allowed=False,Table4_eligible=False,
             native_periodic_steady_state_qualified=False)
    if not e['collection_complete']:
        r.update(incomplete_evidence(e,a.execution))
    else:
        if (e['simulation_calls']!=1 or not e['physics_completed'] or e['solver_event']!='ReachedStopTime'
                or e['capture_issues'] or not e['independent_entry_preflight_pass']):
            raise ValueError('Require a completed native integration with static audit')
        tl,thermal,docs = model_checks(c,e)
        t,now,ret,clocks,g = cycle_from(c,e,ref,tl,thermal)
        p = root/'cycle_01_physics_review.json'
        write(p,g)
        r.update(full_cycle_mechanism_evaluated=True,C1_cycle_checks=g['checks'],C1_failed_checks=g['failed_mechanism_checks'],
            C1_original_and_routed_mechanism_pass=all(g['checks'].values()),
            C1_capacity_pass=g['original_diagnostic_capacity_conditions_met'],whole_cycle_review=info(p),
            sample_count=len(t),named_channels=sum(COLS.values()),max_clock_roundoff_from_storage_s=clocks,
            structural_preflight=docs,transient_metrics=compact_numbers(g),
            baseline_transient_metrics=c.proof['downstream_transient'],sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'])
        try:
            r['separate_HHEX_and_return_diagnostics'] = diagnostics(c,t,now,ret)
        except ValueError as exc:
            r['separate_HHEX_and_return_diagnostic_failure'] = str(exc)
        r['C1_scope_pass'] = bool(r['C1_original_and_routed_mechanism_pass'] and r['C1_capacity_pass']
            and r.get('separate_HHEX_and_return_diagnostics',{}).get('shared_sink_pass',False))
        r['candidate_may_be_quarantined_for_same_model_handoff_test'] = r['C1_scope_pass']
    verify_protected(c.x['protected'])
    r.update(rejected_diagnostic=not r['C1_scope_pass'],protected_inputs_unchanged=True)
    write(a.output,r)
    print('C1_READBACK_JSON='+json.dumps(info(a.output)|{'C1_scope_pass':r['C1_scope_pass']}))
    return 0 if r['C1_scope_pass'] else 2


def launch(a,c):
    root = Path(c.r['fresh_output_root']).resolve()
    if root.exists():
        raise FileExistsError(root)
    inlet = c.upstream['design']
    args = (REPO,inlet['path'],inlet['sha256'],root,a.registration,a.registration_sha256,sys.executable,'HHEX_finite_bundle_C1')
    cmd = f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log = root.with_name(root.name+'.matlab_stdout.log')
    with log.open('xb') as stream:
        code = subprocess.run([str(a.matlab),'-wait','-batch',cmd],stdout=stream,stderr=subprocess.STDOUT,cwd=root.parent).returncode
    r = dict(schema='ecc_sma_hhex_finite_bundle_cold_C1_result_v1',registration=c.reg,matlab_exit=code,logfile=info(log),
             C1_scope_pass=False,candidate_written=False,production_recovery_allowed=False,Table4_eligible=False,
             native_periodic_steady_state_qualified=False)
    for label,file in (('execution',EXECUTION),('readback',READBACK),('terminal_decision','terminal_state_decision.json')):
        p = root/file
        if p.is_file():
            r[label] = info(p)
    if 'readback' in r:
        r['C1_scope_pass'] = record(r['readback'])['C1_scope_pass']
    if 'terminal_decision' in r:
        d = record(r['terminal_decision'])
        if d['written']:
            final = [json.loads(q.split('=',1)[1]) for q in log.read_text(encoding='utf-8',errors='replace').splitlines()
                     if q.startswith('FINAL_JSON=')]
            r['candidate_written'] = bool(code==0 and final==[d] and r['C1_scope_pass'] and d['snapshot_s']==10
                and d['execution_sha256']==r['execution']['sha256'] and not d['restart_eligible']
                and same_record(r['readback'],{'path':d['readback_path'],'sha256':d['readback_sha256']})
                and Path(d['path']).resolve()==root/CANDIDATE and sha256(root/CANDIDATE)==d['sha256'])
    verify_protected(c.x['protected'])
    out = root/'C1_result.json' if root.is_dir() else root.with_name(root.name+'.failed.json')
    write(out,r)
    print('FINAL_JSON='+json.dumps(info(out)|dict(C1_scope_pass=r['C1_scope_pass'],candidate_written=r['candidate_written'])))
    return 0 if r['candidate_written'] else 2


def main(a):
    c = prerequisites(info(a.registration,a.registration_sha256))
    if a.preflight_model:
        _,_,docs = model_checks(c,record(info(a.preflight_model,a.preflight_model_sha256)))
        print('PREFLIGHT_HHEX_FINITE_BUNDLE_MODEL_VERIFIED: '+json.dumps(docs))
        return 0
    if a.execution:
        return audit(a,c)
    t,baseline,ret,_,g = cycle_from(c,c.base,c.source['baseline_execution'],c.tl,c.thermal)
    if (g['checks']!=c.proof['C1_cycle_checks'] or not g['original_diagnostic_capacity_conditions_met']
            or compact_numbers(g)!=c.proof['downstream_transient']):
        raise ValueError('The original 17 passing C1 gates and metrics did not independently replay')
    aux = diagnostics(c,t,baseline,ret)
    if not aux['shared_sink_pass']:
        raise ValueError('The original closed HHEX shared sink did not independently replay')
    if a.preflight:
        print('ORIGINAL_FINITE_C1_PARENT_REPLAYED: 17 original gates, baseline metrics and shared sink ledger.')
        return 0
    return launch(a,c)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--preflight',action='store_true')
    mode.add_argument('--preflight-model',type=Path)
    mode.add_argument('--execution',type=Path)
    cli.add_argument('--preflight-model-sha256')
    cli.add_argument('--execution-sha256')
    cli.add_argument('--output',type=Path)
    a=cli.parse_args()
    if bool(a.preflight_model)!=bool(a.preflight_model_sha256) or bool(a.execution)!=bool(a.execution_sha256 and a.output):
        cli.error('Independent reviews require exact digests and an evidence path')
    a.registration=a.registration.resolve(strict=True)
    if a.matlab:
        a.matlab=a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
