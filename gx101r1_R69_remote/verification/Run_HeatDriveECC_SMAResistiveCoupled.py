"""One native cold SMA-SE cycle with the admitted resistive SMA connector geometry."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

import Run_HeatDriveECC_SMAPlacementNative as placement
from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_CompiledInventoryStates import decode_tags
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J, MASS_ATOL_KG
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SMAConnectorSwitchBoundary import WORK_WINDOWS
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import observed, read_trace
from Run_HeatDriveECC_HHEXFiniteWarmEntry import registered_source
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMASelectorHandoff import score_flow
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    MODEL, REPO, arm_packets, info, matlab_string, record, same_record, sha256, verify_protected,
)


RUNNER = 'Run_HeatDriveECC_SMAResistiveCoupled'
SOURCE = 'ecc_inventory.conservative_chamber'
FITTING = 'fluids.thermal_liquid.pipes_fittings.local_resistance'
CONSTANT_K = 'fluids.thermal_liquid.pipes_fittings.enum.ResistanceLossSpec.Constant'
FLUX_FIELDS = {'mdot_A': 'kg/s', 'mdot_B': 'kg/s', 'Phi_A': 'W', 'Phi_B': 'W'}
FROZEN_FLOW = [.04826, .05334]
HEAD_LIMIT = 350000.


def insert_losses(original, placement_plan, chambers):
    """Keep valve-face sensors, and put each fitting on the valve side as in R3."""
    target = original.copy()
    fittings = []
    suction, discharge = placement.FLOW_ORDER
    for row in placement_plan['insertions_actual_flow_order']:
        branch = MODEL+'/'+row['name']
        outboard = ('B' if row.get('sensor_to_keep_at_valve_face') else 'A')
        valve = MODEL+'/'+row['existing_to' if outboard == 'B' else 'existing_from']
        near = placement.find_net(target, valve)
        away = placement.find_net(target, branch+(':A' if outboard == 'B' else ':B'))
        if near == away or branch+':'+outboard not in near:
            raise ValueError('The registered valve face has a different branch cut')
        name = branch+'Loss'
        target.remove(near)
        target.add(near-{branch+':'+outboard}|{name+':B'})
        if outboard == 'A':
            target.remove(away)
            target.add(away-{branch+':B'}|{branch+':A'})
        target.add(frozenset({branch+':B', name+':A'}))
        fittings.append(dict(path=name, branch=branch, valve_face=valve, suction=outboard=='A',
                             stage=1 if 'SHEX' in row['name'] else 3))
    if len(fittings)!=4 or sum(q['suction'] for q in fittings)!=2:
        raise ValueError('The candidate must have four losses on two mutually selected routes')
    probes = []
    ports = [x['path']+':'+face for x in chambers if x['path']!=x['parent'] for face in 'AB']
    ports.extend((suction+':B', discharge+':A'))
    for i, port in enumerate(ports, 1):
        name = f'Resistive_CV_{i:02d}'; prefix = MODEL+'/'
        row = dict(port=port, signal=name+'_MPa', sensor_path=prefix+name+'Sensor',
                   converter_path=prefix+name+'PS', sink_path=prefix+'ToWorkspace_'+name)
        probes.append(row)
        cut = placement.find_net(target, port)
        target.remove(cut)
        target.add(cut|{row['sensor_path']+':A'})
    # Even an unchanged wire must be restored if one of its handles is replaced.
    replacing = {q['path']+':'+face for q in chambers for face in 'AB'}
    return (fittings, probes, target,
            placement.sorted_nets((original-target)|{g for g in original if g&replacing}),
            placement.sorted_nets((target-original)|{g for g in target if g&replacing}))


def registered_inputs(reg):
    s = record(reg)
    if (s['schema']!='ecc_sma_resistive_coupled_cold_C1_registration_v1'
            or s['window_s']!=[0,10] or s['native_step_s']!=.001 or s['maximum_simulation_calls']!=1
            or any(s[k] for k in ('use_operating_point','save_checkpoint','long_cycle_allowed'))
            or s['geometry_m']!=.0038 or s['original_flow_gate_kg_s']!=FROZEN_FLOW
            or s['original_software_head_limit_Pa']!=HEAD_LIMIT):
        raise ValueError('Require one registered 0-10 s cold test under the original mechanism')
    root = Path(s['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_resistive_coupled_cold_C1_'):
        raise ValueError('Require a fresh owned diagnostic root')
    see = record(s['selector_R3']); qualify = record(see['readback'])
    tape_inputs = record(see['inputs'])
    geometry = tape_inputs['split']
    if (see['solver_exit'] or not see['passed'] or see['restart_eligible']
            or not all(qualify[k] for k in ('switch_fixture_scope_pass','reference_reacquisition_pass',
                       'split_physical_including_initial_coordinates_pass','split_has_guarded_numerical_flow_margin'))
            or qualify['coupled_state_qualified'] or qualify['production_recovery_allowed']
            or qualify['new_simulation_window_local_s']!=[.075,10]
            or tape_inputs['steps_s']!=[.001,.0005] or tape_inputs['flow_bands_kg_s']!=[FROZEN_FLOW]*2
            or (geometry['diameter_m'],geometry['common_fraction'],geometry['roughness_m'],geometry['K_total'])
            !=(.0038,.5,15e-6,1.)):
        raise ValueError('Geometry must come from the accepted two-grid standalone selector only')
    stock, = (q for q in tape_inputs['components'] if q['package']=='ecc_inventory')
    fixture_e = record(see['execution'])
    _, = (row for row in fixture_e['models'] if row['arm']=='split38')
    admitted = record(s['transparent_C1']); proof = record(admitted['readback'])
    src_result = record(admitted['failed_readback_result'])
    src_inputs = record(src_result['inputs']); p = record(src_inputs['plan'])
    src_root = Path(admitted['execution']['path']).resolve().parent
    src = placement.sealed_execution(src_result,src_inputs,src_root)
    if (not same_record(admitted['execution'],src_result['execution']) or not admitted['scope_pass']
            or not proof['bounded_scope_pass'] or admitted['restart_eligible'] or admitted['solver_restarted']
            or admitted['additional_simulation_calls'] or len(proof['preserved_gate_results'])!=17
            or not all(proof['preserved_gate_results'].values())):
        raise ValueError('The pressure-transparent split comparator is not the accepted native C1')
    # Recover the original coupled mechanism context, never its private state.
    origin = record(admitted['original_registration'])['finite_bundle_C1_entry']
    _, context, parent = registered_source(info(REPO/origin['repo_path'],origin['sha256']))
    t,h,added = placement.verify_model(src_inputs,src,src_root)
    if not same_record(parent['C1_execution'],src_inputs['original_execution']):
        raise ValueError('Compare against both sealed original and transparent C1 on the same setup')
    freeze = info(REPO/'verification/c200_mainline_freeze_contract.json',s['freeze_sha256'])
    f = record(freeze)
    protected = context.x['protected']|{r['path']:r['sha256'] for r in (
        reg,freeze,s['selector_R3'],see['readback'],see['execution'],see['inputs'],stock,*tape_inputs['installed'],
        s['transparent_C1'],admitted['readback'],admitted['execution'],src_result['inputs'],
        src_result['stdout'],src['model'],src['topology'],src['thermal_topology'],src['boundary'],*src['packets'].values())}
    protected.update({str(REPO/f[k+'_relative_path']):f[k+'_sha256'] for k in ('result','checkpoint')})
    protected[str(REPO/(MODEL+'.slx'))] = s['protected_worktree_model_sha256']
    staged = {}
    if 'preintegration_failure' in s:
        previous=s['preintegration_failure']
        outcome=record(previous); plan=record(outcome['registration']); stop=record(outcome['execution'])
        provenance={'fresh_output_root','preintegration_failure','staged_library'}
        if ({k:v for k,v in plan.items() if k not in provenance}!={k:v for k,v in s.items() if k not in provenance}
                or plan['fresh_output_root']==s['fresh_output_root'] or outcome['subprocess_exit']!=1
                or Path(previous['path']).resolve()!=Path(plan['fresh_output_root']).resolve()/'result.json'
                or outcome['scope_pass'] or outcome['new_simulation_calls']!=0
                or stop['simulation_calls']!=0 or stop['physics_completed'] or stop['collection_complete']):
            raise ValueError('Only a sealed stop before integration can reuse the one-cycle registration')
        protected.update({q['path']:q['sha256'] for q in (previous,outcome['registration'],outcome['execution'],
                                                          outcome['stdout'],outcome['inputs'])})
        if 'staged_library' in s:
            prev_root=Path(previous['path']).resolve().parent
            library=s['staged_library']
            if (Path(library['path']).resolve()!=prev_root/'build/ecc_inventory_lib.slx'
                    or not same_record(record(outcome['inputs'])['source_model'],src['model'])):
                raise ValueError('The staged model and library must belong to the registered unintegrated build')
            verify_model(record(outcome['inputs']),stop,prev_root)
            stock_copy=info(prev_root/'build/+ecc_inventory/conservative_chamber.ssc',stock['sha256'])
            staged=dict(staged_model=stop['model'],staged_library=library,staged_source=stock_copy)
            protected.update({q['path']:q['sha256'] for q in staged.values()})
    verify_protected(protected)
    old_nets = placement.root_wire_nets(t)
    chambers = [dict(r) for r in src_inputs['chambers']]
    for row in chambers:
        target = {q['state_name']: q for q in src['retained_public_targets'] if q['block_path']==row['path']}
        row['cold_PT'] = [target[k] for k in ('p_I','T_I')]
        row['mask'] = {k:dict(value=value,unit=unit,expression=format(value,'.17g')) for k,value,unit in (
            ('volume',row['volume_m3'],'m^3'),('length',geometry['length_per_side_m']*row['fraction'],'m'),
            ('area',geometry['area_m2'],'m^2'),('Dh',geometry['diameter_m'],'m'),
            ('roughness',geometry['roughness_m'],'m'),('friction_scale',1.,'1'),
            ('convection_length',geometry['diameter_m'],'m'))}
    if (len(chambers)!=6 or any(sum(r['volume_m3'] for r in chambers if r['parent']==p)
            !=geometry['volume_per_side_m3'] for p in placement.FLOW_ORDER)):
        raise ValueError('Resistive layout must keep the same two cold charges')
    fits,probes,_,before,after = insert_losses(old_nets,p,chambers)
    e = parent['e']
    b = dict(schema='ecc_sma_resistive_coupled_cold_C1_inputs_v1',registration=reg,
             source_execution=admitted['execution'], source_model=src['model'],
             chamber_source=stock, installed=tape_inputs['installed'], geometry=geometry,
             routed_library=e['sealed_component_library'],reference=src_inputs['reference'],
             program=src_inputs['program'], chambers=chambers,fittings=fits,probes=probes,
             taps=src_inputs['taps']+probes, previous_root_nets=before,target_root_nets=after,
             return_observation=e['return_observation'], pressure_domain_Pa=tape_inputs['pressure_domain_Pa'],**staged)
    return root,b,context,parent,src,src_root,t,h,added,protected


def by_name(xml):
    return {x.get('Name'):x for x in xml.findall('Block')}


def relative(path):
    return path.split('/',1)[1]


def assert_mask(block, expected):
    prop = placement.property_node
    for name,(val,unit) in expected.items():
        if (float(prop(block,name).text)!=val or prop(block,name+'_unit').text!=unit):
            raise ValueError('Wrong declared mask: '+block.get('Name')+'/'+name)


def verify_model(b,e,root, *, window_s=(0,10)):
    src = record(b['source_execution'])
    before, parent_heat = (record(src[k]) for k in ('topology','thermal_topology'))
    liquid,thermal = (record(e[k]) for k in ('topology','thermal_topology'))
    if (any(e[k]!=src[k] for k in ('commands','numerics','pump_power_spec','retained_public_targets','rate_limited'))
            or e['window_s']!=list(window_s) or e['complete_state_imported_or_saved']
            or e['restart_eligible'] or e['table4_eligible']):
        raise ValueError('Cold targets, command and solver contracts must be copied exactly')
    old_cuts,new_cuts = ({frozenset(q['ports']) for q in b[k]} for k in ('previous_root_nets','target_root_nets'))
    old_graph = placement.root_wire_nets(before)
    if (not old_cuts.issubset(old_graph) or placement.root_wire_nets(liquid)!=old_graph-old_cuts|new_cuts
            or placement.net_set(thermal,'thermal')!=placement.net_set(parent_heat,'thermal')):
        raise ValueError('Unexpected liquid wiring or change to a solid, HHEX, CHEX or buffer thermal port')
    path = Path(e['model']['path']).resolve()
    if path!=root/(MODEL+'.slx') or sha256(path)!=e['model']['sha256']:
        raise ValueError('Only the isolated new model may integrate')
    if 'staged_model' in b and e['model']['sha256']!=b['staged_model']['sha256']:
        raise ValueError('The fresh solve must use the exact previously verified unintegrated model')
    for n,k in ((RUNNER+'.m','producer_sha256'),('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(n,e['execution_commit'],e[k])
    prior = Path(b['source_model']['path'])
    old_docs,new_docs = placement.protected_xml(prior),placement.protected_xml(path)
    old_docs.pop(placement.ROOT_XML); new_docs.pop(placement.ROOT_XML)
    for name in old_docs.keys()|new_docs.keys():
        if old_docs.get(name)!=new_docs.get(name) and (
                name not in ('simulink/configSet0.xml','simulink/blockdiagram.xml') or
                placement.save_metadata_comparison(prior,name)!=placement.save_metadata_comparison(path,name)):
            raise ValueError('Unexpected scientific XML change: '+name)
    a,d = placement.document(prior),placement.document(path)
    ab,db = by_name(a),by_name(d)
    l_before,l_after = (placement.saved_liquid_nets(t,bl,cuts) for t,bl,cuts in (
        (before,ab,old_cuts),(liquid,db,new_cuts)))
    old_removed,new_removed = [],[]
    cv = deepcopy(src['control_volumes'])
    new_cv = {q['block_path']:q for q in e['control_volumes']['storage_blocks']}
    actual_types = {q['block_path']:q for q in liquid['blocks']}
    prop = placement.property_node
    for row in b['chambers']:
        p = row['path']; name = relative(p); block = db[name]
        if prop(block,'SourceFile').text!=SOURCE or prop(ab[name],'SourceFile').text!=placement.SOURCE:
            raise ValueError('Wrong full-EOS component class replaced')
        assert_mask(block,{k:(r['value'],r['unit']) for k,r in row['mask'].items()})
        for q in row['cold_PT']:
            k=q['state_name'];assert_mask(block,{k:(q['value'],q['unit'])})
            if prop(block,k+'_priority').text!=q['priority'] or prop(block,k+'_specify').text!='on':
                raise ValueError('The public pressure/temperature priority changed')
        repl, = (r for r in cv['storage_blocks'] if r['block_path']==p)
        repl.update(source_file=SOURCE,mask_parameters=row['mask'],
                    reference_block=prop(block,'SourceBlock').text.replace('//','/'),
                    actual_mask_type=actual_types[p]['mask_type'])
        # Simulink may escape a slash in a generated library name.
        if repl['reference_block']!=new_cv[p]['reference_block'].replace('//','/'):
            raise ValueError('Inventory registry refers to a different component instance')
        repl['reference_block']=new_cv[p]['reference_block']
        old_removed.append(ab[name]); new_removed.append(block)
    if e['control_volumes']!=cv:
        raise ValueError('Non-target storage or physical source metadata changed')
    for row in b['fittings']:
        p=row['path']; block=db[relative(p)]
        if prop(block,'SourceFile').text!=FITTING or prop(block,'resistance_loss_spec').text!=CONSTANT_K:
            raise ValueError('The local loss must be the registered native constant K element')
        assert_mask(block,{'flow_area':(b['geometry']['area_m2'],'m^2'),'loss_coeff_AB':(.5,'1'),
                           'loss_coeff_BA':(.5,'1'),'Re_c':(150.,'1')})
        new_removed.append(block)
    for row in b['probes']:
        copies = [db[relative(row[k])] for k in ('sensor_path','converter_path','sink_path')]
        ref = [ab[x] for x in ('Diagnostic_sma_Pressure_aSensor','Diagnostic_sma_Pressure_aPS',
                               'ToWorkspace_Diagnostic_sma_Pressure_a')]
        n = prop(copies[-1],'VariableName')
        if n.text!=row['signal']:
            raise ValueError('Incorrect absolute pressure output label')
        n.text=prop(ref[-1],'VariableName').text
        if any(placement.clone_shape(x)!=placement.clone_shape(y) for x,y in zip(copies,ref)):
            raise ValueError('The new taps must be copies of the original absolute MPa probes')
        i,j,k = (x.get('SID') for x in copies)
        net = frozenset((i+'#rconn:1',j+'#lconn:1'))
        l_after.add(net)
        line, = (x for x in d.findall('Line') if {p.text for p in x.iter('P') if
                  p.get('Name') in ('Src','Dst')}=={j+'#out:1',k+'#in:1'} and not x.get('LineType'))
        new_removed.extend([*copies,line])
    old_wires,new_wires = (placement.connection_nets(x) for x in (a,d))
    if (not l_before.issubset(old_wires) or not l_after.issubset(new_wires)
            or old_wires-l_before!=new_wires-l_after):
        raise ValueError('Unregistered physical wire changed in the saved SLX')
    for xml, removed in ((a,old_removed),(d,new_removed)):
        for q in removed:
            xml.remove(q)
        for q in list(xml):
            if (q.tag=='Line' and q.get('LineType')=='Connection') or (
                    q.tag=='P' and q.get('Name') in ('Location','ZoomFactor','SIDHighWatermark')):
                xml.remove(q)
        for line in xml.findall('Line'):
            for parent in line.iter():
                for q in list(parent):
                    if q.tag=='P' and q.get('Name') in ('Points','ZOrder'):
                        parent.remove(q)
    if placement.canonical(a)!=placement.canonical(d):
        raise ValueError('Unregistered change to an inherited valve, controller, solver or coupled signal')
    return liquid,thermal


def extrema(x):
    return [float(np.min(x)),float(np.max(x))]


def hydraulic_cycle(d):
    t = d['time']
    sig = lambda name: signal(d,name)[:,0]
    a,b = (sig('pump_pressure_sma_port_'+side+'_MPa')*1e6 for side in 'ab')
    head = a-b
    source = d['sources']
    q = read_trace(source,placement.PUMP,'q_A','m^3/s',t)
    power = sig('pressure_command_sma_MPa')
    command_error = float(np.max(abs(head+1e6*power)))
    rates = head*(-q)
    windows = {}
    for name,start,stop in WORK_WINDOWS:
        sl = slice(round(1000*start),round(1000*stop)+1)
        windows[name] = right_integral(t[sl],rates[sl])
    work = right_integral(t,rates)
    p = source[placement.PUMP,'power']
    source_heat = convert(p['values'][:,0],p['unit'],'W')
    states = -1e6*sig('cv_PI_sma_state')
    return dict(signed_hydraulic_work_J=work, work_by_window_J=windows,
                partition_residual_J=abs(work-sum(windows.values())),
                source_heat_J=right_integral(t,source_heat), source_heat_max_abs_W=float(abs(source_heat).max()),
                measured_head_min_max_Pa=extrema(head), command_tracking_max_abs_Pa=command_error,
                software_head_limit_Pa=HEAD_LIMIT, software_remaining_Pa=HEAD_LIMIT-float(head.max()),
                measured_PI_integral_min_max_Pa=extrema(states),
                hardware_efficiency_or_pump_curve_inferred=False,
                flow_windows=score_flow(t,-sig('mass_flow_sma_stage13_kgps'),[FROZEN_FLOW]*2))


def focus(now, base, b, design, limits, *, hydraulic_observations, action_tags,
          pressure_storage=None, transparent=None):
    t = now['time']; low,high = b['pressure_domain_Pa']
    sig = lambda k: signal(now,k)[:,0]
    v = lambda p,k,u: native_value(now,p,k,u)
    actual_pressure = {q['port']:1e6*sig(q['signal']) for q in b['probes']}
    valve_pressure = {q['valve_face']:1e6*sig(q['signal']) for q in b['taps'] if 'valve_face' in q}
    pressure = actual_pressure|valve_pressure
    suction,discharge=placement.FLOW_ORDER
    pressure[suction+':A'] = 1e6*sig('pump_pressure_sma_port_b_MPa')
    pressure[discharge+':B'] = 1e6*sig('pump_pressure_sma_port_a_MPa')
    stocks=[]; comparisons=[]; tags={(r['block'],r['variable_name']):decode_tags(r) for r in action_tags}
    q = lambda p,f: np.column_stack([v(p,key+'_'+f,u) for key,u in (('mdot','kg/s'),('Phi','W'))])
    for ch in b['chambers']:
        p=ch['path']
        m,U=(v(p,k,u) for k,u in (('stored_mass','kg'),('stored_energy','J')))
        T,P=v(p,'T_I','K'),v(p,'p_I','Pa')
        h=v(p,'Q_H','W')
        md,phi=(q(p,'A')+q(p,'B')).T
        table=now['tables'][now['assignment'][p]]
        rho,u=(table[k](np.column_stack((T,P))) for k in ('rho','u'))
        pressure[p+':internal']=P
        passive = max(float(np.max(-np.minimum(0.,(pressure[p+':'+f]-P)*q(p,f)[:,0]))) for f in 'AB')
        stock=dict(path=p,**ledger(t,m,U,md,phi+h), max_wall_heat_W=float(abs(h).max()),
                   mass_EOS_error_kg=float(abs(m-rho*ch['volume_m3']).max()),
                   energy_EOS_error_J=float(abs(U-m*u).max()), face_passivity_deficit_Pa_kg_s=passive,
                   compiled_MU_retained=all(tags[p,k]['isDifferential'] and tags[p,k]['isRetained']
                                            for k in ('stored_mass','stored_energy')))
        if limits is not None:
            m0,U0=(native_value(base,ch['parent'],k,u)[0]*ch['fraction'] for k,u in (
                ('stored_mass','kg'),('stored_energy','J')))
            stock.update(initial_mass_error_kg=float(abs(m[0]-m0)),initial_energy_error_J=float(abs(U[0]-U0)))
        stocks.append(stock)
    def loss(p,f):
        return np.column_stack([read_trace(hydraulic_observations,p,k+'_'+f,u,t)
                               for k,u in (('mdot','kg/s'),('Phi','W'))])
    fitting_checks = []
    for row in b['fittings']:
        p,branch = row['path'],row['branch']
        a,z=loss(p,'A'),loss(p,'B')
        drop=pressure[branch+':B']-pressure[row['valve_face']]
        bad=float(np.maximum(0.,-drop*a[:,0]).max())
        network=np.max(abs(q(branch,'B')+a),axis=0)
        across=np.max(abs(a+z),axis=0)
        stage1=row['stage']==1
        sl=slice(1000,3351) if stage1 else slice(6000,8351)
        valve=row['valve_face'].rsplit(':',1)[0]
        valve_fwd=pressure[valve+':B']-pressure[valve+':A']
        fitting_checks.append(dict(path=p,stage=row['stage'],mass_and_energy_closure=across.tolist(),
            branch_fitting_face_closure=network.tolist(), passivity_deficit_Pa_kg_s=bad,
            settled_abs_loss_Pa=extrema(abs(drop[sl])),settled_valve_forward_Pa=extrema(valve_fwd[sl]),
            passed=bool(max(across[0],network[0])<=1e-11 and max(across[1],network[1])<=1e-8
                        and bad<1e-6 and valve_fwd[sl].min()>0.)))
    qp = lambda f:np.column_stack([read_trace(now['sources'],placement.PUMP,k+'_'+f,u,t)
                                 for k,u in (('mdot','kg/s'),('Phi','W'))])
    joins = [q(p,'A' if p==discharge else 'B')+sum(q(r['branch'],'A') for r in b['fittings']
             if r['suction']==(p==suction)) for p in placement.FLOW_ORDER]
    joins.extend((q(suction,'A')+qp('B'),q(discharge,'B')+qp('A')))
    cut_error = np.max(np.abs(joins),axis=(0,1))
    for p in placement.FLOW_ORDER:
        names=[r['path'] for r in b['chambers'] if r['parent']==p]
        staged=lambda y: dict(net_mg=float((y[-1]-y[0])*1e6),swing_mg=float(np.ptp(y)*1e6),
                             stage_changes_mg=(np.diff(y[[0,3500,5000,8500,10000]])*1e6).tolist())
        entry=dict(path=p,resistive=staged(sum(v(n,'stored_mass','kg') for n in names)))
        if base is not None:
            entry['common']=staged(native_value(base,p,'stored_mass','kg'))
        if pressure_storage is not None:
            entry['transparent']=staged(sum(convert(pressure_storage[n,'stored_mass']['values'][:,0],
                                pressure_storage[n,'stored_mass']['unit'],'kg') for n in names))
        comparisons.append(entry)
    pump = hydraulic_cycle(now)
    nums = (min(x.min() for x in pressure.values()),max(x.max() for x in pressure.values()))
    switches = [dict(center_s=idx/1000,minimum_absolute_Pa=min(float(x[idx-5:idx+6].min()) for x in pressure.values()),
        maximum_absolute_Pa=max(float(x[idx-5:idx+6].max()) for x in pressure.values()),
        center_signed_loop_flow_kg_s=float(-sig('mass_flow_sma_stage13_kgps')[idx])) for idx in (75,5075)]
    flow_ok=all(r['out_of_band_count']==0 and r['samples']==2351 for r in pump['flow_windows'])
    checks=dict(absolute_pressure_box=bool(low<=nums[0]<=nums[1]<=high),
        original_software_head_and_actual_faces=bool(pump['software_remaining_Pa']>=-1e-6 and
            pump['measured_head_min_max_Pa'][0]>=-20000.000001 and pump['command_tracking_max_abs_Pa']<1e-4
            and pump['partition_residual_J']<=1e-9 and pump['source_heat_max_abs_W']<1e-8),
        exact_native_flow_windows=flow_ok, proved_fitting_faces_and_passivity=all(f['passed'] for f in fitting_checks),
        common_join_split_and_pump_port_closures=bool(cut_error[0]<=1e-11 and cut_error[1]<=1e-8),
        six_stock_conservation_and_EOS=all(x['mass_closure_pass'] and x['energy_closure_pass'] and
            x['mass_EOS_error_kg']<=MASS_ATOL_KG and x['energy_EOS_error_J']<=ENERGY_ATOL_J and
            x['max_wall_heat_W']<=1e-10 and x['face_passivity_deficit_Pa_kg_s']<1e-6 and
            x['compiled_MU_retained'] for x in stocks))
    if limits is not None:
        checks['cold_charge_retained']=all(sum(x[key] for x in stocks if x['path'] in
            {c['path'] for c in b['chambers'] if c['parent']==p})<=limits[limit] for p in placement.FLOW_ORDER
            for key,limit in (('initial_mass_error_kg','common_mass_budget_kg'),
                              ('initial_energy_error_J','common_expanded_energy_budget_J')))
    report=dict(checks=checks,pressure_extrema_Pa=list(map(float,nums)),switches=switches,
                fitting_readback=fitting_checks,stock_readback=stocks,cut_residuals_kg_s_and_W=cut_error.tolist(),
                equal_volume_mass_comparison=comparisons,resistive_pump=pump)
    if base is not None:
        report['original_common_pump']=hydraulic_cycle(base)
    if transparent is not None:
        report.update(transparent_pump=transparent,pump_work_delta_J=pump['signed_hydraulic_work_J']-
                      transparent['signed_hydraulic_work_J'])
    return report


def review_run(result,b,c,parent,src,src_root,root,added):
    e=placement.sealed_execution(result,b,root)
    t,h=verify_model(b,e,root)
    pressure_storage=observed(src_root,src['packets']['storage'])
    # Same exact sign and window applied to the saved pressure-transparent C1.
    clock,raw,_=arm_packets(src,src_root,0,10000,groups={k:v['columns'] for k,v in src['packets'].items()})
    ws={(p,k):dict(r,time_s=clock) for (p,k),r in raw.items() if p==MODEL}
    sources={k:dict(r,time_s=clock) for k,r in raw.items() if k[0]==placement.PUMP}
    transparent=hydraulic_cycle(dict(time=clock,model=MODEL,workspace=ws,sources=sources))
    losses=observed(root,e['fitting_packet'])
    if set(losses)!={(x['path'],k) for x in b['fittings'] for k in FLUX_FIELDS}:
        raise ValueError('No complete native observation of the four loss elements')

    def independent(now,base,inputs,design,limits):
        return focus(now,base,inputs,design,limits,pressure_storage=pressure_storage,
                     hydraulic_observations=losses,action_tags=e['storage_tags'],transparent=transparent)

    return placement.review(c.x,c,parent,b,e,root,t,h,added,connector_review=independent)


def process(reg, matlab, saved=None):
    root,b,c,parent,src,src_root,_,_,added,protected=registered_inputs(reg)
    output=root
    if saved is None:
        check_producer(Path(__file__).name,commit(),sha256(Path(__file__)))
        root.mkdir(exist_ok=False)
        infile=root/'inputs.json';write(infile,b);ip=info(infile)
        args=','.join(map(matlab_string,(REPO,infile,ip['sha256'],sys.executable)))
        body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
        log=root/'matlab_stdout.log'
        print(f'Native coupled diagnostic, one foreground 0-10 s solve: {root}',flush=True)
        with log.open('xb') as stream:
            rc=subprocess.run([str(matlab),'-wait','-batch',body],cwd=root,stdout=stream,
                              stderr=subprocess.STDOUT).returncode
        result=dict(registration=reg,inputs=ip,stdout=info(log),subprocess_exit=rc)
        if (root/'execution.json').is_file():
            result['execution']=info(root/'execution.json')
    else:
        frozen=record(saved)
        if (Path(saved['path']).resolve()!=root/'result.json' or
                not same_record(frozen['registration'],reg) or record(frozen['inputs'])!=b):
            raise ValueError('Readback must use the identical, naturally exited experiment')
        placement.sealed_execution(frozen,b,root)
        output=root.with_name(root.name+'_readback')
        output.mkdir(exist_ok=False)
        result={k:frozen[k] for k in ('registration','inputs','stdout','subprocess_exit','execution')}
        result['previous_result']=saved
    result.update(scope_pass=False,new_simulation_calls=0 if saved else None,
                  readback_commit=commit(), readback_producer_sha256=sha256(Path(__file__)),
                  checkpoint_written=False,restart_eligible=False,production_recovery_allowed=False,
                  table4_eligible=False,periodic_evaluated=False)
    try:
        e=record(result['execution'])
        if saved is None:
            result['new_simulation_calls']=e['simulation_calls']
        proof=review_run(result,b,c,parent,src,src_root,root,added)
        independent=output/'independent_coupled_readback.json';write(independent,proof)
        result.update(readback=info(independent),scope_pass=proof['bounded_scope_pass'])
    except Exception as failure:
        result['failure']=str(failure)
    verify_protected(protected)
    if not result['scope_pass']:
        write(output/'REJECTED_DO_NOT_RESUME.json',result)
    path=output/'result.json';write(path,result)
    print('FINAL_JSON='+json.dumps(info(path)|{'scope_pass':result['scope_pass'],
          'subprocess_exit':result['subprocess_exit']}),flush=True)
    return 0 if result['scope_pass'] else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--registration',nargs=2,metavar=('PATH','SHA256'))
    mode.add_argument('--preflight',nargs=4,metavar=('INPUTS','SHA256','MODEL_RECORD','SHA256'))
    mode.add_argument('--readback-only',nargs=2,metavar=('RESULT','SHA256'))
    parser.add_argument('--matlab',type=Path)
    a=parser.parse_args()
    if a.preflight:
        i,h,p,q=a.preflight
        b=record(info(Path(i),h));e=record(info(Path(p),q))
        if e['simulation_calls'] or e['input_sha256']!=h:
            raise ValueError('Preflight requires the original never-integrated specimen')
        verify_model(b,e,Path(i).resolve().parent,window_s=(0,20) if 'C2_registration' in b else (0,10))
        print('COUPLED_RESISTIVE_PREFLIGHT_PASSED')
    elif a.readback_only:
        p,h=a.readback_only
        old=info(Path(p),h)
        raise SystemExit(process(record(old)['registration'],None,saved=old))
    else:
        p,h=a.registration
        if not a.matlab:
            parser.error('--matlab is required for the single cold simulation')
        raise SystemExit(process(info(Path(p),h),a.matlab.resolve(strict=True)))
