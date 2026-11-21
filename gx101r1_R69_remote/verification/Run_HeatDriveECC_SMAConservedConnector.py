"""Open, reversing two-port test of direct stock integration with the original EOS."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np
from scipy.interpolate import RegularGridInterpolator, interp1d
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_HHEXFiniteBundle import fluid_transport
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_CompiledInventoryStates import decode_tags
from Audit_HeatDriveECC_SMAControllerHeadroom import wall_loss
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import connected_nets, observed, read_trace
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMAConnectorAuthority import FREEZE, near, ref_in_repo
from Run_HeatDriveECC_SMAConnectorFriction import span
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, info, matlab_string, record, same_record, sha256, verify_protected,
)


MODEL='se21_sma_conserved_connector'
RUNNER='Run_HeatDriveECC_SMAConservedConnector'
PARTS=('Main','Run','Blind')
STEPS=[.001,.0005]
STOP=3.2


def fixed_density_slope_bounds(rho,u,T,p):
    # Bound the bilinear Jacobian per cell, including both sides of every knot.
    def edges(s):
        dT=np.diff(s,axis=0)/np.diff(T)[:,None]
        dp=np.diff(s,axis=1)/np.diff(p)[None,:]
        return np.stack([dT[:,:-1],dT[:,1:]]), np.stack([dp[:-1,:],dp[1:,:]])
    drT,drp=edges(rho);duT,dup=edges(u)
    if np.min(drp)<=0.:
        raise ValueError('Density must strictly increase with pressure in every cell')
    cross=-(drT[:,None,None]*dup[None,:,None])/drp[None,None,:]
    return [float(np.min(duT.min(axis=0)+cross.min(axis=(0,1,2)))),
            float(np.max(duT.max(axis=0)+cross.max(axis=(0,1,2))))]


def eos_basis(table):
    r,u=table['rho'].values,table['u'].values
    T,p=table['rho'].grid
    factor=r[0,:]/r[0,0]
    separability=near(r-r[:,0,None]*factor[None,:])
    if (not np.isfinite(r).all() or not np.isfinite(u).all() or np.any(r<=0.)
            or separability>5e-12 or np.any(np.diff(factor)<=0.) or np.any(np.diff(u[:,0])<=0.)):
        raise ValueError('Do not invert a different or nonseparable liquid EOS as if it were this one')
    slopes=fixed_density_slope_bounds(r,u,T,p)
    if not 2400.<slopes[0]<=slopes[1]<4900.:
        raise ValueError('Iso-density energy curve not in the verified positive slope envelope')
    return dict(temperature_grid=T,pressure_grid=p,density_at_first_pressure=r[:,0],
                pressure_density_factor=factor,internal_energy_table=u), dict(
                maximum_density_separability_error_kg_m3=separability,iso_density_energy_slope_J_kg_K=slopes)


def invert(b,rho,u):
    """The declared SSC secant expressions, independent of the forward audit."""
    t,p=b['temperature_grid'],b['pressure_grid']
    lookup=lambda x,y:interp1d(x,y,assume_sorted=True,fill_value='extrapolate')
    r=lookup(t,b['density_at_first_pressure'])
    pp=lookup(b['pressure_density_factor'],p)
    uu=RegularGridInterpolator((t,p),b['internal_energy_table'],bounds_error=False,fill_value=None)
    pressure=lambda x:pp(rho/r(x))
    residual=lambda x:uu((x,pressure(x)))-u
    T=lookup(b['internal_energy_table'][:,0],t)(u)
    previous=T+.05
    e,prev=residual(T),residual(previous)
    for _ in range(4):
        d=T-previous
        slope=((e-prev)*d+3500.*1e-18)/(d*d+1e-18)
        T,previous=T-e/np.clip(slope,2400.,4900.),T
        e,prev=residual(T),e
    return T,pressure(T)


def roundtrip(table,b):
    T,p=b['temperature_grid'],b['pressure_grid']
    gT=np.r_[np.linspace(T[0],T[-1],801),T,np.nextafter(T,T[-1])]
    gp=np.r_[np.geomspace(p[0],p[-1],149),p]
    Tx,px=(v.ravel() for v in np.meshgrid(gT,gp,indexing='ij'))
    density,energy=(table[key]((Tx,px)) for key in ('rho','u'))
    ts,ps=invert(b,density,energy)
    errT,errP=near(Tx-ts),near(px-ps)
    if not np.isfinite([ts,ps]).all() or errT>=1e-9 or errP>=1e-4:
        raise ValueError('Explicit inverse does not recover the original full water table')
    return dict(test_points=int(Tx.size),full_forward_domain_K_Pa=[span(T),span(p)],
                max_T_error_K=errT,max_pressure_error_Pa=errP)


def prepare(reg):
    s=record(reg)
    if (s['schema']!='ecc_sma_conserved_connector_registration_v1' or s['stop_s']!=STOP or s['steps_s']!=STEPS
            or s['pump_or_gains_changed'] or s['operating_point_allowed'] or s['full_plant_allowed']):
        raise ValueError('Invalid standalone connector contract')
    first=s['prior_fixture_result'];r=record(first);aud=record(s['prior_readback']);e=record(r['execution'])
    old=record(r['inputs'])
    if (r['solver_exit']!=0 or not e['complete'] or e['sim_calls']!=2
            or not same_record(aud['source_result'],first) or not aud['conditional_hydraulic_authority_pass']
            or aud['endpoint_inventory_closure_pass'] or aud['production_recovery_allowed']):
        raise ValueError('Require the sealed hydraulic evidence and endpoint counterexample')
    components=[ref_in_repo(c) for c in s['components']]
    frozen=info(REPO/'verification/c200_mainline_freeze_contract.json',FREEZE);f=record(frozen)
    authority=info(REPO/'heatdrive_ecc_coupled_se21.slx',s['protected_worktree_model_sha256'])
    refs=[reg,first,s['prior_readback'],r['inputs'],r['execution'],old['tape'],*components,frozen,authority]
    deps={x['path']:x['sha256'] for x in refs}
    deps.update({str(REPO/f[x+'_relative_path']):f[x+'_sha256'] for x in ('result','checkpoint')})
    verify_protected(deps)
    old_tape=loadmat(old['tape']['path'],simplify_cells=True)
    clock=old_tape['clock_s']
    if not np.array_equal(clock,np.arange(round(STOP/STEPS[0])+1)*STEPS[0]):
        raise ValueError('Unexpected measured boundary clock')
    x=old['design']
    if (x['diameter_m'],x['common_fraction'],x['roughness_m'],x['K_total'])!=(.0038,.5,15e-6,1.):
        raise ValueError('Geometry must come from the selected hydraulic candidate')
    table=fluid_transport(old['fluid_params']);basis,fit=eos_basis(table)
    inverse=dict(fit,**roundtrip(table,basis))
    data=dict(basis,clock_s=clock);arms=[]
    drive=np.interp(clock,s['head_time_s'],s['hot_head_Pa'])
    heat=np.interp(clock,s['wall_time_s'],s['hot_wall_W'])
    for phase,direction in (('Hot',1.),('Cold',-1.)):
        orig=lambda k:old_tape[f'{phase}_{k}']
        p0=float(orig('pB_Pa')[0]);T0=float((orig('TA_K')[0]+orig('TB_K')[0])/2)
        density,u=(table[key]((T0,p0)).item() for key in ('rho','u'))
        data.update({phase+'_TA_K':orig('TA_K'),phase+'_TB_K':orig('TB_K'),phase+'_pA_Pa':orig('pB_Pa')+direction*drive,
                     phase+'_pB_Pa':orig('pB_Pa'),phase+'_Q_W':direction*heat})
        for direct in (False,True):
            arms.append(dict(phase=phase,name=phase+('Stock' if direct else 'Legacy'),direct=direct,
                initial_flow_direction=direction,T_initial_K=T0,p_initial_Pa=p0,rho_initial_kg_m3=density,u_initial_J_kg=u))
    b=dict(registration=reg,stop_s=STOP,steps_s=STEPS,components=components,arms=arms,fluid_params=old['fluid_params'],
           area_m2=old['tube_area_m2'],each_side_length_m=old['each_side_length_m'],fractions=[.5,.25,.25],
           diameter_m=x['diameter_m'],roughness_m=x['roughness_m'],operating_pressure_domain_Pa=old['pressure_domain_Pa'],
           full_EOS_roundtrip=inverse,prior_observed_hydraulic_readback=s['prior_readback'],protected_freeze=frozen)
    return b,data,table,deps


def verify_topology(t,b):
    nets=connected_nets(t);classes={x['block_path']:x['source_file'] for x in t['blocks']}
    for a in b['arms']:
        p=f"{MODEL}/{a['name']}_"
        def match(*ports):
            if {p+x for x in ports} not in nets:
                raise ValueError('Unexpected connector or extra crossover in typed network')
        match('Main:B','Run:A','Blind:A')
        match('HeadA:B','Main:A','BoundaryA_Pa_Sensor:A')
        match('HeadB:B','Run:B','BoundaryB_Pa_Sensor:A')
        cap,=(x for g in nets for x in g if x.startswith(p+'Cap:'))
        match('Blind:B',cap.removeprefix(p))
        source='inventory_chamber' if a['direct'] else 'conservative_chamber'
        if any(classes.get(p+part)!=f'ecc_sma_stock.{source}' for part in PARTS):
            raise ValueError('Wrong compiled chamber class in native model')


def read_tags(meta,a):
    states={}
    primary=('mass_delta','energy_delta') if a['direct'] else ('stored_mass','stored_energy')
    vars=primary+('p_I','T_I')
    for row in meta:
        k=(row['part'],row['variable_name'])
        if row['arm']==a['name'] and k[1] in vars:
            if k in states:
                raise ValueError('Duplicated compiled state tag row')
            states[k]=decode_tags(row)
    if set(states)!={(r,v) for r in PARTS for v in vars}:
        raise ValueError('No compiled coordinate witness for each stock')
    primary_kept=all(states[r,v]['isDifferential'] and states[r,v]['isRetained'] for r in PARTS for v in primary)
    pt_not_differential=all(not states[r,v]['isDifferential'] for r in PARTS for v in ('p_I','T_I'))
    return dict(tags=[dict(part=r,coordinate=v,**tag) for (r,v),tag in states.items()],
                both_stock_coordinates_retained=primary_kept,p_and_T_not_differential=pt_not_differential,
                direct_coordinate_gate=primary_kept and pt_not_differential)


def audit_arm(t,packet,tags,b,data,table,a):
    name=a['name'];phase=a['phase'];p=f'{MODEL}/{name}_';direct=a['direct']
    read=lambda part,k,unit:read_trace(packet,p+part,k,unit,t)
    tape=lambda key:np.interp(t,data['clock_s'],data[phase+'_'+key])
    mdot=lambda part,s:read(part,'mdot_'+s,'kg/s')
    phi=lambda part,s:read(part,'Phi_'+s,'W')
    probes={s:read_trace(packet,MODEL,f'{name}_Boundary{s}_Pa','Pa',t) for s in 'AB'}
    known=[];heat_sum=np.zeros_like(t);mass_sum=np.zeros_like(t);energy_sum=np.zeros_like(t);faces={}
    pressure_history=list(probes.values());part_results=[]
    for part,fraction in zip(PARTS,b['fractions'],strict=True):
        P,T,M,U,Q=(read(part,k,u) for k,u in (('p_I','Pa'),('T_I','K'),('stored_mass','kg'),('stored_energy','J'),('Q_H','W')))
        L=b['each_side_length_m']*fraction;V=L*b['area_m2'];g=dict(length=L/2,length_add=0.,area=b['area_m2'],
            Dh=b['diameter_m'],roughness=b['roughness_m'],Re_lam=2000,Re_tur=4000,shape_factor=64)
        rr,uu,mu=(table[key]((T,P)) for key in ('rho','u','mu'))
        mr,ur=V*rr,V*rr*uu
        m0,u0=V*a['rho_initial_kg_m3'],V*a['rho_initial_kg_m3']*a['u_initial_J_kg']
        equation=ledger(t,M,U,mdot(part,'A')+mdot(part,'B'),phi(part,'A')+phi(part,'B')+Q)
        EOS=dict(storage_mass_error_kg=near(M-mr),storage_energy_error_J=near(U-ur))
        if direct:
            EOS.update(native_forward_density_error_kg_m3=near(read(part,'rho_forward','kg/m^3')-M/V),
                       native_forward_u_error_J_kg=near(read(part,'u_forward','J/kg')-U/M),
                       explicit_mass_origin_error_kg=near(M-m0-read(part,'mass_delta','kg')),
                       explicit_energy_origin_error_J=near(U-u0-read(part,'energy_delta','J')))
        checks=dict(physical_initial_state=bool(abs(P[0]-a['p_initial_Pa'])<1e-4 and abs(T[0]-a['T_initial_K'])<1e-9
                         and abs(M[0]-m0)<1e-15 and abs(U[0]-u0)<1e-8),
                    same_EOS=EOS['storage_mass_error_kg']<1e-15 and EOS['storage_energy_error_J']<1e-8,
                    imposed_heat_observed=near(Q-fraction*tape('Q_W'))<1e-8)
        if direct:
            checks['explicit_coordinates_and_native_forward_EOS']=(EOS['native_forward_density_error_kg_m3']<1e-9
                and EOS['native_forward_u_error_J_kg']<1e-5 and EOS['explicit_mass_origin_error_kg']<1e-15
                and EOS['explicit_energy_origin_error_J']<1e-8)
        faces[part]=[P+wall_loss(mdot(part,s),rr,mu,g) for s in 'AB']
        pressure_history.extend([P,*faces[part]]);mass_sum+=M;energy_sum+=U;heat_sum+=Q
        part_results.append(dict(part=part,EOS=EOS,checks=checks,ledger=equation,volume_m3=V,
            temperature_K=span(T),pressure_Pa=span(P),mass_excursion_kg=float(np.ptp(M)),energy_excursion_J=float(np.ptp(U))))
        known.extend(checks.values())
    mp=near(mdot('Main','B')+mdot('Run','A')+mdot('Blind','A'))
    qp=near(phi('Main','B')+phi('Run','A')+phi('Blind','A'))
    faults=[near(faces['Main'][1]-faces['Run'][0]),near(faces['Main'][1]-faces['Blind'][0])]
    em=np.zeros_like(t);ee=np.zeros_like(t)
    for s,part,port in (('A','Main','A'),('B','Run','B')):
        res='Reservoir'+s;src='Head'+s
        em-=mdot(res,'A');ee-=phi(res,'A')
        for flux in (mdot,phi):
            errors=max(near(flux(res,'A')+flux(src,'A')),near(flux(src,'A')+flux(src,'B')),
                       near(flux(src,'B')+flux(part,port)))
            if flux is mdot:mp=max(mp,errors)
            else:qp=max(qp,errors)
        faults.extend([near(faces[part][0 if port=='A' else 1]-probes[s]),near(probes[s]-tape(f'p{s}_Pa'))])
        known.extend([near(read(res,'T_I','K')-tape(f'T{s}_K'))<1e-6,near(read(src,'power','W'))<1e-8])
    whole=ledger(t,mass_sum,energy_sum,em,ee+heat_sum)
    stock=read_tags(tags,a);lo,hi=b['operating_pressure_domain_Pa'];pmin,pmax=span(pressure_history)
    m=mdot('Main','A')*a['initial_flow_direction']
    fw=t[(t>=.2)&(t<=1.25)];rv=t[t>=2.]
    qrange=[span(m[(t>=.2)&(t<=1.25)]),span(m[t>=2.])]
    if len(fw)<2 or len(rv)<2:
        raise ValueError('Missing reversing fixture plateaus')
    assessed=dict(boundaries_and_constitutive_checks_pass=bool(all(known) and max(faults)<.01 and mp<1e-10
         and qp<1e-7 and near(mdot('Blind','B'))<1e-10 and near(phi('Blind','B'))<1e-7 and lo<pmin<pmax<hi),
         forward_reverse_and_thermal_excitation_pass=bool(qrange[0][0]>.035 and qrange[1][1]<-.035 and all(
             np.ptp(x['temperature_K'])>50. for x in part_results if x['part']!='Blind')),
         strict_local_and_external_endpoint_closure=all(x['mass_closure_pass'] and x['energy_closure_pass']
                                             for x in [whole]+[r['ledger'] for r in part_results]))
    return dict(name=name,phase=phase,direct=direct,compiled=stock,pressure_range_Pa=[pmin,pmax],pressure_error_Pa=max(faults),
                signed_plateau_flow_ranges_kg_s=qrange,mass_wire_error_kg_s=mp,energy_wire_error_W=qp,
                ledgers=part_results,external_ledger=whole,**assessed),m


def audit(root,e,b,d,table):
    if (not e['complete'] or e['sim_calls']!=len(STEPS) or [p['step_s'] for p in e['packets']]!=STEPS
            or e['initial_or_final_operating_point_used'] or e['production_model_loaded']):
        raise ValueError('Incomplete independent native fixture')
    check_producer(RUNNER+'.m',e['producer_commit'],e['producer_sha256'])
    for key in ('model','topology'):
        ref=e[key];path=Path(ref['path']).resolve()
        if path.parent!=root or sha256(path)!=ref['sha256']:
            raise ValueError('Missing or altered executed fixture artifact')
    verify_topology(record(e['topology']),b)
    studies=[];history=[]
    for p,step in zip(e['packets'],STEPS,strict=True):
        t=np.arange(round(STOP/step)+1)*step;packet=observed(root,p)
        if any(len(r['time_s'])!=len(t) for r in packet.values()):
            raise ValueError('Incomplete native uniform grid')
        rows=[audit_arm(t,packet,p['tags'],b,d,table,a) for a in b['arms']]
        studies.append(dict(step_s=step,wall_s=p['wall_s'],arms=[x[0] for x in rows]));history.append({x[0]['name']:x[1] for x in rows})
    conditions=all(a['boundaries_and_constitutive_checks_pass'] and a['forward_reverse_and_thermal_excitation_pass']
                   for s in studies for a in s['arms'])
    candidate=all(a['strict_local_and_external_endpoint_closure'] and a['compiled']['direct_coordinate_gate']
                  for s in studies for a in s['arms'] if a['direct'])
    comparisons={phase:dict(max_same_grid_stock_vs_legacy_flow_kg_s=[near(h[phase+'Stock']-h[phase+'Legacy']) for h in history],
        stock_step_halving_flow_difference_kg_s=near(history[1][phase+'Stock'][::2]-history[0][phase+'Stock']))
        for phase in ('Hot','Cold')}
    return dict(schema='ecc_sma_conserved_connector_readback_v1',studies=studies,comparisons=comparisons,
        original_full_EOS_roundtrip=b['full_EOS_roundtrip'],paired_physics_and_excitation_pass=conditions,
        direct_stock_coordinate_and_endpoint_gate_pass=candidate,component_scope_pass=conditions and candidate,
        actual_selector_switchover_tested=False,original_PI_or_cycle_requalification=False,production_recovery_allowed=False,
        outer_solve_eligible=False,table4_eligible=False)


def review_existing(result,out):
    r=record(result);root=Path(result['path']).parent
    if r['solver_exit']!=0 or out.exists():
        raise ValueError('Require a finished native run and a fresh audit path')
    e,b=record(r['execution']),record(r['inputs']);registration=r['registration']
    terminal,=(json.loads(x.split('=',1)[1]) for x in Path(r['stdout']['path']).read_text(
        encoding='utf-8',errors='replace').splitlines() if x.startswith('FINAL_JSON='))
    if (not same_record(r['stdout'],info(root/'matlab_stdout.log')) or not same_record(r['execution'],terminal)
            or e['inputs_sha256']!=r['inputs']['sha256'] or not same_record(b['registration'],registration)
            or not same_record(b['tape'],info(root/'boundary_and_eos.mat'))):
        raise ValueError('No sealed file-level chain for the existing native run')
    expected,d,table,deps=prepare(registration)
    supplied=loadmat(b['tape']['path'],simplify_cells=True)
    if dict(b,tape=None)!=dict(expected,tape=None) or any(not np.array_equal(supplied[k],x) for k,x in d.items()):
        raise ValueError('Imported source or declared physical coordinate changed')
    producer=commit();check_producer(Path(__file__).name,producer,sha256(Path(__file__)))
    v=audit(root,e,b,d,table);verify_protected(deps)
    write(out,dict(v,source_result=result,readback_commit=producer,native_simulations_added=0))
    print('FINAL_JSON='+json.dumps(info(out)|{'passed':v['component_scope_pass'],'additional_native_runs':0}),flush=True)
    return 0 if v['component_scope_pass'] else 2


def launch(a):
    reg=info(a.registration,a.sha256);producer=commit();check_producer(Path(__file__).name,producer,sha256(Path(__file__)))
    b,d,table,deps=prepare(reg);root=Path(record(reg)['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_conserved_connector_'):
        raise ValueError('Dedicated fresh component fixture root required')
    root.mkdir(exist_ok=False)
    tape=root/'boundary_and_eos.mat';savemat(tape,d,do_compression=True,oned_as='column');b['tape']=info(tape)
    inp=root/'inputs.json';write(inp,b);signed=info(inp)
    log=root/'matlab_stdout.log';args=','.join(map(matlab_string,(REPO,inp,signed['sha256'])))
    body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
    with log.open('xb') as out:
        rc=subprocess.run([str(a.matlab.resolve(strict=True)),'-wait','-batch',body],cwd=root,
                          stdout=out,stderr=subprocess.STDOUT).returncode
    r=dict(registration=reg,inputs=signed,stdout=info(log),solver_exit=rc,passed=False,restart_eligible=False,
           original_PI_or_long_plant_test_performed=False)
    try:
        r['execution']=info(root/'execution.json');e=record(r['execution'])
        if rc or e['inputs_sha256']!=signed['sha256'] or e['producer_commit']!=producer:
            raise ValueError(e['failure'] or 'Native execution failed')
        terminal,=(json.loads(s.split('=',1)[1]) for s in log.read_text(encoding='utf-8',errors='replace').splitlines()
                   if s.startswith('FINAL_JSON='))
        if not same_record(terminal,r['execution']):
            raise ValueError('Terminal witness is not this run')
        v=audit(root,e,b,d,table);p=root/'independent_stock_readback.json';write(p,v)
        r.update(readback=info(p),passed=v['component_scope_pass'])
    except Exception as error:
        r['failure']=str(error)
    verify_protected(deps)
    if not r['passed']:
        write(root/'REJECTED_DO_NOT_RESUME.json',r)
    result=root/'result.json';write(result,r)
    print('FINAL_JSON='+json.dumps(info(result)|{'passed':r['passed'],'solver_exit':rc}),flush=True)
    return 0 if r['passed'] else 2


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('registration',type=Path);ap.add_argument('sha256')
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--audit-into',type=Path,help='Audit the source result without calling MATLAB')
    a=ap.parse_args()
    raise SystemExit(review_existing(info(a.registration,a.sha256),a.audit_into) if a.audit_into else launch(a))
