"""Run one pressure-transparent native placement contrast; never admit an operating point."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Analyze_HeatDriveECC_EndpointInventoryProbe import initial_target_value
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J, MASS_ATOL_KG
from Review_HeatDriveECC_HHEXDownstreamColdC1 import net_set, protected_xml
from Review_HeatDriveECC_HHEXFiniteColdC1 import diagnostics
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Review_HeatDriveECC_SMARoutedCycle import check_cycle
from Run_HeatDriveECC_HHEXDownstreamWarm import FACES, RETURN
from Run_HeatDriveECC_HHEXFiniteWarmEntry import registered_source
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMAPlacementOpenFixture import FLOW_ORDER, PUMP
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    GROUPS, MODEL, REPO, arm_packets, info, matlab_string, record, same_record, sha256, verify_protected,
)


ROOT_XML = 'simulink/systems/system_root.xml'
RUNNER = 'Run_HeatDriveECC_SMAPlacementNative'
SOURCE = 'ecc_inventory_endpoint.conservative_chamber'
STORAGE = set('mdot_A mdot_B Phi_A Phi_B Q_H T_I p_I rho_I u_I stored_mass stored_energy'.split())


def keyset(value):
    """Normalize JSON dict keys and already-materialized set contracts."""
    if isinstance(value, dict):
        return set(value)
    return set(value)


def find_net(nets, key):
    hit, = (n for n in nets if key in n)
    return hit


def build_layout(plan, original):
    if (len(plan['insertions_actual_flow_order']) != 4 or not plan['one_pump_only']
            or not plan['keep_existing_valve_and_pressure_source_laws']
            or plan['common_chamber_volume_fraction_on_each_side'] != .5
            or plan['each_private_chamber_volume_fraction_on_its_side'] != .25):
        raise ValueError('Require the frozen matched-volume placement discriminator')
    prefix = MODEL+'/'
    names = set()
    nodes = {x: [] for x in FLOW_ORDER}
    new = original.copy()
    valves = set()
    for edit in plan['insertions_actual_flow_order']:
        a, b = (prefix+edit[k] for k in ('existing_from', 'existing_to'))
        name = prefix+edit['name']
        if name in names or any(name+':'+face in n for face in 'AB' for n in original):
            raise ValueError('Connector path must be new')
        names.add(name)
        nodes[prefix+edit['common_alias']].append(name)
        cut = find_net(new, a)
        valve_face = b if 'sensor_to_keep_at_valve_face' in edit else a
        valves.add(valve_face.rsplit(':', 1)[0])
        leave = {b}
        if 'sensor_to_keep_at_valve_face' in edit:
            leave.add(prefix+edit['sensor_to_keep_at_valve_face'])
        if not leave.issubset(cut) or a in leave:
            raise ValueError('The registered face/sensor does not share this original wire')
        new.remove(cut)
        new.update((cut-leave|{name+':A'}, frozenset(leave|{name+':B'})))
    taps = []
    for i, valve in enumerate(sorted(valves), 1):
        for side in 'AB':
            base = f'Placement_V{i}_{side}'
            row = dict(valve_face=valve+':'+side, sensor_path=prefix+base+'Sensor',
                       converter_path=prefix+base+'PS', sink_path=prefix+'ToWorkspace_'+base,
                       signal=base+'_MPa')
            net = find_net(new, row['valve_face'])
            new.remove(net)
            new.add(net|{row['sensor_path']+':A'})
            taps.append(row)
    if len(taps) != 8:
        raise ValueError('Every affected selector needs independent A/B pressure')
    chambers = []
    for parent, branches in nodes.items():
        if len(branches) != 2:
            raise ValueError('Each original volume is replaced by one common and two branch volumes')
        for path, fraction in zip((parent, *branches), (.5, .25, .25)):
            volume = plan['connector_volume_per_pump_side_m3']*fraction
            chambers.append(dict(path=path, parent=parent, fraction=fraction,
                                 volume_m3=volume, volume_expression=format(volume, '.17g')))
    return chambers, taps, new


def root_ports(nets):
    return {frozenset(p for p in n if p.rsplit(':',1)[0].count('/') == 1) for n in nets}-{frozenset()}


def root_wire_nets(topology):
    # A hierarchical liquid net can contain two physically separate root wires.
    raw = dict(topology, edges=[x for x in topology['edges'] if x['kind']=='physical_wire_net'])
    return root_ports(net_set(raw,'liquid'))


def sorted_nets(nets):
    return [dict(ports=n) for n in sorted(map(sorted, nets))]


def expected_inventory(e, chambers):
    c = deepcopy(e['control_volumes'])
    rows = {b['block_path']: b for b in c['storage_blocks']}
    targets = {(r['block_path'], r['state_name']): r.copy() for r in e['retained_public_targets']}
    for a in chambers:
        src, path = a['parent'], a['path']
        r = deepcopy(rows[src])
        r['block_path'] = path
        r['mask_parameters']['volume'].update(expression=a['volume_expression'], value=a['volume_m3'])
        rows[path] = r
        if src != path:
            c['type_counts'][2] += 1
            c['endpoint_chamber_paths'].append(path)
        for q in e['retained_public_targets']:
            if q['block_path'] == src:
                state = q['state_name']
                targets[path, state] = dict(q, block_path=path, path=path.split('/',1)[1]+'/'+state,
                    value=q['value']*a['fraction'] if state in ('stored_mass', 'stored_energy') else q['value'])
    c.update(storage_blocks=list(rows.values()), storage_paths=sorted(rows))
    return c, sorted(targets.values(), key=lambda r: r['path'])


def property_node(block, name):
    result, = (x for x in block.iter('P') if x.get('Name') == name)
    return result


def document(path):
    with ZipFile(path) as z:
        return ET.fromstring(z.read(ROOT_XML))


def canonical(x):
    return ET.canonicalize(ET.tostring(x, encoding='unicode'), strip_text=True)


def clone_shape(b):
    b = deepcopy(b)
    for k in ('Name', 'SID'):
        del b.attrib[k]
    for parent in b.iter():
        for k in list(parent):
            if k.tag == 'P' and k.get('Name') in ('Position','ZOrder','SimscapeInstrumentationVariables'):
                parent.remove(k)
    return canonical(b)


def connection_nets(root):
    return {frozenset(p.text for p in group.iter('P') if p.get('Name') in ('Src','Dst'))
            for group in root.findall("Line[@LineType='Connection']")}


def saved_liquid_nets(topology, path_blocks, target):
    keys={k for group in target for k in group}
    port={v['key']:path_blocks[v['block_path'].split('/',1)[1]].get('SID')+
          '#'+v['side'].lower()+':'+str(v['index'])
          for v in topology['vertices'] if v['key'] in keys}
    return {frozenset(port[k] for k in g) for g in target}


def save_metadata_comparison(path,name):
    with ZipFile(path) as z:
        root=ET.fromstring(z.read(name))
    if name=='simulink/blockdiagram.xml':
        for owner in root.iter('UserParameters'):
            for key in ('PhysicalModelingChecksum','PhysicalModelingParameterChecksum'):
                item=owner.find(f"P[@Name='{key}']")
                if item is not None and re.fullmatch(r'[0-9]+',item.text or ''):
                    item.text='REGENERATED_'+key
        for owner in root.iter('ConfigManagerSettings'):
            item=owner.find("P[@Name='ModelVersionFormat']")
            if item is not None and re.fullmatch(r'%<AutoIncrement:[0-9]+\.[0-9]+>',item.text or ''):
                item.text='REGENERATED_SAVE_REVISION'
    else:
        for obj in root.iter('Object'):
            cls=obj.get('ClassName')
            names={'InternalSimMechanicsExplorerSettings','SimMechanicsOpenEditorOnUpdate'}
            slots=[i for i,k in enumerate(obj) if k.tag=='P' and (
                (cls=='simmechanics.DiagnosticsConfigSet' and k.get('Name','').startswith('SimMechanics')) or
                (cls=='simmechanics.ExplorerConfigSet' and k.get('Name') in names))]
            fields=sorted((obj[i] for i in slots),key=lambda k:k.get('Name'))
            if len({k.get('Name') for k in fields})!=len(fields):
                raise ValueError('Duplicate named mechanical configuration property')
            for i,k in zip(slots,fields):
                obj[i]=k
    return canonical(root)


def model_documents(original, specimen, chambers, taps, before, after, inputs):
    old, new = protected_xml(original), protected_xml(specimen)
    del old[ROOT_XML], new[ROOT_XML]
    normalized = {'simulink/blockdiagram.xml','simulink/configSet0.xml'}
    for name in old.keys()|new.keys():
        if old.get(name)==new.get(name):
            continue
        if (name not in normalized or name not in old or name not in new
                or save_metadata_comparison(original,name)!=save_metadata_comparison(specimen,name)):
            raise ValueError('Scientific XML outside the top level changed: '+name)
    a,b = document(original),document(specimen)
    ab,bb = ({x.get('Name'): x for x in rt.findall('Block')} for rt in (a,b))
    discard = []
    for item in chambers:
        name, parent = (item[k].split('/',1)[1] for k in ('path','parent'))
        q = property_node(bb[name], 'volume')
        if float(q.text) != item['volume_m3'] or property_node(bb[name], 'volume_unit').text != 'm^3':
            raise ValueError('The saved geometry does not match the cold charge')
        q.text = property_node(ab[parent], 'volume').text
        if name != parent:
            if clone_shape(bb[name]) != clone_shape(ab[parent]):
                raise ValueError('Private chamber differs from its original full-EOS template')
            discard.append(bb[name])
    for tap in taps:
        names = [tap[k].split('/',1)[1] for k in ('sensor_path','converter_path','sink_path')]
        sensor,converter,sink = (bb[k] for k in names)
        q = property_node(sink, 'VariableName')
        if q.text != tap['signal']:
            raise ValueError('Wrong absolute-pressure channel name')
        q.text = property_node(ab['ToWorkspace_Diagnostic_sma_Pressure_a'], 'VariableName').text
        copies = (sensor,converter,sink)
        bases = ('Diagnostic_sma_Pressure_aSensor','Diagnostic_sma_Pressure_aPS','ToWorkspace_Diagnostic_sma_Pressure_a')
        if any(clone_shape(x) != clone_shape(ab[n]) for x,n in zip(copies,bases)):
            raise ValueError('The pressure tap or converter is not the known zero-flow, absolute MPa probe')
        ids = [x.get('SID') for x in copies]
        for src,dst,conn in ((ids[0]+'#rconn:1',ids[1]+'#lconn:1',True),
                             (ids[1]+'#out:1',ids[2]+'#in:1',False)):
            matches = [ln for ln in b.findall('Line') if
                       [x.text for x in ln.iter('P') if x.get('Name') in ('Src','Dst')] in ([src,dst],[dst,src])]
            if len(matches) != 1 or (matches[0].get('LineType') == 'Connection') != conn:
                raise ValueError('A named pressure probe is not wired to its own converter/sink')
            discard.append(matches[0])
        discard.extend(copies)
    for x in discard:
        b.remove(x)
    old_wires,new_wires=connection_nets(a),connection_nets(b)
    original_cuts=saved_liquid_nets(before,ab,[x['ports'] for x in inputs['previous_root_nets']])
    new_cuts=saved_liquid_nets(after,bb,[x['ports'] for x in inputs['target_root_nets']])
    if (not original_cuts.issubset(old_wires) or not new_cuts.issubset(new_wires)
            or old_wires-original_cuts!=new_wires-new_cuts):
        raise ValueError('Extra or missing physical wire in the saved model')
    for rt in (a,b):
        for child in list(rt):
            if ((child.tag == 'Line' and child.get('LineType') == 'Connection') or
                    (child.tag == 'P' and child.get('Name') in ('Location','ZoomFactor','SIDHighWatermark'))):
                rt.remove(child)
        for line in rt.findall('Line'):
            for parent in line.iter():
                for x in list(parent):
                    if x.tag == 'P' and x.get('Name') in ('ZOrder','Points'):
                        parent.remove(x)
    if canonical(a) != canonical(b):
        raise ValueError('Unregistered root model edit outside storage and calibrated pressure readout')


def verify_model(inputs, execution, output):
    p,e = (record(inputs[k]) for k in ('plan','original_execution'))
    original,t,thermal = (record(x) for x in (p['original_topology'], execution['topology'], execution['thermal_topology']))
    a = net_set(original, 'liquid')
    chambers,taps,new = build_layout(p,a)
    direct = root_wire_nets(original)
    _,_,direct_target = build_layout(p,direct)
    extras = {x['path'] for x in chambers if x['path'] != x['parent']}
    parent_thermal = net_set(record(e['thermal_topology']), 'thermal')
    expected_cv, expected_targets = expected_inventory(e,chambers)
    invariants = dict(scope=(execution['window_s']==[0,10] and not any(execution[k] for k in
                      ('complete_state_imported_or_saved','restart_eligible','table4_eligible'))),
        original_runtime=all(execution[k]==e[k] for k in ('commands','numerics','pump_power_spec','rate_limited')),
        inventories=execution['control_volumes']==expected_cv,
        public_targets=sorted(execution['retained_public_targets'],key=lambda r:r['path'])==expected_targets,
        exact_layout=chambers==inputs['chambers'] and taps==inputs['taps'] and
            sorted_nets(direct-direct_target)==inputs['previous_root_nets'] and
            sorted_nets(direct_target-direct)==inputs['target_root_nets'],
        typed_liquid_wires=net_set(t,'liquid')==new and root_wire_nets(t)==direct_target,
        isolated_thermal_ports=net_set(thermal,'thermal')==parent_thermal|{frozenset({k+':H'}) for k in extras})
    if not all(invariants.values()):
        raise ValueError('Altered contracts: '+', '.join(k for k,v in invariants.items() if not v))
    path = Path(execution['model']['path']).resolve()
    if path != output/(MODEL+'.slx') or sha256(path) != execution['model']['sha256']:
        raise ValueError('Readback must use the isolated saved model')
    if 'unintegrated_model' in inputs and (not execution.get('reused_unintegrated_model') or
            execution['model']['sha256']!=inputs['unintegrated_model']['sha256']):
        raise ValueError('The resumed procedure must use the identical saved, never-integrated model')
    for file,key in ((RUNNER+'.m','producer_sha256'),('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(file,execution['execution_commit'],execution[key])
    model_documents(Path(p['original_model']['path']), path, chambers, taps, original, t, inputs)
    return t,thermal,extras


def chambers_and_pressures(d, original, inputs, design, bounds):
    t=d['time']
    f=lambda p,k,u:native_value(d,p,k,u)
    f0=lambda p,k,u:native_value(original,p,k,u)
    mass_unit,energy_unit='kg','J'
    get=lambda p,q:np.column_stack((f(p,'mdot_'+q,'kg/s'),f(p,'Phi_'+q,'W')))
    low,high=design['pressure_design']['original_pressure_box_Pa']
    rows,compare=[],[]
    for spec in inputs['chambers']:
        p=spec['path'];m,E=(f(p,k,u) for k,u in (('stored_mass',mass_unit),('stored_energy',energy_unit)))
        T,P=f(p,'T_I','K'), f(p,'p_I','Pa')
        table=d['tables'][d['assignment'][p]]
        rho,u=(table[k](np.column_stack((T,P))) for k in ('rho','u'))
        q,power=(get(p,'A')+get(p,'B')).T
        h=f(p,'Q_H','W')
        row=dict(path=p, **ledger(t,m,E,q,power+h), mass_EOS_max_kg=float(abs(m-rho*spec['volume_m3']).max()),
            energy_EOS_max_J=float(abs(E-m*u).max()), heat_port_max_W=float(abs(h).max()),
            pressure_min_max_Pa=[float(P.min()),float(P.max())],
            initial_mass_error_kg=float(abs(m[0]-spec['fraction']*f0(spec['parent'],'stored_mass','kg')[0])),
            initial_energy_error_J=float(abs(E[0]-spec['fraction']*f0(spec['parent'],'stored_energy','J')[0])))
        rows.append(row)
    for common in FLOW_ORDER:
        names=[x['path'] for x in inputs['chambers'] if x['parent']==common]
        base=f0(common,'stored_mass','kg');added=sum(f(p,'stored_mass','kg') for p in names)
        stats=lambda x:dict(endpoint_change_mg=float((x[-1]-x[0])*1e6),peak_to_peak_mg=float(np.ptp(x)*1e6),
            stage_changes_mg=(np.diff(x[[0,3500,5000,8500,10000]])*1e6).tolist())
        compare.append(dict(common=common, candidate_common=stats(f(common,'stored_mass','kg')),
                            candidate_total_same_volume=stats(added), original=stats(base)))
    a,b=FLOW_ORDER
    u1,u2,d1,d2 = [x['path'] for x in inputs['chambers'] if x['path'] != x['parent']]
    ps=lambda q:1e6*signal(d,f'pump_pressure_sma_port_{q.lower()}_MPa')[:,0]
    qp=lambda q:np.column_stack([read_trace(d['sources'],PUMP,k+'_'+q,u,t)
                              for k,u in (('mdot','kg/s'),('Phi','W'))])
    residuals=dict(upstream_join=np.abs(get(a,'B')+get(u1,'B')+get(u2,'B')).max(axis=0).tolist(),
        downstream_split=np.abs(get(b,'A')+get(d1,'A')+get(d2,'A')).max(axis=0).tolist(),
        pump_B=np.abs(get(a,'A')+qp('B')).max(axis=0).tolist(),
        pump_A=np.abs(get(b,'B')+qp('A')).max(axis=0).tolist())
    route_meter_error=max(float(np.max(abs(get(p,'B')[:,0]-signal(d,f'mass_flow_sma_stage{i}_route_kgps')[:,0])))
                          for p,i in ((u1,1),(u2,3)))
    taps={x['valve_face']:1e6*signal(d,x['signal'])[:,0] for x in inputs['taps']}
    common_alias_error=max(float(abs(f(p,'p_I','Pa')-ps(side)).max()) for p,side in ((a,'B'),(b,'A')))
    drop={}
    guard=d['options']['branch']['stage_command_ramp_s']
    insertions=record(inputs['plan'])['insertions_actual_flow_order']
    for i,path,face,common in ((1,u1,'A',a),(3,u2,'A',a),(1,d1,'B',b),(3,d2,'B',b)):
        edit=next(x for x in insertions if MODEL+'/'+x['name']==path)
        port=MODEL+'/'+(edit['existing_to'] if face=='B' else edit['existing_from'])
        valve=port.rsplit(':',1)[0];PA,PB=(taps[valve+':'+k] for k in 'AB')
        common_alias_error=max(common_alias_error,float(abs(taps[port]-f(path,'p_I','Pa')).max()),
                               float(abs(taps[port]-f(common,'p_I','Pa')).max()))
        start=0 if i==1 else 5
        mask=(t>=start+1)&(t<=start+3.5-guard)
        dh=(PB-PA)[mask];head=(ps('A')-ps('B'))[mask]
        drop[valve]=dict(stage=i, A_Pa=[float(PA.min()),float(PA.max())], B_Pa=[float(PB.min()),float(PB.max())],
                         settled_forward_Pa=[float(dh.min()),float(dh.mean()),float(dh.max())],
                         mean_fraction_of_pump_head=float(dh.mean()/head.mean()))
    focused=dict(six_chamber_local_ledgers_and_EOS=all(x['mass_closure_pass'] and x['energy_closure_pass']
        and x['mass_EOS_max_kg']<=MASS_ATOL_KG and x['energy_EOS_max_J']<=ENERGY_ATOL_J and x['heat_port_max_W']<=1e-10
        for x in rows),
        matched_cold_charge=all(sum(x['initial_mass_error_kg'] for x in rows if
            x['path'] in {z['path'] for z in inputs['chambers'] if z['parent']==p})<=bounds['common_mass_budget_kg']
            and sum(x['initial_energy_error_J'] for x in rows if
            x['path'] in {z['path'] for z in inputs['chambers'] if z['parent']==p})<=bounds['common_expanded_energy_budget_J']
            for p in FLOW_ORDER),
        actual_join_and_split_fluxes=all(q<=1e-11 and w<=1e-8 for q,w in residuals.values()) and route_meter_error<=1e-11,
        independent_selector_pressures=all(x.min()>=low and x.max()<=high for x in taps.values()) and
        common_alias_error<=1e-5 and all(v['settled_forward_Pa'][0]>0 for v in drop.values()))
    return dict(checks=focused, chambers=rows, equal_volume_mass_comparison=compare, selector_pressure=drop,
                cut_residuals_kg_s_and_W=residuals, route_meter_residual_kg_s=route_meter_error,
                pressure_alias_residual_Pa=common_alias_error, pressure_box_Pa=[low,high])


def review(x,c,parent,inputs,e,root,t,thermal,added, *, connector_review=chambers_and_pressures):
    _, template, plan, init, old, expected, *_ = mechanism_context(c.old,x)
    if record(e['boundary']) != record(parent['e']['boundary']):
        raise ValueError('Original measured source definitions changed')
    cols=GROUPS|{'storage':GROUPS['storage']+len(added)*len(STORAGE),'workspace':37+len(inputs['taps'])}
    clock,raw,clock_error=arm_packets(e,root,0,10000,groups=cols)
    put={(p,k) for p in added for k in STORAGE}
    probes={(MODEL,row['signal']) for row in inputs['taps']}
    ret=(MODEL,RETURN)
    if keyset(raw) != keyset(parent['data']) | put | probes:
        raise ValueError('Not exactly the original traces plus four full CVs and eight pressure channels')
    groups=dict(x['groups'],native=set(x['groups']['native'])|put,workspace=set(x['groups']['workspace'])|probes)
    full={k:v for k,v in raw.items() if k!=ret}
    now=local_cycle(dict(x,full=full,groups=groups),full,0,0,
        dict(template,contract=e['control_volumes'],tl=t,thermal=thermal,boundary=record(e['boundary']),
             assignment=template['assignment']|{z['path']:template['assignment'][z['parent']] for z in inputs['chambers']}))
    base=local_cycle(x,{k:v for k,v in parent['data'].items() if k!=ret},0,0,
        dict(template,contract=parent['e']['control_volumes'],tl=parent['tl'],thermal=parent['thermal'],
             boundary=record(parent['e']['boundary'])))
    g,_=check_cycle(e,now,plan,init,old,x['design'],expected,cold_start=True,stock_faces=FACES,
                    additional_endpoint_chambers=sorted(added))
    if keyset(g['checks']) != keyset(parent['review']['C1_cycle_checks']):
        raise ValueError('The original seventeen full-device gates have not all been evaluated')
    focused=connector_review(now,base,inputs,x['design'],old['initialization_admission'])
    diag=diagnostics(c,clock,now,raw[ret]['values'][:,0])
    proof=dict(focused,preserved_gate_results=g['checks'], failed_original_gates=g['failed_mechanism_checks'],
               capacity_pass=g['original_diagnostic_capacity_conditions_met'], HHEX_diagnostics=diag,
               original_t0_target_count=len(parent['e']['retained_public_targets']),
               compiled_t0_coordinate_comparisons=[dict(q, observed=initial_target_value(now,q))
                                                   for q in e['retained_public_targets']],
               analog_performance_not_a_steady_point=compact_numbers(g), packet_clock_roundoff_s=clock_error,
               samples=len(clock), named_channels=len(raw), native_full_cycle_review=g)
    proof['bounded_scope_pass']=bool(all(g['checks'].values()) and all(focused['checks'].values()) and
                                    proof['capacity_pass'] and diag['shared_sink_pass'])
    return proof


def sealed_execution(result, b, root):
    e=record(result['execution'])
    if (result['subprocess_exit'] or not e['collection_complete'] or not e['physics_completed']
            or e['simulation_calls']!=1 or e['solver_event']!='ReachedStopTime'
            or e['window_s']!=[0,10] or e['sim_error'] or e['failure']
            or e['input_sha256']!=result['inputs']['sha256'] or not e['independent_preflight_pass']
            or Path(result['execution']['path']).resolve()!=root/'execution.json'):
        raise ValueError(e.get('failure') or e.get('sim_error') or 'Incomplete native solver/evidence')
    log=Path(result['stdout']['path'])
    if sha256(log)!=result['stdout']['sha256']:
        raise ValueError('Changed producer stdout')
    terminal, = (json.loads(line.split('=',1)[1]) for line in log.read_text(encoding='utf-8',errors='replace').splitlines()
                 if line.startswith('FINAL_JSON='))
    if not same_record(result['execution'],terminal) or not same_record(result['registration'],b['registration']):
        raise ValueError('Terminal result is not the registered solver execution')
    return e


def readback_only(failed, output):
    r=record(failed);b=record(r['inputs']);s=record(r['registration'])
    root=Path(s['fresh_output_root']).resolve()
    expected_prefix=root.name+'_readback'
    if (r['scope_pass'] or 'readback' in r or r['checkpoint_written'] or r['production_recovery_allowed']
            or output.parent!=root.parent or not output.name.startswith(expected_prefix)
            or failed['path']!=str(root/'native_placement_result.json')):
        raise ValueError('Readback-only takes a sealed completed simulation with a failed review, never a restart')
    e=sealed_execution(r,b,root)
    entry=s['finite_bundle_C1_entry']
    _,c,parent=registered_source(info(REPO/entry['repo_path'],entry['sha256']))
    if not same_record(parent['C1_execution'],b['original_execution']):
        raise ValueError('The archived comparator and the native run use different parents')
    t,h,added=verify_model(b,e,root)
    proof=review(c.x,c,parent,b,e,root,t,h,added)
    verify_protected(c.x['protected'])
    output.mkdir(exist_ok=False)
    native=dict(failed_readback_result=failed,execution=r['execution'],original_registration=r['registration'],
                producer_commit=e['execution_commit'],readback_commit=commit(),solver_restarted=False,
                additional_simulation_calls=0,scope_pass=proof['bounded_scope_pass'],restart_eligible=False,
                periodic_evaluated=False,table4_eligible=False,production_recovery_allowed=False)
    study=output/'independent_native_review.json';write(study,proof)
    native['readback']=info(study)
    path=output/'readback_only_result.json';write(path,native)
    print('FINAL_JSON='+json.dumps(info(path)|{'scope_pass':native['scope_pass']}),flush=True)
    return 0 if native['scope_pass'] else 2


def launch(reg_path, reg_sha, matlab):
    reg=info(reg_path,reg_sha);s=record(reg)
    if s['schema']!='ecc_sma_connector_native_placement_C1_registration_v1':
        raise ValueError('A committed and separate pressure discriminator registration is required')
    check_producer(Path(__file__).name,commit(),sha256(Path(__file__)))
    planned=info(REPO/s['placement_plan']['repo_path'],s['placement_plan']['sha256'])
    p=record(planned)
    if (p['schema']!='ecc_sma_connector_native_placement_plan_v1' or p['model_built'] or
            p['production_recovery_allowed'] or s['native_window_s']!=[0,10] or s['step_s']!=.001 or s['OP_transfer']):
        raise ValueError('Require a single independent cold diagnostic')
    entry=s['finite_bundle_C1_entry']
    _,c,baseline=registered_source(info(REPO/entry['repo_path'],entry['sha256']))
    original=baseline['e']
    chsrc=info(REPO/'verification/simscape_inventory_endpoint/+ecc_inventory_endpoint/conservative_chamber.ssc',
               s['chamber_source_sha256'])
    if (not same_record(p['original_model'],{'path':original['model_path'],'sha256':original['model_sha256']})
            or not same_record(p['original_topology'],original['topology'])):
        raise ValueError('Placement must start from the original accepted cold comparison model')
    for path in FLOW_ORDER:
        row, = (b for b in original['control_volumes']['storage_blocks'] if b['block_path']==path)
        if (row['source_file']!=SOURCE or row['mask_parameters']['volume']['unit']!='m^3'
                or row['mask_parameters']['volume']['value']!=p['connector_volume_per_pump_side_m3']):
            raise ValueError('The reference has a different chamber law or original volume')
    record(p['open_fixture_result'])
    head=p['hydraulic_screen'];record(info(REPO/head['repo_path'],head['sha256']))
    root=Path(s['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_connector_placement_native_'):
        raise ValueError('Require an owned isolated placement directory')
    a=root_wire_nets(baseline['tl'])
    chambers,taps,new=build_layout(p,a)
    d=c.x['design']
    program_refs={key:info(REPO/d[field]['path'],d[field]['sha256'])
                  for key,field in (('reference','reference'),('program','native_program'))}
    b=dict(schema='ecc_sma_connector_native_inputs_v1',registration=reg,plan=planned,
           original_execution=baseline['C1_execution'],chamber_source=chsrc,chamber_source_name=SOURCE,
           chambers=chambers,taps=taps,previous_root_nets=sorted_nets(a-new),
           target_root_nets=sorted_nets(new-a),**program_refs)
    if 'unintegrated_model_result' in s:
        prev=record(s['unintegrated_model_result']);before=record(prev['inputs'])
        attempt=record(prev['execution'])
        if (prev['scope_pass'] or prev['checkpoint_written'] or prev['subprocess_exit']!=1
                or attempt['physics_completed'] or attempt['simulation_calls']!=0
                or attempt['collection_complete'] or not same_record(before['plan'],planned)
                or not same_record(before['original_execution'],baseline['C1_execution'])
                or attempt['input_sha256']!=prev['inputs']['sha256']):
            raise ValueError('Only an exact saved specimen from a preintegration failure may be copied')
        verify_model(before,attempt,Path(prev['execution']['path']).resolve().parent)
        b['unintegrated_model']=attempt['model']
    root.mkdir(exist_ok=False)
    infile=root/'placement_inputs.json';write(infile,b);inp=info(infile)
    args=','.join(map(matlab_string,(REPO,infile,inp['sha256'],sys.executable)))
    body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
    log=root/'matlab_stdout.log'
    with log.open('xb') as f:
        rc=subprocess.run([str(matlab),'-wait','-batch',body],cwd=root,stdout=f,stderr=subprocess.STDOUT).returncode
    result=dict(registration=reg, inputs=inp, subprocess_exit=rc, stdout=info(log), scope_pass=False,
                checkpoint_written=False, periodic_evaluated=False, table4_eligible=False, production_recovery_allowed=False)
    try:
        result['execution']=info(root/'execution.json')
        e=sealed_execution(result,b,root)
        t,h,added=verify_model(b,e,root)
        audited=review(c.x,c,baseline,b,e,root,t,h,added)
        report=root/'independent_native_review.json';write(report,audited)
        result.update(readback=info(report),scope_pass=audited['bounded_scope_pass'])
    except Exception as failure:
        result['failure']=str(failure)
    protected=c.x['protected']|{chsrc['path']:chsrc['sha256']}
    if 'unintegrated_model' in b:
        a=b['unintegrated_model'];protected[a['path']]=a['sha256']
    verify_protected(protected)
    if not result['scope_pass']:
        write(root/'REJECTED_DO_NOT_RESUME.json', result)
    answer=root/'native_placement_result.json';write(answer,result)
    print('FINAL_JSON='+json.dumps(info(answer)|{'scope_pass':result['scope_pass'],'subprocess_exit':rc}),flush=True)
    return 0 if result['scope_pass'] else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registration',nargs=2,metavar=('PATH','SHA256'))
    parser.add_argument('--matlab',type=Path)
    parser.add_argument('--native-inputs',nargs=2,metavar=('PATH','SHA256'))
    parser.add_argument('--preflight',nargs=2,metavar=('PATH','SHA256'))
    parser.add_argument('--readback-only',nargs=2,metavar=('PATH','SHA256'))
    parser.add_argument('--output',type=Path)
    cli=parser.parse_args()
    if cli.preflight:
        a,digest=cli.native_inputs
        p,q=cli.preflight
        inputs=record(info(Path(a),digest));e=record(info(Path(p),q))
        if e['input_sha256']!=digest or e['simulation_calls']!=0:
            raise ValueError('Preflight requires an unintegrated physical model')
        verify_model(inputs,e,Path(a).resolve().parent)
        print('NATIVE_PLACEMENT_PREFLIGHT_PASSED')
    elif cli.readback_only:
        path, sha=cli.readback_only
        raise SystemExit(readback_only(info(Path(path).resolve(strict=True),sha),cli.output.resolve()))
    else:
        reg,sha=cli.registration
        raise SystemExit(launch(Path(reg).resolve(strict=True),sha,cli.matlab.resolve(strict=True)))
