"""Verify hydraulic cost of the finite SMA connector without an integrated plant run."""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import signal
from Analyze_HeatDriveECC_HHEXFiniteBundle import fluid_transport, friction
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Probe_HeatDriveECC_SENativeSlowCycleMap import slx_parameters
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Review_HeatDriveECC_SMARoutedCycle import observed
from Run_HeatDriveECC_HHEXBundleContinuation import CYCLE, checked_native, source_context
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMAPlacementOpenFixture import cuts
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, arm_packets, info, record, same_record, sha256, verify_protected, matlab_string,
)


MODEL='se21_connector_friction'
RUNNER='Run_HeatDriveECC_SMAConnectorFriction'
STEPS=[.001,.0005]
DIAMETER=.0032
AREA=np.pi*DIAMETER**2/4
LIBRARY_ROUGHNESS_M=15e-6
KNOTS=[0.,.01,.02,.09,.1,.11,.12,.2]
COMMANDS=[[0.,0.],[0.,0.],[1.,0.],[1.,0.],[0.,0.],[0.,0.],[0.,1.],[0.,1.]]
FLUID_KEYS=('table_dimensions','T_TLU','p_atm','T_min_1D','T_max_1D','p_min_1D','p_max_1D',
            'rho_parameterization_1D','rho_TLU_4','beta_const_4','p_ref_4',
            'u_parameterization_1D','u_TLU_4','nu_TLU_2','k_TLU_2','properties_range_check')


def span(x):
    return [float(np.min(x)),float(np.max(x))]


def tube(length, roughness):
    return dict(area=AREA,Dh=DIAMETER,length=length,length_add=0.,shape_factor=64,
                Re_lam=2000,Re_tur=4000,roughness=roughness)


def load_parent(s):
    placement=record(s['independent_native_C1'])
    sealed=record(placement['readback'])
    head=record(info(REPO/s['head_screen']['path'],s['head_screen']['sha256']))
    response=record(head['source_C5'])
    registration=info(REPO/s['C5_registration']['path'],s['C5_registration']['sha256'])
    if (not placement['scope_pass'] or not sealed['bounded_scope_pass'] or placement['restart_eligible']
            or not response['scope_pass'] or response['cycle_index']!=5
            or not same_record(response['registration'],registration)):
        raise ValueError('Require the actual admitted connector contrast and C5 observations')
    c=source_context(registration)
    e=checked_native(c,response['cycle_matlab']['execution'],CYCLE,c.window)
    _,raw,_=arm_packets(e,c.root/CYCLE,*c.window,groups=NATIVE)
    d=local_cycle(c.x,common_rows(c.x,raw),c.window[0],c.window[0],c.shift)
    q,witness=cuts(d,{x['tag']:x for x in c.x['design']['routes']})
    params=slx_parameters(Path(e['model_path']))['SMA_ThermalLiquidSettings']
    fluid={key:params[key] for name in FLUID_KEYS for key in (name,name+'_unit') if key in params}
    table=fluid_transport(params)
    if (fluid['table_dimensions'],fluid['rho_parameterization_1D'],fluid['u_parameterization_1D'])!=('1','1','1'):
        raise ValueError('This fixture only uses the active original 1D settings')
    return c,d,q,witness,fluid,table


def required_head(d, q, table):
    """Necessary fixed-head condition under unchanged exterior passive-loss states."""
    b=d['options']['branch']
    target=.5*(b['m_dot_sma_shex_kg_per_s']+b['m_dot_sma_the_kg_per_s'])
    tol=d['options']['validation']['max_sma_settled_flow_relative_error']
    floor=(1-tol)*target
    t=d['time']
    actual=np.abs(signal(d,'mass_flow_sma_stage13_kgps')[:,0])
    head=q['p'][:,1]-q['p'][:,0]
    rho=table['rho']((q['temperature'],q['p']))
    arms={}
    for stage,begin in ((1,0.),(3,5.)):
        sl=(t>=begin+1-1e-12)&(t<=begin+3.5-b['stage_command_ramp_s']+1e-12)
        m=actual[sl]
        if not np.all((m>=floor)&(head[sl]>0)):
            raise ValueError('The C5 comparison does not meet its original settled flow gate')
        h=head[sl]
        temp,pressure=q['temperature'][sl],q['p'][sl]
        dp=lambda mass,l,r: friction(tube(l,r),np.broadcast_to(mass,temp.shape).ravel(),
                                      temp.ravel(),pressure.ravel(),table).reshape(temp.shape).sum(axis=1)
        lower=dp(floor,.15,0.)+h*(floor/m)**2
        smooth=dp(m[:,None],.15,0.)
        rough=dp(m[:,None],.15,LIBRARY_ROUGHNESS_M)
        stage_t=t[sl]
        law=lambda y: float(np.diff(stage_t)@(y[1:]))
        arms[str(stage)]=dict(samples=len(m),time_s=span(stage_t),measured_flow_kg_s=span(m),
            measured_head_Pa=span(h),required_lower_head_at_flow_floor_Pa=span(lower),
            lower_excess_over_observed_Pa=span(lower-h),samples_failing_fixed_head=int((lower>h).sum()),
            split_smooth_added_head_at_measured_flow_Pa=span(smooth),
            split_15um_added_head_at_measured_flow_Pa=span(rough),
            split_smooth_added_hydraulic_work_at_measured_flow_J=law(smooth*m/rho[sl,0]),
            split_15um_added_hydraulic_work_at_measured_flow_J=law(rough*m/rho[sl,0]),
            gate_uses_measured_head_not_controller_authority_ceiling=True)
    return dict(flow_target_kg_s=target,instantaneous_limit=tol,minimum_kg_s=floor,
                respects_original_stage_windows=True,
                fixed_head_assumption='Frozen exterior temperatures, original loss and valve state, passive exponent at most two for reduced throughput. Not a closed-loop PI stability or hydraulic impossibility result.',
                assumed_smooth_straight_bore_is_lower_bound_not_measured_roughness=True,stages=arms)


def analyze_arm(data, arm, time, table):
    name=arm['name']
    prefix=f'{MODEL}/{name}_'
    ref=lambda k,u:read_trace(data,prefix+'Reservoir',k,u,time)
    read=lambda n,k,u:read_trace(data,prefix+n,k,u,time)
    parts=['Main','Branch1','Branch2'] if arm['split'] else ['Main']
    lengths=[.1,.05,.05] if arm['split'] else [.2]
    p_res=ref('p_I','Pa')
    thermal=[];energy=[];mass=[];faces={}
    for role,length in zip(parts,lengths,strict=True):
        x=lambda k,u:read(role,k,u)
        T,P,M,U=(x(k,u) for k,u in (('T_I','K'),('p_I','Pa'),('stored_mass','kg'),('stored_energy','J')))
        qA,qB=(x('mdot_'+face,'kg/s') for face in 'AB')
        QA,QB=(x('Phi_'+face,'W') for face in 'AB')
        QH=x('Q_H','W')
        result=ledger(time,M,U,qA+qB,QA+QB+QH)
        rho,u=(table[k](np.column_stack((T,P))) for k in ('rho','u'))
        thermal.append(dict(result,role=role,max_wall_heat_W=float(np.max(abs(QH))),
            mass_definition_error_kg=float(abs(M-rho*AREA*length).max()),energy_definition_error_J=float(abs(U-M*u).max())))
        faces[role]=[P+friction(tube(length/2,LIBRARY_ROUGHNESS_M),q,T,P,table) for q in (qA,qB)]
        mass.append(M);energy.append(U)
    group=ledger(time,sum(mass),sum(energy),-ref('mdot_A','kg/s'),-ref('Phi_A','W'))
    probes=[read_trace(data,MODEL,f'{name}_Face{j}_Pa','Pa',time) for j in (1,2)]
    err=[float(abs(faces['Main'][1]-p_res).max())]
    work=[];drops=[];flow=[];powers=[]
    for j in range(2):
        x=lambda k,u:read('Flow'+str(j+1),k,u)
        actual=x('mdot_A','kg/s')
        command=arm['flow_kg_s']*np.interp(time,KNOTS,np.array(COMMANDS)[:,j])
        flow.append(float(abs(actual-command).max()))
        powers.append(float(max(abs(x('power','W')).max(),abs(x('Phi_A','W')+x('Phi_B','W')).max())))
        r='Branch'+str(j+1) if arm['split'] else 'Main'
        delta=probes[j]-p_res
        err.append(float(abs(probes[j]-faces[r][0]).max()))
        if arm['split']:
            err.append(float(abs(faces[r][1]-faces['Main'][0]).max()))
        window=(time>=.08-1e-12)&(time<=.089+1e-12) if j==0 else time>=.18-1e-12
        drops.append(float(np.mean(delta[window]*np.sign(arm['flow_kg_s']))))
        # Flow source hardware is set to no fluid energy input. This is required shaft-side hydraulic work.
        work.append(float(np.diff(time)@(x('q_A','m^3/s')[1:]*delta[1:])))
    checks=dict(conserved_original_tolerances=all(z['mass_closure_pass'] and z['energy_closure_pass']
                for z in thermal+[group]),
        temperature_and_geometry_hold=all(z['max_wall_heat_W']<=1e-10 and z['mass_definition_error_kg']<=1e-15
                                          and z['energy_definition_error_J']<=1e-8 for z in thermal),
        measured_installed_pressure_law=max(err)<=2e-5 and min(drops)>0.,
        exact_flow_and_zero_fluid_source_energy=max(flow)<=1e-11 and max(powers)<=1e-8)
    return dict(name=name,split=arm['split'],case=arm['case'],side=arm['side'],checks=checks,
        settled_positive_head_loss_each_selected_branch_Pa=drops,pressure_formula_vs_observed_max_Pa=max(err),
        ideal_hydraulic_work_J=sum(work),observed_absolute_probe_pressure_Pa=[span(x) for x in probes],
        flow_command_error_kg_s=max(flow),zero_power_and_source_boundary_error_W=max(powers),
        local_ledger=thermal,whole_assembly_reservoir_boundary_ledger=group)


def audit(root, e, b, table):
    if (not e['complete'] or e['sim_calls']!=len(STEPS) or e['full_model_loaded']
            or e['operating_point_imported_or_saved'] or [r['step_s'] for r in e['packets']]!=STEPS):
        raise ValueError('No complete component-pair execution')
    check_producer(RUNNER+'.m',e['execution_commit'],e['producer_sha256'])
    for key in ('model','topology'):
        p=Path(e[key]['path']).resolve()
        if p.parent!=root or sha256(p)!=e[key]['sha256']:
            raise ValueError('Changed native component artifact: '+key)
    studies=[]
    for step,r in zip(STEPS,e['packets'],strict=True):
        t=np.arange(round(.2/step)+1)*step
        pkt=observed(root,r)
        if any(len(row['time_s'])!=len(t) for row in pkt.values()):
            raise ValueError('No complete 0 to 0.2 s component clock')
        studies.append(dict(step_s=step,wall_s=r['sim_wall_s'],columns=len(pkt),
                            arms=[analyze_arm(pkt,a,t,table) for a in b['arms']]))
    differences=[]
    for a,z in zip(*(r['arms'] for r in studies),strict=True):
        coarse=np.array(a['settled_positive_head_loss_each_selected_branch_Pa'])
        fine=np.array(z['settled_positive_head_loss_each_selected_branch_Pa'])
        differences.append(float((abs(coarse-fine)/fine).max()))
    passed=max(differences)<.001 and all(all(a['checks'].values()) for r in studies for a in r['arms'])
    return dict(runs=studies,max_relative_settled_head_change_on_step_halving=max(differences),
                component_scope_pass=passed,production_recovery_allowed=False,table4_eligible=False)


def launch(a):
    src=info(a.registration,a.sha256);s=record(src)
    if (s['schema']!='ecc_sma_connector_friction_registration_v1' or s['steps_s']!=STEPS
            or s['controller_or_full_model_edited'] or s['operating_point_allowed']):
        raise ValueError('Wrong independent component contract')
    check_producer(Path(__file__).name,
                   subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'],text=True).strip(),
                   sha256(Path(__file__)))
    c,d,q,witness,fluid,table=load_parent(s)
    arms=[]
    for case,tick in (('Hot',2000),('Cold',7000)):
        m=float(abs(signal(d,'mass_flow_sma_stage13_kgps')[tick,0]))
        for j,side in enumerate('BA'):
            for split in (False,True):
                arms.append(dict(name=f"{case}{side}{'Split' if split else 'Shared'}",
                    case=case,side=side,split=split,flow_kg_s=(1 if j==0 else -1)*m,
                    source_time_s=float(d['time'][tick]+40.),p_Pa=float(q['p'][tick,j]),T_K=float(q['temperature'][tick,j])))
    head=required_head(d,q,table)
    component=info(REPO/s['component']['repo_path'],s['component']['sha256'])
    native=record(info(REPO/s['head_screen']['path'],s['head_screen']['sha256']))['friction_source']
    info(Path(native['path']),native['sha256'])
    b=dict(registration=src,arms=arms,knots_s=KNOTS,commands=COMMANDS,steps_s=STEPS,
           fluid_params=fluid,diameter_m=DIAMETER,area_m2=AREA,roughness_m=LIBRARY_ROUGHNESS_M,
           component=component,installed_friction=native,verified_original_cuts=witness)
    root=Path(s['fresh_output_root']).resolve()
    if root.parent!=Path('<local-path>').resolve() or not root.name.startswith('se21_connector_friction_'):
        raise ValueError('Not an isolated owned fixture directory')
    root.mkdir(exist_ok=False)
    inp=root/'inputs.json';write(inp,b);i=info(inp)
    f=root/'matlab_stdout.log'
    args=','.join(map(matlab_string,(REPO,inp,i['sha256'])))
    body=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({args});"
    with f.open('xb') as stream:
        rc=subprocess.run([str(a.matlab.resolve(strict=True)),'-wait','-batch',body],
                          cwd=root,stdout=stream,stderr=subprocess.STDOUT).returncode
    result=dict(inputs=i,registration=src,stdout=info(f),solver_exit=rc,
                fixed_head_decision=head,passed=False,no_full_plant_replay=True,restart_eligible=False)
    try:
        result['execution']=info(root/'execution.json')
        e=record(result['execution'])
        if rc or e['inputs_sha256']!=i['sha256']:
            raise ValueError(e.get('failure') or 'Unsuccessful fixture')
        terminal,=(json.loads(x.split('=',1)[1]) for x in f.read_text(encoding='utf-8',errors='replace').splitlines()
                   if x.startswith('FINAL_JSON='))
        if not same_record(terminal,result['execution']):
            raise ValueError('The actual terminal record does not bind this fixture')
        v=audit(root,e,b,table)
        p=root/'independent_component_readback.json';write(p,v)
        result.update(readback=info(p),passed=v['component_scope_pass'])
    except Exception as error:
        result['failure']=str(error)
    verify_protected(c.x['protected'])
    if not result['passed']:
        write(root/'REJECTED_DO_NOT_RESUME.json',result)
    dst=root/'result.json';write(dst,result)
    print('FINAL_JSON='+json.dumps(info(dst)|{'passed':result['passed'],'solver_exit':rc}))
    return 0 if result['passed'] else 2


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('registration',type=Path)
    p.add_argument('sha256')
    p.add_argument('--matlab',type=Path,required=True)
    raise SystemExit(launch(p.parse_args()))
