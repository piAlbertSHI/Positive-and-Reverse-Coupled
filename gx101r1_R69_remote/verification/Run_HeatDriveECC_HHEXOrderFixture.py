"""Run and audit a matched cold component test on HHEX inventory placement."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_CoupledCVBalance import convert
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import observed, peak, read_trace
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmC3 import ARM, WINDOW, registered_inputs
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, arm_packets, info, matlab_string, record, same_record, sha256, verify_protected,
)


RUNNER = 'Run_HeatDriveECC_HHEXOrderFixture'
MODEL = 'ecc_SMA_HHEX_order_fixture'
STEPS = [.001, .0005]
ARMS = [('Upstream', 1, True), ('Downstream', 1, False), ('Segmented', 4, True)]
V2 = 'ecc_sma_hhex_order_fixture_v2_valve_pair'
DRIVE_TICKS = 3500
PERIOD_TICKS = 5000
COUNT = 5


def enthalpy_temperature(tables, h, pressure):
    """Invert h(T,p) inside the actual table, with no extrapolation."""
    lo,hi = (np.full_like(h, v) for v in tables['u'].grid[0][[0,-1]])

    def property(T):
        u = tables['u']((T,pressure))
        return u+pressure/tables['rho']((T,pressure))

    if np.any(h < property(lo)) or np.any(h > property(hi)):
        raise ValueError('The observed high-flow effective enthalpy is outside the fixture table')
    for _ in range(52):
        mid=(lo+hi)*.5
        low=property(mid)<h
        lo,hi=np.where(low,mid,lo),np.where(low,hi,mid)
    T=(lo+hi)*.5
    if peak(property(T)-h)>1e-6:
        raise ValueError('Failed in-domain enthalpy inversion')
    return T


def checked_inputs(a):
    s=verified(a.registration,a.registration_sha256)
    matched_valve=s['schema']==V2
    if (s['schema'] not in ('ecc_sma_hhex_order_fixture_v1',V2) or s['steps_s']!=STEPS
            or [(r['name'],r['cells'],r['stock_upstream']) for r in s['arms']]!=(ARMS[:2] if matched_valve else ARMS)
            or s['periods']!=COUNT or s['period_s']!=5 or s['active_window_s']!=[0,3.5]
            or s['active_enthalpy_inversion_min_kg_s']!=.005 or s['observed_boundary_s']!=[25,30]
            or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Unregistered physical fixture intervention')
    re=s['C3_registration']
    req=argparse.Namespace(registration=REPO/re['repo_path'],registration_sha256=re['sha256'])
    c,old,x,*_=registered_inputs(req)
    p=s['C3_receipt'];r=verified(REPO/p['repo_path'],p['sha256'])
    if not r['rejected_diagnostic'] or r['restart_eligible'] or r['candidate_eventual_operating_point_written']:
        raise ValueError('Only the rejected C3 boundary observations, never a terminal state')
    root=Path(r['owned_run_root'])
    if root.resolve()!=Path(c['fresh_output_root']).resolve():
        raise ValueError('Wrong boundary source run')
    seal={str(root/k):d for k,d in r['key_sha256_relative_to_owned_run_root'].items()}
    verify_protected(seal);x['protected'].update(seal)
    e=verified(root/ARM/'execution.json',seal[str(root/ARM/'execution.json')])
    clock, data, _=arm_packets(e, root/ARM, *WINDOW)
    # Copy the exact passive conduction link on the compiled HHEX thermal network.
    row=next(z for z in x['design']['routes'] if z['tag']=='hhex_sma')
    hx=row['pipe_temperature_proxy_path'];parent=hx.rsplit('/',1)[0]
    sink=parent+'/HotSinkMass';link=parent+'/HotSinkSMAFluidLink'
    nets=[set(q) for q in wire_nets(record(x['e']['thermal_topology']))]
    if not any({hx+':H',link+':B'}<=n for n in nets) or not any({sink+':M',link+':A'}<=n for n in nets):
        raise ValueError('The nominated source link does not join the actual HHEX pipe and sink')
    if matched_valve:
        v=s['outlet_valve']
        tl=record(x['e']['topology'])
        nets=[set(q) for q in wire_nets(tl,**LIQUID_WIRE)]
        block=next(q for q in tl['blocks'] if q['block_path']==v['block_path'])
        if (v['original_time_s']!=26 or v['original_command']!='SMA_L_valve_command' or v['column_one_based']!=6
                or (v['inlet_port'],v['outlet_port'])!=('B','A')
                or block['source_file']!='fluids.thermal_liquid.valves.flow_coefficient_valve'
                or not any({hx+':B',v['block_path']+':B'}<=n for n in nets)):
            raise ValueError('The V6 fixture must use the original actual stage-3 return valve')
    meta=next(z for z in x['e']['control_volumes']['storage_blocks'] if z['block_path']==hx)
    return s,old,x,(clock,data),row,link,sink,meta


def forcing(s,x,clock,data,stock,sink):
    p=stock['block_path']
    get=lambda q,k,u:read_trace(data,q,k,u,clock)[5000:]
    mdot=get(p,'mdot_B','kg/s')
    Phi=get(p,'Phi_B','W')
    bath=get(sink,'T','K')
    p0=stock['p0_Pa']
    t=np.arange(PERIOD_TICKS+1)*.001
    fit=(np.arange(len(t))<=DRIVE_TICKS)&(mdot>=s['active_enthalpy_inversion_min_kg_s'])
    h=Phi[fit]/mdot[fit]
    T=enthalpy_temperature(x['table'],h,np.full_like(h,p0))
    q=np.maximum(mdot,0)
    q[(np.arange(len(t))>DRIVE_TICKS)]=0.
    q[0]=0.
    one=np.column_stack((q,np.interp(t,t[fit],T),bath))
    clock_s=np.arange(COUNT*PERIOD_TICKS+1)*.001
    y=one[np.arange(len(clock_s))%PERIOD_TICKS]
    return dict(time_s=clock_s,commands=y),dict(
        source_positive_flow_projected_kg=float(.001*q[1:].sum()),
        active_inversion_native_points=int(fit.sum()),inlet_temperature_range_K=[float(T.min()),float(T.max())],
        fixed_boundary_pressure_Pa=p0,source_effective_enthalpy_range_J_kg=[float(h.min()),float(h.max())],
        low_flow_enthalpy_from_nearest_supported_sample=True,rejected_full_state_imported=False)


def recovery_context(a,s,x):
    if s['schema']==V2:
        if a.recovery:
            raise ValueError('The physical valve pair has its own explicit predecessor')
        p=s['preceding']
        e,r,b=(record(p[k]) for k in ('execution','review','binding'))
        if (not e['collection_complete'] or e['registration_sha256']!=p['registration_sha256']
                or e['binding_sha256']!=p['binding']['sha256'] or not same_record(r['execution'],p['execution'])
                or r['matched_fixture_physics_pass']
                or not all(not q['arms'][1]['checks']['local_stock_and_pipe_ledgers'] for q in r['history'])):
            raise ValueError('Require the completed original matched fixture and its rejected downstream ledger')
        keep={q['path']:q['sha256'] for q in (p['execution'],p['binding'],p['review'],b['forcing'])}
        verify_protected(keep);x['protected'].update(keep)
        return Path(s['fresh_output_root']),b
    if not a.recovery:
        return Path(s['fresh_output_root']),None
    r=verified(a.recovery,a.recovery_sha256)
    e,b=record(r['not_integrated']),record(r['original_binding'])
    if (r['schema']!='ecc_sma_hhex_order_reservoir_port_recovery_v1'
            or r['original_registration_sha256']!=a.registration_sha256
            or e['registration_sha256']!=a.registration_sha256 or e['collection_complete'] or e['simulation_calls']!=0
            or e['binding_sha256']!=r['original_binding']['sha256'] or not r['reuse_original_forcing_bytes']
            or r['physics_or_gate_change']):
        raise ValueError('The original attempt was not an unintegrated fixture port error')
    p=(r['not_integrated'],r['original_binding'],r['original_log'],b['forcing'])
    keep={q['path']:q['sha256'] for q in p}
    verify_protected(keep);x['protected'].update(keep)
    return Path(r['fresh_output_root']),b


def make_binding(a,s,old,x,source,stock,link,sink,meta,root,original):
    z, forensics=forcing(s,x,*source,stock,sink)
    root.mkdir()
    if original:
        f=original['forcing']
        raw=loadmat(f['path'],simplify_cells=True,variable_names=['time_s','commands'])
        if any(raw[k].dtype!=z[k].dtype or not np.array_equal(raw[k].view(np.uint64),z[k].view(np.uint64)) for k in z):
            raise ValueError('The available original boundary forcing is not bitwise unchanged')
    else:
        path=root/'forcing.mat'
        with path.open('xb') as stream:
            savemat(stream,z,do_compression=True)
        f=info(path)
    row=dict(schema='ecc_sma_hhex_order_bound_inputs_v1',registration=info(a.registration,a.registration_sha256),
             design=old['design'],reference_model=info(Path(x['e']['model_path']),x['e']['model_sha256']),
             library=x['e']['sealed_component_library'],stock=stock,source_pipe=meta,source_link=link,
             forcing=f,forcing_scope=forensics)
    if s['schema']==V2:
        row['source_valve_command_sha256']=x['e']['commands'][s['outlet_valve']['original_command']]
        row['source_forcing_predecessor']=s['preceding']['binding']
    elif original:
        row['port_recovery']=info(a.recovery,a.recovery_sha256)
    path=root/'binding.json';write(path,row)
    return row,info(path)


def actual_rows(e):
    if [r['step_s'] for r in e['runs']]!=STEPS:
        raise ValueError('A fixed-step arm pair is missing')
    for r in e['runs']:
        root=Path(e['fixture_model']['path']).parent
        packet=observed(root,r['packet'])
        t=next(iter(packet.values()))['time_s']
        stop=int(round(COUNT*5/r['step_s']))
        expected=np.arange(stop+1)*r['step_s']
        for k,row in packet.items():
            clock=row['time_s']
            if not np.all(np.diff(clock)>0) or clock.shape!=expected.shape or peak(clock-expected)>16*np.spacing(25.):
                raise ValueError(f'Missing actual fixture time observations: {k}')
        yield r,t,packet


def topology_checks(ex,s):
    nets=[set(n) for n in wire_nets(record(ex['tl']),**LIQUID_WIRE)]
    therm=[set(n) for n in wire_nets(record(ex['thermal']))]
    resolved={}
    for z in s['arms']:
        p=MODEL+'/'+z['name']+'_'
        cells=[f'{p}Stock{i+1:02d}' for i in range(z['cells'])]
        chain=[(c+':B',c+':A') for c in cells]
        pipe=(p+'HHEX:A',p+'HHEX:B')
        chain=chain+[pipe] if z['stock_upstream'] else [pipe]+chain
        # Every source-flow, stock, pipe and passive observation has a measured physical net.
        wires=[(p+'Inlet:A',p+'Flow:A'),(p+'Flow:B',chain[0][0],p+'inlet_Sensor:A')]
        if s['schema']==V2:
            wires.extend([(chain[-1][1],p+'V6:B',p+'outlet_Sensor:A'),(p+'V6:A',p+'Outlet:A')])
        else:
            wires.append((chain[-1][1],p+'Outlet:A',p+'outlet_Sensor:A'))
        wires += [(a[1],b[0]) for a,b in zip(chain,chain[1:])]
        if not all(any(set(pair)<=n for n in nets) for pair in wires):
            raise ValueError('Mismatched fitted liquid route: '+z['name'])
        if not all(any(set(pair)<=n for n in therm) for pair in (
                (p+'Bath:B',p+'HeatLink:A'),(p+'HeatLink:B',p+'HHEX:H'))):
            raise ValueError('Wrong thermal path to the common prescribed bath')
        if any(any(q.startswith(p) for q in n) and any(not q.startswith(p) for q in n) for n in [*nets,*therm]):
            raise ValueError('Cross-coupled physical networks in the fixture')
        resolved[z['name']]=wires
    return resolved


def arm_review(d,t,packet,stock,meta,table,box,command):
    name=d['name'];prefix=MODEL+'/'+name+'_'
    n=d['cells'];hx=prefix+'HHEX'
    first,last=(prefix+'Stock01',hx) if d['stock_upstream'] else (hx,prefix+'Stock01')
    inlet,exit=(('B','B') if d['stock_upstream'] else ('A','A'))
    get=lambda p,k,u:read_trace(packet,p,k,u,t)
    inv=[];mass=[];energy=[];pressure=[];volume=[]
    for i in range(n):
        p=prefix+f'Stock{i+1:02d}'
        T,P,V,M,E=(get(p,k,u) for k,u in (('T_I','K'),('p_I','Pa'),('volume','m^3'),
                                                               ('stored_mass','kg'),('stored_energy','J')))
        off=V-stock['nominal_volume_m3']/n
        rule=peak(off-(stock['compliance_m3_Pa']/n)*(P-stock['p0_Pa']))
        Ecalc=M*table['u']((T,P))+stock['p0_Pa']*off+off**2/(2*stock['compliance_m3_Pa']/n)+(
            stock['auxiliary_capacity_J_K']*(T-stock['auxiliary_T_reference_K'])+stock['frozen_preload_datum_J'])/n
        mdot=get(p,'mdot_A','kg/s')+get(p,'mdot_B','kg/s')
        phi=get(p,'Phi_A','W')+get(p,'Phi_B','W')
        rec=ledger(t,M,E,mdot,phi+get(p,'Q_H','W'))
        rec.update(wall_law_max_abs_m3=rule,
                   EOS_mass_residual_kg=peak(M-table['rho']((T,P))*V),stored_energy_residual_J=peak(E-Ecalc))
        inv.append(rec);mass.append(M);energy.append(E);volume.append(V);pressure.append(P)
    mode=meta['model_modes'];p=meta['mask_parameters']
    if mode['dynamic_compressibility']!='false' or mode['inertia']!='false':
        raise ValueError('Not the sealed fixed-nominal-mass HHEX pipe')
    nc=[float(convert(float(mode['T_nominal']),mode['T_nominal_unit'],'K')),
        float(convert(float(mode['p_nominal']),mode['p_nominal_unit'],'Pa'))]
    mpipe=float(table['rho']([nc])[0])*float(p['area']['value'])*float(p['length']['value'])
    pipe_energy=mpipe*get(hx,'u_I','J/kg')
    q=get(hx,'Q_H','W')
    near=ledger(t,np.full_like(t,mpipe),pipe_energy,get(hx,'mdot_A','kg/s')+get(hx,'mdot_B','kg/s'),
                get(hx,'Phi_A','W')+get(hx,'Phi_B','W')+q)
    m=sum(mass)+mpipe;u=sum(energy)+pipe_energy
    signed_in=get(first,'mdot_'+inlet,'kg/s');signed_out=get(last,'mdot_'+exit,'kg/s')
    ph=get(first,'Phi_'+inlet,'W')+get(last,'Phi_'+exit,'W')+q
    closure=ledger(t,m,u,signed_in+signed_out,ph)
    drive_power=get(prefix+'Flow','power','W')
    flow_error=peak(get(prefix+'Flow','mdot_A','kg/s')-command[:,0])
    temp_error=peak(get(prefix+'Inlet','T_I','K')-command[:,1])
    p_in=get(prefix+'Observations','inlet_P_Pa','Pa');p_out=get(prefix+'Observations','outlet_P_Pa','Pa')
    T_out=get(prefix+'Observations','outlet_T_K','K')
    pressure=np.r_[*pressure,p_in,p_out,get(hx,'p_I','Pa')]
    lo,hi=box
    checks=dict(fixed_pressure_and_positive_volume=bool(pressure.min()>=lo and pressure.max()<=hi and np.min(volume)>0),
        local_stock_and_pipe_ledgers=all(z['mass_closure_pass'] and z['energy_closure_pass'] for z in [*inv,near]),
        stock_EOS_wall_and_energy_law=all(z['wall_law_max_abs_m3']<=1e-18 and z['EOS_mass_residual_kg']<=1e-15
            and z['stored_energy_residual_J']<=1e-8 for z in inv),
        full_open_boundary_balance=closure['mass_closure_pass'] and closure['energy_closure_pass'],
        inlet_forcing_measured=flow_error<=1e-10 and temp_error<=1e-6,
        no_injected_liquid_pump_power=peak(drive_power)<=1e-8)
    dt=t[1]-t[0];nperiod=round(5/dt);nflow=round(3.5/dt);tail=round(.5/dt)
    def describe(a,b):
        ix=slice(a+1,b+1)
        w=np.maximum(-signed_out[ix],0.)*np.diff(t[a:b+1])
        if w.sum()<=0:raise ValueError('No measured exit transport')
        return dict(mean_exit_K=float(w@T_out[ix]/w.sum()),mass_kg=float(w.sum()),
                    HHEX_liquid_heat_removed_J=float(-np.diff(t[a:b+1])@q[ix]))
    cycles=[]
    for k in range(COUNT):
        a,b=k*nperiod,(k+1)*nperiod;c=a+nflow
        cycles.append(dict(cycle=k+1,forced_span_s=t[[a,c]].tolist(),outlet=describe(a,c),
                           tail=describe(c-tail,c),stock_delta_J=float(sum(energy)[b]-sum(energy)[a])))
    return dict(name=name,checks=checks,pressure_Pa=[float(pressure.min()),float(pressure.max())],
        actual_flow_program_max_abs_error_kg_s=flow_error,actual_inlet_temperature_max_abs_error_K=temp_error,
        cold_mass_kg=float(m[0]),cold_expanded_energy_J=float(u[0]),cold_active_stock_volume_m3=float(sum(v[0] for v in volume)),
        individual_stock_ledgers=inv,HHEX_ledger=near,open_CV_ledger=closure,cycles=cycles)


def audit(a,s,x,stock,meta,root,digest_b):
    path=root/'fixture'/'execution.json'
    ex=verified(path,a.execution_sha256) if a.execution_sha256 else record(info(path))
    if (not ex['collection_complete'] or ex['binding_sha256']!=digest_b
            or ex['schema']!='ecc_sma_hhex_order_execution_v1' or ex['source_OP_loaded_or_saved']
            or ex['full_network_simulated'] or ex['production_recovery_allowed']
            or ex['simulation_calls']!=2 or sha256(Path(ex['fixture_model']['path']))!=ex['fixture_model']['sha256']):
        raise ValueError('Fixture did not complete its two registered independent cold integrations')
    if s['schema']==V2 and (not 0.<ex['V6_fixed_observed_opening']<=1. or
                           ex['V6_source_command_sha256']!=x['e']['commands'][s['outlet_valve']['original_command']]):
        raise ValueError('Missing original valve opening witness')
    check_producer(RUNNER+'.m',ex['execution_commit'],ex['producer_sha256'])
    binding=verified(root/'binding.json',digest_b)
    f=Path(binding['forcing']['path'])
    if (not same_record(ex['forcing'],binding['forcing']) or sha256(f)!=binding['forcing']['sha256']
            or binding['registration']['sha256']!=a.registration_sha256 or ex['registration_sha256']!=a.registration_sha256):
        raise ValueError('Forcing or registration mismatch')
    program=loadmat(f,simplify_cells=True,variable_names=['time_s','commands'])
    actual_nets=topology_checks(ex,s)
    out=[]
    for r,t,packet in actual_rows(ex):
        command=np.column_stack([np.interp(t,program['time_s'],v) for v in program['commands'].T])
        arms=[arm_review(z,t,packet,stock,meta,x['table'],x['design']['pressure_design']['original_pressure_box_Pa'],command)
              for z in s['arms']]
        m=np.array([z['cold_mass_kg'] for z in arms])
        en=np.array([z['cold_expanded_energy_J'] for z in arms])
        v=np.array([z['cold_active_stock_volume_m3'] for z in arms])
        out.append(dict(step_s=r['step_s'],sim_wall_s=r['sim_wall_s'],arms=arms,
            cold_mass_span_kg=float(np.ptp(m)),cold_energy_span_J=float(np.ptp(en)),cold_volume_span_m3=float(np.ptp(v)),
            equal_cold_charge_pass=bool(np.ptp(m)<=1e-10 and np.ptp(en)<=1e-5 and np.ptp(v)<=1e-12)))
    pass_=all(r['equal_cold_charge_pass'] and all(all(z['checks'].values()) for z in r['arms']) for r in out)
    effect={}
    for k,branch in enumerate(s['arms'][1:],1):
        name=branch['name']
        rows=[]
        for r in out:
            base,candidate=r['arms'][0]['cycles'],r['arms'][k]['cycles']
            rows.append(dict(step_s=r['step_s'],last_two=[{tag+'_cooling_K':base[i][tag]['mean_exit_K']-
                candidate[i][tag]['mean_exit_K'] for tag in ('outlet','tail')} for i in (-2,-1)]))
        tol=max(abs(rows[0]['last_two'][-1][key]-rows[1]['last_two'][-1][key])
                for key in ('outlet_cooling_K','tail_cooling_K'))
        effect[name]=dict(rows=rows,step_difference_K=tol,
            positive_late_outlet_and_tail_gain_both_steps=all(v>tol for r in rows for z in r['last_two'] for v in z.values()))
    verify_protected(x['protected'])
    path=root/'independent_order_readback.json'
    write(path,dict(schema='ecc_sma_hhex_order_readback_v1',registration=info(a.registration,a.registration_sha256),
        execution=info(root/'fixture'/'execution.json'),matched_fixture_physics_pass=pass_,history=out,
        actual_nets=actual_nets,comparison=effect,source_protection_pass=True,rejected_C3_only_boundary_used=True,
        full_cycle_eligible=False,production_recovery_allowed=False,Table4_eligible=False))
    print('FINAL_JSON='+json.dumps(info(path)|{'matched_fixture_physics_pass':pass_}))
    return 0 if pass_ else 2


def main(a):
    s,old,x,src,stock,link,sink,meta=checked_inputs(a)
    root,origine=recovery_context(a,s,x)
    if a.audit_only:
        return audit(a,s,x,stock,meta,root,sha256(root/'binding.json'))
    if a.preflight:
        _,f=forcing(s,x,*src,stock,sink)
        print('FORCING_PRECHECK '+json.dumps(f))
        return 0
    _,b=make_binding(a,s,old,x,src,stock,link,sink,meta,root,origine)
    args=(REPO,a.registration,a.registration_sha256,b['path'],b['sha256'],root/'fixture')
    action=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log=root/'matlab_stdout.log'
    with log.open('xb') as stream:
        code=subprocess.run([str(a.matlab),'-wait','-batch',action],cwd=root,
            stdout=stream,stderr=subprocess.STDOUT,check=False).returncode
    tail=[q for q in log.read_text(encoding='utf-8',errors='replace').splitlines() if q.startswith('FINAL_JSON=')]
    if code!=0 or len(tail)!=1:
        failure=root/'fixture'/'execution.json'
        print(json.dumps(dict(matlab_exit=code,logfile=info(log),
                              execution=info(failure) if failure.is_file() else None)))
        return 2
    final=json.loads(tail[0].split('=',1)[1])
    if not final['collection_complete'] or Path(final['path']).resolve()!=root.resolve()/'fixture'/'execution.json':
        raise ValueError('Unexpected MATLAB terminal evidence')
    a.execution_sha256=final['sha256']
    return audit(a,s,x,stock,meta,root,b['sha256'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registration',type=Path,required=True)
    p.add_argument('--registration-sha256',required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--preflight',action='store_true')
    mode.add_argument('--audit-only',action='store_true')
    p.add_argument('--execution-sha256')
    p.add_argument('--recovery',type=Path)
    p.add_argument('--recovery-sha256')
    a=p.parse_args()
    if bool(a.recovery)!=bool(a.recovery_sha256):
        p.error('Port recovery needs a verified plan and its exact digest')
    a.registration=a.registration.resolve(strict=True)
    raise SystemExit(main(a))
