"""Test one equal-charge split with native pressure drive and the original PI."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess

import h5py
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.io import savemat

from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_SMAControllerHeadroom import (
    DT, PUMP, controller, geometry, original_control, read_blocks, resolve_scalar, wall_loss,
)
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import connected_nets, observed, read_trace
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMAConnectorFriction import load_parent, span
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, info, matlab_string, record, same_record, sha256, verify_protected,
)


MODEL = 'se21_sma_connector_authority'
RUNNER = 'Run_HeatDriveECC_SMAConnectorAuthority'
STEPS = [.001, .0005]
STOP = 3.2
GATE_START = .85
FREEZE = '2C7147D7F2DC31EBE852BA176390A9B2BD0BF8FAE5ED25BD3D9A0B1041F100D8'


def near(x):
    return float(np.max(np.abs(x)))


def ref_in_repo(r):
    return info(REPO/r['path'], r['sha256'])


def loss_charts(pipes, head, ratio):
    unity = np.flatnonzero(ratio == 1.).item()
    remainder = head - pipes[:, unity]
    if (not all(np.isfinite(v).all() for v in (pipes, head, ratio)) or np.any(remainder <= 0.)
            or np.any(pipes[:, 0] != 0.) or ratio[0] != 0. or ratio[-1] != 2.):
        raise ValueError('Exterior must have positive passive residual and zero head at zero flow')
    charts = [pipes + remainder[:, None]*ratio**n for n in (1, 2)]
    if any(np.any(np.diff(table, axis=1) <= 0.) for table in charts):
        raise ValueError('Exterior pressure loss must be strictly monotone')
    return charts


def prepare(reg):
    s = record(reg)
    if 'prior_construction_attempt' in s:
        old=record(s['prior_construction_attempt'])
        execution=record(old['execution'])
        before=record(old['registration'])
        if (old['passed'] or execution['sim_calls']!=0 or execution['complete']
                or before['fresh_output_root']==s['fresh_output_root']
                or any(s[k]!=v for k,v in before.items() if k!='fresh_output_root')):
            raise ValueError('Port repair must preserve the preregistered physical contract')
    if (s['schema'] != 'ecc_sma_connector_authority_registration_v1' or s['steps_s'] != STEPS
            or s['horizon_s'] != STOP or s['gate_start_s'] != GATE_START
            or any(s[k] for k in ('changes_plant_or_gains', 'imports_operating_point', 'admits_long_run'))):
        raise ValueError('Wrong scope or clock for the independent short hydraulic fixture')
    design_reg = ref_in_repo(s['wide_protocol'])
    wide = record(s['wide_replay'])
    w = record(design_reg)
    if not same_record(wide['registration'], design_reg) or wide['simulation_calls'] != 0:
        raise ValueError('The registered design must come from the sealed offline screen')
    chosen, = [a for a in w['only_new_geometries'] if a['diameter_m'] == .0038 and a['K_total'] == 1.]
    for stage in wide['stages']:
        arm, = [a for a in stage['variants'] if a['name'] == chosen['name']]
        if arm['assumptions'] != chosen or not arm['both_residual_and_entry_lag_sensitivities_pass_with_numerical_margin']:
            raise ValueError('Design is not the preregistered candidate of the sealed replay')
    spec = record(ref_in_repo(w['original_protocol']))
    friction_reg = ref_in_repo(spec['prior_protocol'])
    c,d,q,_,fluid,tables = load_parent(record(friction_reg))
    parent = record(spec['C5_result'])
    e = record(parent['cycle_matlab']['execution'])
    native_model = info(Path(e['model_path']), e['model_sha256'])
    ws_ref = wide['workspace']
    components = [ref_in_repo(x) for x in s['components']]
    freeze = info(REPO/'verification/c200_mainline_freeze_contract.json', FREEZE)
    f = record(freeze)
    protected = c.x['protected'] | {
        r['path']:r['sha256'] for r in (freeze,reg,design_reg,s['wide_replay'],spec['C5_result'],
            parent['cycle_matlab']['execution'],native_model,ws_ref,*components,*spec['installed_laws'],
            info(REPO/f['result_relative_path'],f['result_sha256']),
            info(REPO/f['checkpoint_relative_path'],f['checkpoint_sha256']))
    }
    if 'prior_construction_attempt' in s:
        protected.update({r['path']:r['sha256'] for r in (s['prior_construction_attempt'],old['registration'],old['execution'])})
    verify_protected(protected)
    if (not same_record(wide['base_case'],spec['C5_result']) or not same_record(wide['C5_model'],native_model)
            or not same_record(parent['registration'],c.reg)):
        raise ValueError('Different original physical/controller provenance')
    blocks,wires,defaults = read_blocks(Path(native_model['path']))
    axis = d['time']
    ratio = np.linspace(0.,2.,401)
    dt = np.arange(round(STOP/DT)+1)*DT
    data = dict(clock_s=dt,ratio=ratio)
    area = np.pi*chosen['diameter_m']**2/4
    length = .2*(.0032/chosen['diameter_m'])**2
    options = d['options']['validation']
    pmin = max(1e6*options['minimum_valid_liquid_pressure_MPa'],tables['rho'].grid[1][0])
    pmax = min(1e6*options['max_sma_water_pressure_MPa'],tables['rho'].grid[1][-1])
    staged, arms = {}, []
    with h5py.File(ws_ref['path'],'r') as ws:
        ticks=np.arange(c.window[0],c.window[1]+1)*DT
        cfg,cmd=controller(blocks,wires,defaults,ws,e,ticks,spec['read_only_matlab_mask_readback'])
        H,I,m,qa,pump_boundary=original_control(d,q,cfg,cmd)
        if asdict(cfg) != wide['original_control'] or pump_boundary != wide['old_boundary_observation']:
            raise ValueError('Old controller law or physical source-energy sign changed')
        mask=blocks[PUMP][1]
        source_area=resolve_scalar(mask['area'],ws)
        if mask['area_unit']!='m^2' or source_area<=0.:
            raise ValueError('Need the actual source port area in SI')
        for phase,n,release in (('Hot',1,.15),('Cold',3,5.15)):
            i0=round(release/DT)
            ix=np.arange(i0,i0+len(dt))
            window=(dt>=GATE_START-1e-12)
            band,= [p['flow_min_max_kg_s'] for p in wide['stages'] if p['stage']==n]
            tar,bias=cmd['target'][i0],cmd['bias'][i0]
            if (near(axis[ix]-release-dt)>1e-12 or len(dt[window])!=2351
                    or cmd['enable'][i0-1]!=0. or np.any(cmd['enable'][ix]!=1.)
                    or near(cmd['target'][ix]-tar)>1e-12 or near(cmd['bias'][ix]-bias)>1e-7
                    or abs(I[i0])>1e-7 or not np.all((m[ix][window]>=band[0])&(m[ix][window]<=band[1]))):
                raise ValueError('Original PI release, fixed target or full settled band changed')
            pipes,witness=geometry(d,blocks,ws,tables,n,ix,ratio)
            linear,quadratic=loss_charts(pipes,H[ix],ratio)
            pb,pa=q['p'][ix].T
            tb,ta=q['temperature'][ix].T
            fit=chosen['K_total']/(4*area**2)*(1/tables['rho']((ta,pa))+1/tables['rho']((tb,pb)))
            stage=dict(mass_kg_s=m[ix],head_Pa=H[ix],integral_Pa=I[ix],linear_Pa=linear,quadratic_Pa=quadratic,
                       TB_K=tb,TA_K=ta,pB_Pa=pb,pA_Pa=pa,fit=fit,original_A_volume_flow_m3_s=qa[ix])
            data.update({phase+'_'+k:v for k,v in stage.items()})
            staged[phase]=dict(prior_cycle_local_release_s=release,flow_band_kg_s=band,exterior_witness=witness)
            a=dict(phase=phase,anchor_pressure_Pa=float(pb[0]),pA_initial_Pa=float(pa[0]),
                   target_kg_s=float(tar),bias_Pa=float(bias),integral_initial_Pa=float(I[i0]),
                   lag_initial_kg_s=float((H[i0]-bias-I[i0])/cfg.kp))
            for desc,law,split in (('Ref','quadratic',False),('WideL','linear',True),('WideQ','quadratic',True)):
                arms.append(dict(a,name=phase+desc,residual_law=law,split=split))
    b=dict(registration=reg,arms=arms,stages=staged,components=components,fluid_params=fluid,
           source_area_m2=source_area,design=chosen,tube_area_m2=area,each_side_length_m=length,
           total_connecting_volume_m3=float(2*area*length),pressure_domain_Pa=[float(pmin),float(pmax)],
           horizon_s=STOP,steps_s=STEPS,gate_start_s=GATE_START,controller=asdict(cfg),
           protected_freeze=freeze,original_source=spec['C5_result'],old_pump_boundary=pump_boundary)
    return b,data,tables,protected


def check_wiring(topology,b):
    nets=connected_nets(topology)
    for a in b['arms']:
        p=f"{MODEL}/{a['name']}_"
        def match(*ports):
            expected={p+x for x in ports}
            (wire,)=[x for x in nets if expected & x]
            if expected != wire:
                raise ValueError('Faulty or joined hydraulic arms: '+', '.join(ports))
        match('Pump:B','FlowSensor:B','PumpBProbe:A')
        if a['split']:
            for side,nodes in (('A',('Pump:A','PumpAProbe:A')),('B',('FlowSensor:A',))):
                main,run,blind,cap=(f'S{side}{k}' for k in ('Main','Run','Blind','Cap'))
                match(*nodes,main+':A')
                match(main+':B',run+':A',blind+':A')
                exterior_nodes=['Exterior:'+side]+(['AnchorPressure:B'] if side=='B' else [])
                match(run+':B',*exterior_nodes)
                facing=[x for g in nets for x in g if x.startswith(p+cap+':')]
                (cap_port,)=facing
                match(blind+':B',cap_port.removeprefix(p))
        else:
            match('Pump:A','Exterior:A','PumpAProbe:A')
            match('Exterior:B','FlowSensor:A','AnchorPressure:B')


def audit_arm(t,pkt,a,b,data,table):
    phase=a['phase'];name=a['name'];mask=t>=GATE_START-1e-12
    base=b['stages'][phase]
    i=lambda k:np.interp(t,data['clock_s'],data[f'{phase}_{k}'])
    read=lambda role,k,u:read_trace(pkt,f'{MODEL}/{name}_{role}',k,u,t)
    out=lambda k,u:read_trace(pkt,MODEL,f'{name}_{k}',u,t)
    m,h,I,z=(out(k,u) for k,u in (('Flow_kg_s','kg/s'),('Head_Pa','Pa'),('I_Pa','Pa'),('Lag_kg_s','kg/s')))
    pa,pb=[out(f'Pump{s}_Pa','Pa') for s in 'AB']
    flow=lambda role,port:read(role,'mdot_'+port,'kg/s')
    phi=lambda role,port:read(role,'Phi_'+port,'W')
    h_source=near(h-(pa-pb))
    h_fixed=near(h-np.clip(a['bias_Pa']+b['controller']['kp']*z+I,
                b['controller']['head_min_Pa'],b['controller']['head_max_Pa']))
    source_flow_err=max(near(m-flow('Pump','B')),near(flow('Pump','A')+flow('Pump','B')),
                        near(flow('Reservoir','A')+flow('AnchorPressure','B')))
    energy_err=max(near(read(role,'power','W'))+near(phi(role,'A')+phi(role,'B'))
                   for role in ('Pump','AnchorPressure'))
    exterior_m=flow('Exterior','A')
    pressure_ext=[read('Exterior',f'p_{s}','Pa') for s in 'AB']
    head_ext=read('Exterior','exterior_head','Pa')
    fit=read('Exterior','fitting_head','Pa')
    rat=abs(exterior_m)/i('mass_kg_s')
    chart=RegularGridInterpolator((data['clock_s'],data['ratio']),data[f"{phase}_{a['residual_law']}_Pa"],
                                  bounds_error=False,fill_value=None)
    ext_err=max(near(pressure_ext[0]-pressure_ext[1]-head_ext-fit),
                near(head_ext-np.sign(exterior_m)*chart((t,rat))),
                near(fit-float(a['split'])*i('fit')*exterior_m*abs(exterior_m)))
    anchor_err=near(pressure_ext[1]-i('pB_Pa'))
    total_mass=np.zeros_like(t);total_energy=np.zeros_like(t);wall=np.zeros_like(t)
    stock_rows=[];wall_pressure_errors=[];pressure_bounds=[pa,pb,*pressure_ext];wall_heads=[]
    common=b['design']['common_fraction'];branch=(1-common)/2
    for side,pump_p,ext_p in (('A',pa,pressure_ext[0]),('B',pb,pressure_ext[1])):
        if not a['split']:
            continue
        faces={}
        for part,w in (('Main',common),('Run',branch),('Blind',branch)):
            role='S'+side+part
            p,T,M,U,Q=(read(role,k,u) for k,u in (('p_I','Pa'),('T_I','K'),('stored_mass','kg'),
                                                  ('stored_energy','J'),('Q_H','W')))
            rr,uu=(table[k]((T,p)) for k in ('rho','u'))
            mdots=[flow(role,s) for s in 'AB']
            qs=[phi(role,s) for s in 'AB']
            ell=w*b['each_side_length_m']
            g=dict(area=b['tube_area_m2'],Dh=b['design']['diameter_m'],length=.5*ell,length_add=0.,
                   roughness=b['design']['roughness_m'],shape_factor=64,Re_lam=2000,Re_tur=4000)
            faces[part]=[p+wall_loss(x,rr,table['mu']((T,p)),g) for x in mdots]
            pressure_bounds.extend([p,*faces[part]])
            total_mass+=M;total_energy+=U;wall+=Q
            stock_rows.append(dict(role=role,**ledger(t,M,U,sum(mdots),sum(qs)+Q),
                stated_volume_m3=b['tube_area_m2']*ell,inventory_mass_error_kg=near(M-rr*b['tube_area_m2']*ell),
                inventory_energy_error_J=near(U-M*uu),prescribed_T_error_K=near(T-i(f'T{side}_K')),
                blind_end_mass_kg_s=near(mdots[1]) if part=='Blind' else 0.,
                blind_end_enthalpy_W=near(qs[1]) if part=='Blind' else 0.))
        wall_pressure_errors.extend([near(pump_p-faces['Main'][0]),near(ext_p-faces['Run'][1]),
              near(faces['Main'][1]-faces['Run'][0]),near(faces['Main'][1]-faces['Blind'][0])])
        wall_heads.append(span(((pump_p-ext_p) if side=='A' else (ext_p-pump_p))[mask]))
    bleed=-flow('Reservoir','A')
    energy=-phi('Reservoir','A')
    balance=ledger(t,total_mass,total_energy,bleed,energy+wall) if a['split'] else None
    low,high=base['flow_band_kg_s']
    margin=np.minimum(m-low,high-m)
    bad=mask&(margin<0.)
    p_lo,p_hi=b['pressure_domain_Pa']
    p_min,p_max=span(pressure_bounds)
    qA=read('Pump','q_A','m^3/s')
    hydraulic=-h*qA
    p_bound=min(p_min-p_lo,p_hi-p_max)
    checks=dict(native_pressure_source_head_and_PI=h_source<1e-4 and h_fixed<1e-6 and source_flow_err<1e-10,
        pi_starts_at_original_release=abs(I[0]-a['integral_initial_Pa'])<1e-8 and abs(z[0]-a['lag_initial_kg_s'])<1e-9,
        exterior_and_K_laws=ext_err<.1 and float(rat.max())<2. and near(head_ext+fit)<1e6,
        prescribed_exterior_pressure=anchor_err<1e-4,
        positive_usable_absolute_pressure_reserve=p_bound>0.,
        source_energy_separate=energy_err<1e-7 and near(phi('Exterior','A')+phi('Exterior','B'))<1e-7,
        connector_native_face_losses_match=max(wall_pressure_errors,default=0.)<.01,
        closures=all(x['mass_closure_pass'] and x['energy_closure_pass'] for x in stock_rows+([balance] if balance else [])),
        inventory_properties_and_blind_boundary=all(x['inventory_mass_error_kg']<1e-12 and
              x['inventory_energy_error_J']<1e-6 and x['prescribed_T_error_K']<1e-5 and
              x['blind_end_mass_kg_s']<1e-10 and x['blind_end_enthalpy_W']<1e-7 for x in stock_rows))
    r=dict(name=name,phase=phase,residual_law=a['residual_law'],split=a['split'],checks=checks,
       full_window_samples=int(mask.sum()),out_of_gate_samples=int(bad.sum()),flow_at_gate_start_kg_s=float(m[mask][0]),
       worst_signed_gate_margin_kg_s=float(margin[mask].min()),settled_flow_kg_s=span(m[mask]),settled_head_Pa=span(h[mask]),
       settled_integrator_Pa=span(I[mask]),
       minimum_command_head_reserve_Pa=float(b['controller']['head_max_Pa']-np.max(h[mask])),
       minimum_absolute_pressure_domain_reserve_Pa=p_bound,pressure_extent_Pa=[p_min,p_max],
       settled_wall_heads_each_side_Pa=wall_heads,settled_fitting_head_Pa=span(fit[mask]),
       native_flow_vs_frozen_C5_max_settled_kg_s=near((m-i('mass_kg_s'))[mask]),
       head_vs_frozen_C5_max_settled_Pa=near((h-i('head_Pa'))[mask]),
       settled_discharge_hydraulic_W=span(hydraulic[mask]),
       settled_discharge_hydraulic_J=right_integral(t[mask],hydraulic[mask]),
       settled_frozen_C5_discharge_hydraulic_J=right_integral(t[mask],(-i('original_A_volume_flow_m3_s')*i('head_Pa'))[mask]),
       full_segment_boundary_mass_kg=right_integral(t,bleed),full_segment_boundary_enthalpy_J=right_integral(t,energy),
       full_segment_bath_heat_J=right_integral(t,wall),pressure_command_error_Pa=h_source,max_anchor_error_Pa=anchor_err,
       pressure_chart_error_Pa=ext_err,wall_face_error_Pa=max(wall_pressure_errors,default=0.),
       regenerative_or_electrical_power_inferred=False,local_ledgers=stock_rows,whole_fixture_ledger=balance)
    return r,m


def decide(reports,flow_histories):
    first,last=reports
    comparisons=[]
    for name,z in last.items():
        r=last[z['phase']+'Ref']
        fine=flow_histories[1][name][::2]
        coarse=flow_histories[0][name]
        i=round(GATE_START/STEPS[0]);refinement=near(fine[i:]-coarse[i:])
        translation=max(r['native_flow_vs_frozen_C5_max_settled_kg_s'],
                        first[r['name']]['native_flow_vs_frozen_C5_max_settled_kg_s'])
        if z['split']:
            margin=min(z['worst_signed_gate_margin_kg_s'],first[name]['worst_signed_gate_margin_kg_s'])
            comparisons.append(dict(name=name,step_halving_max_kg_s=refinement,reference_shift_max_kg_s=translation,
                margin_after_numerical_and_reference_allowance_kg_s=margin-refinement-translation,
                passed=bool(margin>refinement+translation and z['out_of_gate_samples']==first[name]['out_of_gate_samples']==0)))
    evidence_ok=all(all(r['checks'].values()) for trial in reports for r in trial.values())
    reference_ok=all(r['out_of_gate_samples']==0 for trial in reports for r in trial.values() if not r['split'])
    return dict(native_boundary_checks_pass=evidence_ok,unmodified_reference_flow_gate_pass=reference_ok,
                comparisons=comparisons,conditional_flow_and_boundary_pass=bool(
                    evidence_ok and reference_ok and all(row['passed'] for row in comparisons)))


def audit(root,e,b,data,table):
    if (not e['complete'] or e['sim_calls']!=len(STEPS) or e['operating_point_imported_or_saved']
            or e['full_model_loaded'] or [x['step_s'] for x in e['packets']]!=STEPS):
        raise ValueError('Incomplete or wrong-scope hydraulic execution')
    check_producer(RUNNER+'.m',e['execution_commit'],e['producer_sha256'])
    for key in ('topology','model'):
        path=Path(e[key]['path']).resolve()
        if path.parent!=root or sha256(path)!=e[key]['sha256']:
            raise ValueError('Missing or changed native '+key)
    check_wiring(record(e['topology']),b)
    studies=[];reports=[];histories=[]
    for pkt_info,step in zip(e['packets'],STEPS,strict=True):
        t=np.arange(round(STOP/step)+1)*step
        packet=observed(root,pkt_info)
        if any(len(r['time_s'])!=len(t) for r in packet.values()):
            raise ValueError('No complete fixed native sample clock')
        pairs={a['name']:audit_arm(t,packet,a,b,data,table) for a in b['arms']}
        reports.append({n:x[0] for n,x in pairs.items()});histories.append({n:x[1] for n,x in pairs.items()})
        studies.append(dict(step_s=step,wall_s=pkt_info['sim_wall_s'],arms=reports[-1]))
    return dict(studies=studies,**decide(reports,histories),conditional_operating_envelope_only=True,
        flow_is_actual_native_sensor_not_imposed=True,uses_pressure_boundary_and_prescribed_temperature=True,
        represents_full_selector_switching_or_closed_coupled_thermal_cycle=False,
        hardware_pump_curve_or_bore_reach_verified=False,production_recovery_allowed=False,table4_eligible=False)


def launch(a):
    reg=info(a.registration,a.sha256)
    producer=commit();check_producer(Path(__file__).name,producer,sha256(Path(__file__)))
    b,d,table,protected=prepare(reg)
    root=Path(record(reg)['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_SMA_wide_native_component_'):
        raise ValueError('Fixture requires a dedicated never-used scratch root')
    root.mkdir(exist_ok=False)
    tape=root/'boundary_tape.mat';savemat(tape,d,do_compression=True,oned_as='column');b['tape']=info(tape)
    inputs=root/'inputs.json';write(inputs,b);signed=info(inputs)
    log=root/'matlab_stdout.log'
    args=','.join(map(matlab_string,(REPO,inputs,signed['sha256'])))
    body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
    with log.open('xb') as out:
        rc=subprocess.run([str(a.matlab.resolve(strict=True)),'-wait','-batch',body],cwd=root,
                          stdout=out,stderr=subprocess.STDOUT).returncode
    r=dict(registration=reg,inputs=signed,stdout=info(log),solver_exit=rc,passed=False,
        restart_eligible=False,production_recovery_allowed=False)
    try:
        r['execution']=info(root/'execution.json');e=record(r['execution'])
        if rc or e['inputs_sha256']!=signed['sha256'] or e['execution_commit']!=producer:
            raise ValueError(e['failure'] or 'Native fixture failed')
        terminal,=(json.loads(x.split('=',1)[1]) for x in log.read_text(encoding='utf-8',errors='replace').splitlines()
                   if x.startswith('FINAL_JSON='))
        if not same_record(terminal,r['execution']):
            raise ValueError('Fixture completion JSON does not bind this run')
        v=audit(root,e,b,d,table)
        p=root/'independent_hydraulic_readback.json';write(p,v)
        r.update(passed=v['conditional_flow_and_boundary_pass'],readback=info(p))
    except Exception as error:
        r['failure']=str(error)
    verify_protected(protected)
    if not r['passed']:
        write(root/'REJECTED_DO_NOT_RESUME.json',r)
    result=root/'result.json';write(result,r)
    print('FINAL_JSON='+json.dumps(info(result)|{'passed':r['passed'],'solver_exit':rc}),flush=True)
    return 0 if r['passed'] else 2


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('registration',type=Path)
    parser.add_argument('sha256')
    parser.add_argument('--matlab',type=Path,required=True)
    raise SystemExit(launch(parser.parse_args()))
