"""Original C5 SMA fluid circuit and six moving valves, with measured wall powers."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess

import h5py
import numpy as np
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_CoupledCVBalance import native_value
from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Analyze_HeatDriveECC_HHEXFiniteBundle import fluid_transport
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_CompiledInventoryStates import decode_tags
from Audit_HeatDriveECC_RouteGeometryResult import route_paths
from Audit_HeatDriveECC_SMAConnectorSwitchBoundary import VALVE, work_partition
from Audit_HeatDriveECC_SMAControllerHeadroom import (
    COMMANDS, DT, PUMP, controller, original_control, read_blocks, resolve_scalar,
)
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import connected_nets, observed, read_trace
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMAConnectorAuthority import FREEZE, near, ref_in_repo
from Run_HeatDriveECC_SMAConnectorFriction import load_parent, span
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    MODEL, REPO, command_hash, info, matlab_string, record, same_record, sha256, verify_protected,
)


RUNNER='Run_HeatDriveECC_SMASelectorHandoff'
ARM_NAMES=('reference','split38')
STEPS=[.001,.0005]
GRADES=((1.,3.35,(1,3,5)),(6.,8.35,(2,4,6)))
COMMON={'SuctionCommon':('B','SMA_PumpOutletConnectingPipeVolume'),
        'DischargeCommon':('A','SMA_PumpInletConnectingPipeVolume')}
PI_WIRES={
    'SMAPressurePI_ErrorSum': ('SMAFlowTargetFromWorkspace','FlowSensor_SMA_stage13_loop_PS'),
    'SMAPressurePI_ErrorNormalizer': ('SMAPressurePI_ErrorSum',),
    'SMAPressurePI_ErrorLag': ('SMAPressurePI_ErrorNormalizer',),
    'SMAPressurePI_Kp': ('SMAPressurePI_ErrorLag',),
    'SMAPressurePI_Ki': ('SMAPressurePI_ErrorLag',),
    'SMAPressurePEnableProduct': ('SMAPressurePI_Kp','SMAPressureFeedbackEnableFromWorkspace'),
    'SMAPressurePI_Integrator': ('SMAPressurePI_Ki','SMAPressureFeedbackResetFromWorkspace'),
    'SMAPressurePI_BiasSum': ('SMAPressurePEnableProduct','SMAPressurePI_Integrator','SMAPressureBiasFromWorkspace'),
    'SMAPressurePI_Saturation': ('SMAPressurePI_BiasSum',),
    'SMAPressurePI_SimulinkPS': ('SMAPressurePI_Saturation',),
}


def split_branch(nets,end,other,branch):
    """Replace one face's original connection; leave all other peers connected."""
    n,=(g for g in nets if end in g)
    if other not in n or branch+':A' in set().union(*nets):
        raise ValueError('Unknown or duplicate split-connector cut')
    n.remove(end);n.add(branch+':A')
    nets.extend([{branch+':B',branch+'Loss:A'}, {branch+'Loss:B',end}])


def add_valve_meters(nets):
    for i in range(1,7):
        a=f'V{i}:A';meter=f'V{i}Meter'
        n,=(g for g in nets if a in g)
        n.remove(a);n.add(meter+':A');nets.append({a,meter+':B'})


def mapped_graph(topology,blocks):
    paths=set(route_paths(topology,[1,3,5])+route_paths(topology,[2,4,6])+[PUMP]);mapping={PUMP:'Pump'}
    for name,(_,old) in COMMON.items():mapping[f'{MODEL}/{old}']=name
    for path in sorted(paths-mapping.keys()):
        n=path.rsplit('/',1)[1]
        valve=re.fullmatch(r'SMA_(V[1-6])_.+',n)
        if valve:name=valve[1]
        elif re.fullmatch(r'HoldPipe_0[012][0-9]',n): name=n
        else:
            name={'HotPipe':'SHEXPipe','SMAHotPipe':'HHEXPipe','SMA_SHEX_RoutedInventory':'SHEXInventory',
                'SMA_HHEX_RoutedInventory':'HHEXInventory','FlowSensor_SMA_stage13_loop':'LoopFlow',
                'FlowSensor_SMA_stage1_route':'HotRouteFlow','FlowSensor_SMA_stage3_route':'ColdRouteFlow'}[n]
        mapping[path]=name
    if len(paths)!=37 or len(set(mapping.values()))!=37:
        raise ValueError('Expected the original 37 cores: 23 pipes, four stocks, six valves, three meters and one pump')
    component_by_path={r['block_path']:r for r in topology['blocks']}
    nets=[]
    for g in wire_nets(topology,**LIQUID_WIRE):
        rp=[s.rsplit(':',1) for s in g]
        if not any(p in paths for p,port in rp):continue
        for p,_ in rp:
            source=component_by_path[p]['source_file']
            if p not in paths and source and not ('sensors.pressure_temperature_sensor' in source or 'utilities' in source):
                raise ValueError('Dropping an extra physical port or stock: '+p)
        kept={mapping[p]+':'+port for p,port in rp if p in paths}
        if len(kept)<2:raise ValueError('The SMA slice has an open liquid face')
        nets.append(kept)
    if set().union(*nets)!={n+':'+f for n in mapping.values() for f in 'AB'}:
        raise ValueError('Unmapped or unexpected conserving component face')
    for path in paths:
        if blocks[path][1]['SourceFile']!=component_by_path[path]['source_file']:
            raise ValueError('Typed graph and executed SLX disagree on component class')
    return mapping,nets


def verified_commands(d,blocks,wires,defaults,ws,e,ticks,s,hand):
    pc,cmd=controller(blocks,wires,defaults,ws,e,ticks,s['read_only_matlab_mask_readback'])
    bindings=[row[1] for row in COMMANDS.values()]+[VALVE]
    data={};sids={n[len(MODEL)+1:]:row[0]['SID'] for n,row in blocks.items() if n.count('/')==1}
    def connection(dst,port,src,origin):
        if wires.get(sids[dst]+'#'+port)!=sids[src]+'#'+origin:
            raise ValueError('Changed original selector/flow observer binding')
    connection('SMA_Demux','in:1','SMAValveCommandFromWorkspace','out:1')
    connection('FlowSensor_SMA_stage13_loop_PS','lconn:1','FlowSensor_SMA_stage13_loop','rconn:2')
    if blocks[MODEL+'/SMAValveCommandFromWorkspace'][1]['VariableName']!=VALVE:
        raise ValueError('Changed original six-channel command binding')
    valve_names=[n[len(MODEL)+1:] for n in sorted(blocks) if n.startswith(MODEL+'/SMA_V')]
    for j,n in enumerate(valve_names,1):
        connection(f'SMAValveCmdPS{j}','in:1','SMA_Demux',f'out:{j}')
        connection(n,'lconn:2',f'SMAValveCmdPS{j}','rconn:1')
    for name in bindings:
        t=np.asarray(ws[name+'_time_s']).ravel();v=np.asarray(ws[name+'_values']);v=v.reshape((-1,len(t)))
        if (v.shape[0]!=(6 if name==VALVE else 1) or not np.isfinite(t).all() or not np.isfinite(v).all()
                or np.any(np.diff(t)<=0.) or command_hash(t,v)!=e['command_hashes'][name]):
            raise ValueError('Native command trace or channel order changed')
        a=max(0,np.searchsorted(t,ticks[0])-1);b=min(len(t),np.searchsorted(t,ticks[-1],side='right')+1)
        data[name+'_t']=t[a:b];data[name+'_y']=v[:,a:b].T
        if name==VALVE:
            if e['command_hashes'][name]!=hand['original_valve_signal_sha256']:
                raise ValueError('Sealed switch audit used a different six-column waveform')
            vv=np.column_stack([np.interp(ticks,t,x) for x in v]);zero=ticks[np.all(vv==0.,axis=1)]
            if not np.array_equal(zero,[x['zero_command_snapshot_abs_s'] for x in hand['switch_windows']]):
                raise ValueError('Changed all-zero switch ticks')
    if cmd['enable'][0]!=0. or cmd['reset'][0]!=1.:
        raise ValueError('Bench must start in the recorded PI reset window')
    return data,pc,cmd


def every_check(value):
    return all(every_check(v) for v in value.values()) if isinstance(value,dict) else bool(value)


def require_pressure_only_initial_disagreement(a):
    for run in (row for row in a['arms'] if row['arm']=='split38'):
        if not all(every_check(v) for k,v in run['checks'].items() if k!='finite_stocks_retained_initialized_and_heat_observed'):
            raise ValueError('Must diagnose anything besides the initial-energy disagreement before rerunning')
        failures=[s for s in run['stocks'] if not s['initial_state_matches_public_coordinates']]
        if not failures or any(s['kind']!='pipe' or abs(s['initial_minus_declared']['T_K'])>=1e-8
                or abs(s['initial_minus_declared']['mass_kg'])>=1e-13
                or abs(s['initial_minus_declared']['internal_energy_J']-
                       s['initial_minus_declared']['EOS_pressure_only_internal_energy_change_J'])>=1e-9 for s in failures):
            raise ValueError('Follow-up allowed only for the observed, pressure-predicted fixed-mass pipe U shift')


def matched_reference_contract(reuse):
    r=record(reuse['preceding_result']);a=record(reuse['preceding_readback']);e=record(r['execution'])
    if (r['passed'] or r['solver_exit']!=0 or not e['complete'] or e['sim_calls']!=4
            or not same_record(a['sealed_result'],reuse['preceding_result']) or not a['reference_reacquisition_pass']
            or not a['split_has_guarded_numerical_flow_margin'] or a['split_physical_including_initial_coordinates_pass']
            or a['switch_fixture_scope_pass']):
        raise ValueError('Require sealed initial-coordinate rejection and an actually accepted reference')
    require_pressure_only_initial_disagreement(a)
    return r,a,e


def prepare(reg):
    declared=record(reg);reuse=None;origin=0.;extra=[];projection=None
    if declared['schema'] in ('ecc_sma_native_selector_low_flow_followup_v1','ecc_sma_native_selector_conservative_init_v1'):
        follow=declared
        if declared['schema']=='ecc_sma_native_selector_conservative_init_v1':
            r2=record(declared['low_flow_result']);r2_read=record(r2['readback']);follow=record(r2['registration'])
            projection=declared['projection']
            if (r2['solver_exit']!=0 or r2['passed'] or follow['schema']!='ecc_sma_native_selector_low_flow_followup_v1'
                    or not r2_read['reference_reacquisition_pass'] or not r2_read['split_has_guarded_numerical_flow_margin']
                    or r2_read['split_physical_including_initial_coordinates_pass']
                    or r2_read['new_simulation_window_local_s']!=[.075,10.]
                    or projection!={'maximum_checks':3,'precheck_energy_limit_J':1e-8,'max_derived_temperature_change_K':1e-4}):
                raise ValueError('Use conservative EOS initialization only for the diagnosed low-flow pipe shift')
            require_pressure_only_initial_disagreement(r2_read)
            extra.extend([declared['low_flow_result'],r2['registration'],r2['readback']])
        p=ref_in_repo(follow['base_registration']);s=record(p);origin=follow['cycle_local_start_s']
        reuse={k:follow[k] for k in ('preceding_result','preceding_readback')}
        old_arm,_,_=matched_reference_contract(reuse)
        if (origin!=.075 or follow['absolute_start_s']!=40.075 or not same_record(p,old_arm['registration'])
                or declared['fresh_output_root']==s['fresh_output_root']):
            raise ValueError('Only the witnessed low-flow start is registered for the bounded new split arm')
        extra.extend([p,*reuse.values(),old_arm['execution'],old_arm['inputs'],old_arm['stdout']])
    else:s=declared
    hand=record(s['selector_witness']);legacy=record(s['stock_witness'])
    if (s['schema']!='ecc_sma_native_selector_handoff_registration_v1' or s['steps_s']!=STEPS
            or s['cycle_local_window_s']!=[0,10] or any(s[k] for k in ('checkpoint_allowed','warmup_allowed','retune_allowed'))
            or hand['native_sim_calls'] or not same_record(hand['admitted_stock_fixture'],s['stock_witness'])
            or not legacy['passed'] or record(legacy['readback'])['actual_selector_switchover_tested']):
        raise ValueError('Fixture must be the single admitted native-valve and stock comparison')
    old=record(hand['original_controller_read_only']);contract=record(old['registration']);prior=ref_in_repo(contract['prior_protocol'])
    c,d,q,_,fluid,table=load_parent(record(prior))
    source=record(contract['C5_result']);exr=source['cycle_matlab']['execution'];ex=record(exr)
    model=old['C5_model'];workspace=old['workspace'];frozen=info(REPO/'verification/c200_mainline_freeze_contract.json',FREEZE)
    f=record(frozen);components=[ref_in_repo(x)|{'package':x['package']} for x in s['components']]
    if (not same_record(hand['actual_C5_execution'],exr) or not same_record(model,info(Path(ex['model_path']),ex['model_sha256']))
            or not same_record(source['registration'],c.reg) or tuple(c.window)!=(40000,50000)):
        raise ValueError('Only the previously audited complete native C5 is the external authority')
    deps=c.x['protected']|{x['path']:x['sha256'] for x in (reg,s['selector_witness'],s['stock_witness'],legacy['readback'],
        hand['original_controller_read_only'],contract['C5_result'],exr,model,workspace,frozen,*components,*s['vendor'],*extra)}
    deps.update({str(REPO/f[k+'_relative_path']):f[k+'_sha256'] for k in ('result','checkpoint')})
    deps[str(REPO/'heatdrive_ecc_coupled_se21.slx')]=s['protected_worktree_model_sha256'];verify_protected(deps)
    blocks,wires,defaults=read_blocks(Path(model['path']));mapping,nets=mapped_graph(d['tl'],blocks)
    ticks=np.arange(c.window[0],c.window[1]+1)*DT;clock=d['time']
    if near(ticks-ticks[0]-clock)>1e-12 or len(ticks)!=10001:
        raise ValueError('Unexpected C5 trace clock')
    solver,=[p for p,(_,v) in blocks.items() if v.get('LocalSolverChoice')=='NE_BACKWARD_EULER_ADVANCER']
    rows=[];heats=[];T_history=[];start_index=round(origin/DT)
    with h5py.File(workspace['path'],'r') as ws:
        data,pi,cmd=verified_commands(d,blocks,wires,defaults,ws,ex,ticks,contract,hand)
        head,i,m,qa,baseline=original_control(d,q,pi,cmd)
        if origin and (abs(m[start_index])>1e-8 or abs(head[start_index]-1.)>1e-7 or cmd['reset'][start_index]!=1.
                or ticks[start_index]!=hand['switch_windows'][0]['zero_command_snapshot_abs_s']):
            raise ValueError('Do not choose custom tuning or project a loaded pressure into the new topology')
        scalars={n:float(np.asarray(v).item()) for n,v in ws.items() if re.fullmatch(r'[A-Za-z]\w*',n)
                 and isinstance(v,h5py.Dataset) and v.attrs.get('MATLAB_class')==b'double' and v.size==1
                 and v.dtype.kind in 'fiu' and np.isfinite(np.asarray(v).item())}
        for path,name in sorted(mapping.items(),key=lambda x:x[1]):
            v=blocks[path][1];kind='other'
            if v['SourceFile']=='foundation.thermal_liquid.elements.pipe':kind='pipe'
            elif v['SourceFile']=='ecc_sma_routed.routed_inventory':kind='routed'
            elif name in COMMON:kind='common'
            row=dict(old_path=path,name=name,source_file=v['SourceFile'],kind=kind,heat_column=0,p0_Pa=0.,T0_K=0.,M0_kg=0.,U0_J=0.,nominal_mass_kg=0.)
            if kind!='other':
                get=lambda k,u:native_value(d,path,k,u)
                T,P,Q=(get(k,u) for k,u in (('T_I','K'),('p_I','Pa'),('Q_H','W')))
                if kind=='common' and near(Q)>1e-12:
                    raise ValueError('Equal-charge split assumes the observed adiabatic connector')
                row.update(T0_K=float(T[start_index]),p0_Pa=float(P[start_index]));T_history.append(T[start_index:])
                if kind=='pipe':
                    if (v['dynamic_compressibility'],v['inertia'],v['p_nominal_unit'],v['T_nominal_unit'])!=('false','false','MPa','K'):
                        raise ValueError('Require original fixed mass and original inertia mode')
                    A,L,p0,T0=(resolve_scalar(v[k],ws) for k in ('area','length','p_nominal','T_nominal'))
                    M=float(A*L*table['rho']((T0,p0*1e6)));U=M*float(get('u_I','J/kg')[start_index])
                    row['nominal_mass_kg']=M
                else:
                    M,U=(float(get(k,u)[start_index]) for k,u in (('stored_mass','kg'),('stored_energy','J')))
                row.update(M0_kg=M,U0_J=U);heats.append(Q[start_index:]);row['heat_column']=len(heats)
            rows.append(row)
    if len(heats)!=27 or [x['kind'] for x in rows].count('pipe')!=23:
        raise ValueError('External heating and mass/energy inventories must cover original SMA only')
    if near(head-q['p'][:,1]+q['p'][:,0])>1e-5 or abs(baseline['discharge_volumetric_hydraulic_signed_J']-
            hand['original_pump_work_partition']['signed_total_J'])>1e-9:
        raise ValueError('Measured original pump pressure/work authority changed')
    base=[set(n) for n in nets];split=[set(n) for n in nets]
    cuts=(('V1:B','DischargeCommon:A','DischargeHot'),('V2:B','DischargeCommon:A','DischargeCold'),
           ('V3:A','HotRouteFlow:B','SuctionHot'),('V4:A','ColdRouteFlow:B','SuctionCold'))
    for end,peer,name in cuts:split_branch(split,end,peer,name)
    def network(nets):
        add_valve_meters(nets)
        return [dict(key=f'P{j+1:02d}',ports=sorted(g)) for j,g in enumerate(sorted(nets,key=lambda x:sorted(x)))]
    ref,wide=(network(x) for x in (base,split))
    geometry=s['split38'];vol=d['options']['branch']['sma_pump_manifold_volume_m3'];area=np.pi*geometry['diameter_m']**2/4
    if (geometry['diameter_m'],geometry['roughness_m'],geometry['K_total'],geometry['common_fraction'])!=(.0038,15e-6,1.,.5):
        raise ValueError('No change to the selected diameter/roughness/charge/loss budget')
    pi_blocks=sorted(set(PI_WIRES)|{n for srcs in PI_WIRES.values() for n in srcs})
    b=dict(registration=reg,source_model=model,settings_source=MODEL+'/SMA_ThermalLiquidSettings',solver_source=solver,
           components=components,installed=s['vendor'],scalars=scalars,fluid_params=fluid,protected_freeze=frozen,
           stop_abs_s=float(ticks[-1]),start_abs_s=float(ticks[start_index]),steps_s=STEPS,blocks=rows,
           clock_start_s=origin,active_arms=['split38'] if reuse else list(ARM_NAMES),matched_reference=reuse,
           projection=projection,
           route_nets=dict(reference=ref,split38=wide),branches=[x[2] for x in cuts],
           controls=pi_blocks,pi_wires=[dict(dest=n,origins=list(src)) for n,src in PI_WIRES.items()],
           split=dict(geometry,volume_per_side_m3=vol,length_per_side_m=vol/area,area_m2=area),
           controller=asdict(pi),pressure_domain_Pa=old['stages'][0]['pressure_domain_Pa'],acceptance=s['acceptance'],
           old_pump_work_J=baseline['discharge_volumetric_hydraulic_signed_J'],registered_switches=[x['original_cycle_local_s'] for x in hand['switch_windows']],
           flow_bands_kg_s=[x['flow_min_max_kg_s'] for x in old['stages']])
    data.update(absolute_s=ticks[start_index:],original_flow_kg_s=m[start_index:],original_pressure_Pa=q['p'][start_index:],
                original_head_Pa=head[start_index:],original_integrator_Pa=i[start_index:],
                original_stock_T_K=np.column_stack(T_history),heat_W=np.column_stack(heats),original_controls=np.column_stack(
                    [cmd[k][start_index:] for k in ('target','bias','enable','reset')]))
    if projection:
        tg,pg=table['u'].grid
        data.update(init_T_grid_K=tg,init_p_grid_Pa=pg,init_u_grid_J_kg=table['u'].values)
    return b,data,table,deps


def arm_inventory(b,arm):
    rows=[x for x in b['blocks'] if x['kind']!='other'];wide=arm=='split38'
    stocks=[]
    for r in rows:
        if r['kind']!='common' or not wide:stocks.append(r);continue
        head=r['name'].removesuffix('Common')
        for n,f in ((r['name'],.5),(head+'Hot',.25),(head+'Cold',.25)):
            stocks.append(r|dict(name=n,M0_kg=r['M0_kg']*f,U0_J=r['U0_J']*f))
    return stocks


def verify_graph(b,arm,model,topo):
    p=model+'/';expected=[{p+n for n in row['ports']} for row in b['route_nets'][arm]]
    core={x for g in expected for x in g}
    actual=[g&core for g in connected_nets(topo) if g&core]
    if {frozenset(g) for g in actual}!={frozenset(g) for g in expected}:
        raise ValueError('Built native SMA network has an open face, added crossover or disconnected valve')
    block_rows={x['block_path'].removeprefix(p):x for x in topo['blocks']}
    current={k:x['source_file'] for k,x in block_rows.items()}
    admitted={x.split(':')[0] for net in b['route_nets'][arm] for x in net['ports']}
    for k,source in current.items():
        if k in admitted or k in ('Fluid','Solver'):continue
        if k=='Solver/port' and source=='' and block_rows[k]['block_type']=='PMIOPort':continue
        if not re.fullmatch(r'P\d+Probe',k) or source!='foundation.thermal_liquid.sensors.pressure_temperature_sensor':
            raise ValueError('Unexpected extra physical liquid component: '+k)
    for row in b['blocks']:
        expected_source=row['source_file']
        if row['kind']=='common' and arm=='split38':expected_source='ecc_inventory.conservative_chamber'
        if current.get(row['name'])!=expected_source:
            raise ValueError('Science component class changed: '+row['name'])
    for name in b['branches'] if arm=='split38' else ():
        if (current.get(name)!='ecc_inventory.conservative_chamber' or
                current.get(name+'Loss')!='fluids.thermal_liquid.pipes_fittings.local_resistance'):
            raise ValueError('Missing finite branch or native fitting')


def score_flow(t,flow,bands):
    rows=[]
    for (a,z,_),band in zip(GRADES,bands,strict=True):
        mask=(t>=a-1e-12)&(t<=z+1e-12);m=flow[mask];margin=np.minimum(m-band[0],band[1]-m)
        if not len(m):raise ValueError('No complete predeclared flow gate')
        failed=float(max(0.,-margin.min()))
        rows.append(dict(window_s=[a,z],samples=int(mask.sum()),flow_range_kg_s=span(m),flow_start_kg_s=float(m[0]),
                    raw_margin_kg_s=float(margin.min()),out_of_band_count=int((margin<0.).sum()),peak_excursion_kg_s=failed))
    return rows


def eos_initial_temperature(u_table,p,specific_u):
    temp,_=u_table.grid;curve=u_table((temp,np.full_like(temp,p)))
    if np.any(np.diff(curve)<=0.) or not curve[0]<=specific_u<=curve[-1]:
        raise ValueError('Fixed-mass pipe initialization would extrapolate outside the original EOS')
    return float(np.interp(specific_u,curve,temp))


def review_arm(pkt,b,data,meta,ref_model,u_table):
    step=meta['step_s'];arm=meta['arm'];model=ref_model;wide=arm=='split38';p=model+'/'
    origin=b.get('clock_start_s',0.);relative=np.arange(round((10-origin)/step)+1)*step
    t=b['start_abs_s']+relative;clock=origin+relative
    suffix=lambda key:read_trace(pkt,model,key,'model-signal',t)
    read=lambda blk,key,unit:read_trace(pkt,p+blk,key,unit,t)
    u=lambda key:suffix(key)[:,0]
    pressures={wire['key']:u(wire['key']) for wire in b['route_nets'][arm]}
    ports={port:pressures[w['key']] for w in b['route_nets'][arm] for port in w['ports']}
    bounds=b['pressure_domain_Pa'];p_min,p_max=span(list(pressures.values()))
    if not pressures or not np.isfinite([p_min,p_max]).all():raise ValueError('No calibrated wire pressures')
    mass=read('Pump','mdot_B','kg/s');qA=read('Pump','q_A','m^3/s');power=read('Pump','power','W')
    h=-1e6*u('PressureCommand_MPa');flow=-u('LoopFlow_kg_s');state=-1e6*u('PI_MPa');feedback=u('Enable')
    original_matrix=data['original_controls'];enable_expected=original_matrix[:,2]
    valve=suffix('ValveCommands');raw_v=np.column_stack([np.interp(t,data[VALVE+'_t'],x) for x in data[VALVE+'_y'].T]);nz=np.count_nonzero(raw_v>1e-10,axis=1)
    base_num=np.arange(len(t))[::round(DT/step)]
    commands=dict(absolute_clock_valves=near(valve-raw_v)<1e-8,unchanged_enable_and_reset_native_ticks=
        near(feedback[base_num]-enable_expected)<1e-12 and near(u('Reset')[base_num]-original_matrix[:,3])<1e-12,
        exact_bias_and_target_native_ticks=near(-1e6*u('Bias_MPa')[base_num]-original_matrix[:,1])<1e-6 and
        near(u('Target')[base_num]-original_matrix[:,0])<1e-11)
    act=dict(native_pump_fluid_is_unpowered=near(power)<1e-8 and near(read('Pump','Phi_A','W')+read('Pump','Phi_B','W'))<1e-7,
        actual_head_and_signed_sensor=near(h-(ports['Pump:A']-ports['Pump:B']))<1e-4 and near(flow-mass)<1e-11
            and near(read('Pump','mdot_A','kg/s')+mass)<1e-15,
        recorded_pi_reset_active=near(state[feedback<.5])<1e-7,
        recorded_pi_algebra=near(h-np.clip(-1e6*u('Bias_MPa')+b['controller']['kp']*u('Lag')*feedback+state,
                                  b['controller']['head_min_Pa'],b['controller']['head_max_Pa']))<1e-6,
        original_authority=bool(np.min(h)>=b['controller']['head_min_Pa']-1e-6 and np.max(h)<=b['controller']['head_max_Pa']+1e-6))
    valve_flow=np.column_stack([u(f'V{k}Flow') for k in range(1,7)])
    passive=max(near(np.minimum(0.,(ports[f'V{k}:A']-ports[f'V{k}:B'])*valve_flow[:,k-1])) for k in range(1,7))
    energies=[];masses=[];heat=[];stock_audit=[];gate_closure=[];network_checks=[];scope_T=[]
    by_tag={(x['block'],x['variable_name']):decode_tags(x) for x in meta['tags']}
    for r in arm_inventory(b,arm):
        role=r['name'];get=lambda n,k:read(role,n,k)
        T,P,Q=(get(k,u) for k,u in (('T_I','K'),('p_I','Pa'),('Q_H','W')))
        md=get('mdot_A','kg/s')+get('mdot_B','kg/s');phi=get('Phi_A','W')+get('Phi_B','W')
        if r['kind']=='pipe':
            M=np.full_like(T,r['nominal_mass_kg']);U=M*get('u_I','J/kg');coat=[]
        else:
            M=get('stored_mass','kg');U=get('stored_energy','J')
            opts=['stored_mass','stored_energy'] if r['kind']=='common' else ['mass_offset','energy_offset']
            coat=[by_tag[(role,k)] for k in opts]
        expected=np.interp(t,data['absolute_s'],data['heat_W'][:,r['heat_column']-1]);heat_err=near(Q-expected)
        L=ledger(clock,M,U,md,phi+Q);good=L['mass_closure_pass'] and L['energy_closure_pass']
        policy='literal_public_M_U_T';expected_T=r['T0_K'];ok_thermal_shift=True
        if wide and r['kind']=='pipe' and b.get('projection'):
            policy='matched_public_M_U_and_EOS_temperature_at_actual_pressure'
            expected_T=eos_initial_temperature(u_table,P[0],r['U0_J']/r['nominal_mass_kg'])
            ok_thermal_shift=bool(abs(T[0]-r['T0_K'])<=b['projection']['max_derived_temperature_change_K'])
        initial=bool(abs(M[0]-r['M0_kg'])<1e-13 and abs(U[0]-r['U0_J'])<1e-7 and abs(T[0]-expected_T)<1e-8 and ok_thermal_shift)
        if r['kind']=='common':initial=initial and bool(abs(P[0]-r['p0_Pa'])<1e-3)
        active_tags=all(x['isDifferential'] and x['isRetained'] for x in coat)
        gate_closure.append(good);network_checks.append(initial and heat_err<1e-6 and active_tags)
        delta=dict(mass_kg=float(M[0]-r['M0_kg']),internal_energy_J=float(U[0]-r['U0_J']),
                   T_K=float(T[0]-r['T0_K']),loaded_pressure_Pa=float(P[0]-r['p0_Pa']))
        if r['kind']=='pipe':
            delta['EOS_pressure_only_internal_energy_change_J']=float(M[0]*(u_table((r['T0_K'],P[0]))-u_table((r['T0_K'],r['p0_Pa']))))
        stock_audit.append(dict(name=role,kind=r['kind'],initial_state_matches_public_coordinates=initial,ledger=L,
            initial_minus_declared=delta,initial_basis=policy,initial_temperature_minus_expected_K=float(T[0]-expected_T),
            compiled_stock_tags=coat,native_thermal_source_error_W=heat_err,
            temperature_K=span(T),pressure_Pa=span(P)))
        energies.append(U);masses.append(M);heat.append(Q);scope_T.append(T)
    closure=ledger(clock,sum(masses),sum(energies),np.zeros_like(T),sum(heat)+power)
    switch=[]
    for x in b['registered_switches']:
        j=round((x-origin)/step);n=round(.005/step)
        ix=slice(max(0,j-n),min(len(t),j+n+1))
        switch.append(dict(center_s=x,min_max_all_absolute_pressure_Pa=span([v[ix] for v in pressures.values()]),
            center_pressure_Pa=[ports[f'Pump:{a}'][j].item() for a in 'BA'],center_pump_flow_kg_s=float(flow[j]),
            center_valve_flows_kg_s=valve_flow[j].tolist(),physical_samples=(ix.stop-ix.start)))
    baseline_errors={}
    if not wide:
        ij=np.concatenate([np.flatnonzero((clock>=a-1e-12)&(clock<=z+1e-12)) for a,z,_ in GRADES])
        p_ref=np.column_stack([np.interp(t,data['absolute_s'],v) for v in data['original_pressure_Pa'].T])
        pressure_now=np.column_stack([ports['Pump:'+f] for f in 'BA'])
        T_ref=np.column_stack([np.interp(t,data['absolute_s'],v) for v in data['original_stock_T_K'].T])
        baseline_errors=dict(flow_gate_max_kg_s=near((flow-np.interp(t,data['absolute_s'],data['original_flow_kg_s']))[ij]),
            pressure_gate_max_Pa=near((pressure_now-p_ref)[ij]),stock_T_gate_max_K=near((np.column_stack(scope_T)-T_ref)[ij]))
    fits=[dict(name=x,pressure_drop_abs_Pa=span(abs(ports[x+':A']-ports[x+':B'])))
          for x in (k+'Loss' for k in b['branches'])] if wide else []
    physical=dict(commands=dict(commands),pressure_domain_all_ports=bool(bounds[0]<=p_min<=p_max<=bounds[1]),pump=dict(act),
        finite_stocks_retained_initialized_and_heat_observed=all(network_checks),passive_native_valves=passive<1e-6,
        local_MU_and_whole_liquid_first_law=all(gate_closure) and closure['mass_closure_pass'] and closure['energy_closure_pass'])
    g=score_flow(clock,flow,b['flow_bands_kg_s']);work=work_partition(clock,h,qA,flow,feedback,nz,step_s=step,start_s=origin)
    return dict(arm=arm,grid_s=step,checks=physical,valve_passivity_error_Pa_kg_s=passive,all_face_absolute_pressure_Pa=[p_min,p_max],
        switch=switch,fittings=fits,settled_flow=g,ref_difference=baseline_errors,stocks=stock_audit,global_ledger=closure,
        pump_work=work,peak_head_Pa=float(h.max()),bench_only=True),flow


def decide(b,rows,series):
    if len(rows)!=4 or {(r['arm'],r['grid_s']) for r in rows}!={(a,s) for a in ARM_NAMES for s in STEPS}:
        raise ValueError('Need both actual arm/step contrasts')
    by={(r['arm'],r['grid_s']):r for r in rows};reference=[by['reference',step] for step in STEPS]
    def physical(r):return every_check(r['checks'])
    limits=b['acceptance']['ref_difference_limits']
    base=all(physical(r) and all(r['ref_difference'][k]<=v for k,v in limits.items()) and
             all(g['out_of_band_count']==0 for g in r['settled_flow']) for r in reference)
    allowance=max(r['ref_difference']['flow_gate_max_kg_s'] for r in reference);result=[]
    wide=[by['split38',step] for step in STEPS];c,f=(series['split38',step] for step in STEPS)
    for j,(a,z,_) in enumerate(GRADES):
        start=b.get('clock_start_s',0.)
        lo,hi=round((a-start)/DT),round((z-start)/DT);refinement=near((f[::2]-c)[lo:hi+1]);margin=min(r['settled_flow'][j]['raw_margin_kg_s'] for r in wide)
        result.append(dict(window=[a,z],reference_allowance_kg_s=allowance,refinement_difference_kg_s=refinement,
                           margin_after_allowances_kg_s=margin-allowance-refinement,passed=bool(margin>allowance+refinement)))
    margin_pass=all(x['passed'] for x in result);split_physical=all(map(physical,wide))
    return dict(reference_reacquisition_pass=base,split_has_guarded_numerical_flow_margin=margin_pass,
                split_physical_including_initial_coordinates_pass=split_physical,
                switch_fixture_scope_pass=base and split_physical and margin_pass,margin=result,
                switch_pass_does_not_authorize_warmup=True)


def audit(root,e,b,d):
    arms=b.get('active_arms',list(ARM_NAMES));origin=b.get('clock_start_s',0.)
    expected={(a,s) for a in arms for s in STEPS}
    if (not e['complete'] or e['sim_calls']!=len(expected) or e['used_operating_point'] or e['source_model_integrated']
            or len(e['packets'])!=len(expected) or {(r['arm'],r['step_s']) for r in e['packets']}!=expected
            or {r['arm'] for r in e['models']}!=set(arms)):
        raise ValueError('A bounded arm pair did not finish; do not upgrade partial evidence')
    check_producer(RUNNER+'.m',e['producer_commit'],e['producer_sha256'])
    proj=b.get('projection');init=e.get('initialization')
    if proj and (not init or not init['converged'] or not 1<=len(init['probes'])<=proj['maximum_checks']
                 or init['maximum_preintegration_pipe_U_error_J']>=proj['precheck_energy_limit_J']):
        raise ValueError('No witnessed conservative native initialization before the two new runs')
    states=[];flow={};names={};u_table=fluid_transport(b['fluid_params'])['u']
    for q in e['models']:
        for r in (q['model'],q['topology']):
            if Path(r['path']).resolve().parent!=root or sha256(Path(r['path']))!=r['sha256']:
                raise ValueError('Executed arm diagram or topology changed')
        verify_graph(b,q['arm'],q['name'],record(q['topology']));names[q['arm']]=q['name']
    for q in e['packets']:
        pkt=observed(root,q)
        if any(len(v['time_s'])!=round((10-origin)/q['step_s'])+1 for v in pkt.values()):
            raise ValueError('Partial or irregular native packet')
        r,m=review_arm(pkt,b,d,q,names[q['arm']],u_table);states.append(dict(r,solver_wall_s=q['wall_s']));flow[q['arm'],q['step_s']]=m
    if b.get('matched_reference'):
        reuse=b['matched_reference'];_,old,native=matched_reference_contract(reuse)
        folder=Path(reuse['preceding_result']['path']).parent
        name,=[w['name'] for w in native['models'] if w['arm']=='reference']
        for q in (w for w in native['packets'] if w['arm']=='reference'):
            step=q['step_s'];t=40+np.arange(round(10/step)+1)*step;pack=observed(folder,q);j=round(origin/step)
            p=-1e6*read_trace(pack,name,'PressureCommand_MPa','model-signal',t)[:,0]
            qa=read_trace(pack,name+'/Pump','q_A','m^3/s',t)
            previous,=[w for w in old['arms'] if w['arm']=='reference' and w['grid_s']==step]
            work=right_integral(t[j:],(-p*qa)[j:])
            states.append(dict(previous,reused_reference=True,matched_reference_work_window_s=[origin,10.],
                               matched_reference_work_J=work,reference_packet_sha256=q['sha256']))
    return dict(schema='ecc_sma_selector_handoff_readback_v1',arms=states,**decide(b,states,flow),
                actual_C5_wall_heat_replay=True,closed_liquid_without_pressure_reservoir=True,
                new_simulation_window_local_s=[origin,10.],reused_reference=bool(b.get('matched_reference')),
                initial_pipe_energy_projection=init,
                hardware_pump_or_packaging_approved=False,coupled_state_qualified=False,production_recovery_allowed=False,table4_eligible=False)


def read_back(result,out):
    x=record(result);root=Path(result['path']).parent;e=record(x['execution']);b=record(x['inputs'])
    if out.exists() or x['solver_exit']!=0 or e['inputs_sha256']!=x['inputs']['sha256'] or not same_record(b['registration'],x['registration']):
        raise ValueError('Only an already completed signed execution can be re-read')
    for k,n in (('execution','execution.json'),('inputs','inputs.json'),('stdout','matlab_stdout.log')):
        if not same_record(x[k],info(root/n)):raise ValueError('Incomplete sealed execution '+k)
    terminal,=(json.loads(s.split('=',1)[1]) for s in (root/'matlab_stdout.log').read_text(
        encoding='utf-8',errors='replace').splitlines() if s.startswith('FINAL_JSON='))
    if not same_record(terminal,x['execution']) or not same_record(b['tape'],info(root/'fixture_tape.mat')):
        raise ValueError('Changed witnessed case tape or actual terminal record')
    freeze=record(b['protected_freeze']);verify_protected({str(REPO/freeze[k+'_relative_path']):freeze[k+'_sha256'] for k in ('result','checkpoint')})
    p=commit();check_producer(Path(__file__).name,p,sha256(Path(__file__)))
    d=loadmat(root/'fixture_tape.mat',simplify_cells=True);a=audit(root,e,b,d)
    write(out,dict(a,sealed_result=result,readonly_producer=p,no_additional_simulations=True))
    print('FINAL_JSON='+json.dumps(info(out)|{'passed':a['switch_fixture_scope_pass'],'native_sim_calls':0}),flush=True)
    return 0 if a['switch_fixture_scope_pass'] else 2


def launch(a):
    reg=info(a.registration,a.sha256);producer=commit();check_producer(Path(__file__).name,producer,sha256(Path(__file__)))
    b,data,_,deps=prepare(reg);root=Path(record(reg)['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_native_selector_'):
        raise ValueError('Run requires a fresh owned directory, not a complete model')
    root.mkdir(exist_ok=False);tp=root/'fixture_tape.mat';savemat(tp,data,do_compression=True,oned_as='column');b['tape']=info(tp)
    p=root/'inputs.json';write(p,b);source=info(p);log=root/'matlab_stdout.log'
    args=','.join(map(matlab_string,(REPO,p,source['sha256'])));body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
    with log.open('xb') as out:
        rc=subprocess.run([str(a.matlab.resolve(strict=True)),'-wait','-batch',body],cwd=root,stdout=out,stderr=subprocess.STDOUT).returncode
    x=dict(registration=reg,inputs=source,stdout=info(log),solver_exit=rc,passed=False,restart_eligible=False)
    try:
        x['execution']=info(root/'execution.json');e=record(x['execution'])
        if rc or e['inputs_sha256']!=source['sha256'] or e['producer_commit']!=producer:
            raise ValueError(e['failure'] or 'Native selector fixture never completed')
        terminal,=(json.loads(s.split('=',1)[1]) for s in log.read_text(encoding='utf-8',errors='replace').splitlines() if s.startswith('FINAL_JSON='))
        if not same_record(terminal,x['execution']):raise ValueError('Wrong native terminal witness')
        proof=audit(root,e,b,data);dst=root/'independent_switch_readback.json';write(dst,proof)
        x.update(passed=bool(proof['switch_fixture_scope_pass']),readback=info(dst))
    except Exception as error:x['failure']=str(error)
    verify_protected(deps)
    if not x['passed']:write(root/'REJECTED_DO_NOT_RESUME.json',x)
    p=root/'result.json';write(p,x);print('FINAL_JSON='+json.dumps(info(p)|{'passed':x['passed'],'solver_exit':rc}),flush=True)
    return 0 if x['passed'] else 2


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('registration',type=Path);p.add_argument('sha256')
    mode=p.add_mutually_exclusive_group(required=True);mode.add_argument('--matlab',type=Path);mode.add_argument('--audit-into',type=Path)
    a=p.parse_args()
    raise SystemExit(read_back(info(a.registration,a.sha256),a.audit_into) if a.audit_into else launch(a))
