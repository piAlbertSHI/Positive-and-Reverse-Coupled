"""Nominate one passive-wall intervention; replay never substitutes for native C1."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantBlows import PISTON
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


BASE=Path(__file__).resolve().parents[1]/'outputs_storage_audit'/'SE_compliant_C1_20261118'
C1_EXEC_SHA='63A775E05F5B7E2CF5EABECC63FFF6E6EC9AD93C171A39294A62535E7576FA65'
C1_REVIEW_SHA='FB935085F3E99761397649243DEB627F2CF47046E1087CE0FC5B1AFD63C6CB50'
TIMES=(0.,.05,.1,.2,.35,.5,1.,1.5,2.,3.)


def exchange_readback(plan,drive,tau,exponent):
    """BE on two exact local mass laws, with only a calibrated series-flow proxy."""
    get=lambda name:np.column_stack([drive[PISTON,name+'_'+s]['values'][:,0] for s in 'AB'])
    observed_p,T,cylinder,M,flow=(get(k) for k in ('p','T','cylinder','stored_mass','mdot'))
    t=drive[PISTON,'x']['time_s'];dt=plan['step_s'];validate_grid(t,0.,10.,dt)
    if np.max(abs(flow.sum(axis=1)))>1e-12 or np.max(abs(np.diff(M,axis=0)-dt*flow[1:]))>1e-13:
        raise ValueError('Do not reduce a network with another mass boundary to two piston chambers')
    if tau<0 or exponent not in (.5,1.):
        raise ValueError('Require one registered resistance law and nonnegative wall response time')
    table=energy_tables(plan['fluid_settings'])['rho'];p_grid=table.grid[1]
    dens=table((T[:,:,None],p_grid[None,None,:]));grad=np.diff(dens,axis=2)/np.diff(p_grid)
    if np.any(grad<=0):
        raise ValueError('Pressure-dependent density must be monotone')
    p0=np.asarray(plan['initial_pressure_Pa']);C=np.asarray(plan['compliance_m3_Pa'])
    base=cylinder+plan['cases'][0]['charged_compliance_volume_m3']
    response=dt/(dt+tau);ref=5e3
    old=observed_p[:,0]-observed_p[:,1];q_old=flow[:,1]
    active=abs(q_old)>1e-7
    if np.any(old[active]*q_old[active]<=0.):
        raise ValueError('Frozen flow does not have a passive series pressure drop')
    shape=lambda d:d*(d*d+ref*ref)**((exponent-1.)/2.)
    conductance=np.zeros_like(t);conductance[active]=q_old[active]/shape(old[active])
    p=observed_p.copy();q=q_old.copy();m=M[0].copy()
    wall=C*(p[0]-p0) if tau==0. else np.zeros(2)
    i=np.arange(2)
    for k in range(1,len(t)):
        trial=p[k-1].copy()
        for _ in range(15):
            # End slope is used only to guide Newton; acceptance checks the real EOS domain.
            idx=np.clip(np.searchsorted(p_grid,trial)-1,0,len(p_grid)-2)
            derivative=grad[k,i,idx]
            rho=dens[k,i,idx]+derivative*(trial-p_grid[idx])
            w_next=(1.-response)*wall+response*C*(trial-p0)
            v=base[k]+w_next;m_next=rho*v
            delta=trial[0]-trial[1]
            qk=conductance[k]*shape(delta) if active[k] else q_old[k]
            f=m_next-m+dt*np.array([qk,-qk])
            if abs(f).max()<1e-14:
                break
            x,y=derivative*v+rho*response*C
            g=dt*conductance[k]*(delta*delta+ref*ref)**((exponent-3.)/2.)*(ref*ref+exponent*delta*delta)
            trial-=np.array([(y+g)*f[0]+g*f[1],(x+g)*f[1]+g*f[0]])/(x*y+(x+y)*g)
        else:
            raise ValueError(f'Two-stock replay did not converge at {t[k]} s')
        p[k],q[k],m,wall=trial,qk,m_next,w_next
        if np.any(v<=0.) or trial.min()<p_grid[0] or trial.max()>p_grid[-1]:
            return dict(tau_s=tau,flow_pressure_exponent=exponent,first_EOS_or_volume_violation_s=float(t[k]))
    axes=[]
    low,high=plan['design_corridor_Pa']
    for start in (3.5,8.5):
        a=round((start+plan['flow_readback']['settled_start_s'])/dt)
        b=round((start+plan['flow_readback']['settled_end_s'])/dt)
        err=abs(q[a:b+1])/plan['nominal_mass_rate_kg_s']-1.
        axes.append(dict(peak=float(abs(err).max()),RMS=float(np.sqrt(np.mean(err**2)))))
    return dict(tau_s=tau,flow_pressure_exponent=exponent,first_EOS_or_volume_violation_s=None,
        pressure_min_max_Pa=[float(p.min()),float(p.max())],in_design_corridor=bool(p.min()>=low and p.max()<=high),
        stage2=axes[0],stage4=axes[1],baseline_pressure_max_difference_Pa=float(abs(p-observed_p).max()),
        baseline_flow_max_difference_kg_s=float(abs(q-q_old).max()))


def backward_wall_history(target, step_s, time_constant):
    """Backward Euler of tau*dV/dt + V = target, no intermediate state reset."""
    q=np.asarray(target,dtype=float)
    if q.ndim!=1 or len(q)<2 or not np.isfinite(q).all() or step_s<=0. or time_constant<0.:
        raise ValueError('Invalid wall response parameters')
    if time_constant==0.:
        return q.copy()
    history=np.empty_like(q);history[0]=0.
    a=time_constant/(time_constant+step_s)
    for k in range(1,len(q)):
        history[k]=a*history[k-1]+(1.-a)*q[k]
    return history


def replay(plan, drive):
    t=drive[PISTON,'x']['time_s'];dt=plan['step_s'];validate_grid(t,0.,10.,dt)
    cases=[]
    for idx,(side,start) in enumerate((('A',3.5),('B',8.5))):
        def get(name,unit):
            r=drive[PISTON,name+'_'+side]
            if r['unit']!=unit or r['values'].shape!=(len(t),1) or not np.array_equal(r['time_s'],t):
                raise ValueError('Replay needs the same native 1 ms clock and physical units')
            return r['values'][:,0]
        p,rho,g=(get(n,u) for n,u in (('p','Pa'),('rho','kg/m^3'),('cylinder','m^3')))
        c=plan['compliance_m3_Pa'][idx];offset=c*(p-plan['initial_pressure_Pa'][idx])
        charge=plan['cases'][0]['charged_compliance_volume_m3'][idx]
        q=plan['flow_readback']
        i=round((start+q['settled_start_s'])/dt);j=round((start+q['settled_end_s'])/dt)
        rows=[]
        for tau in TIMES:
            volume=backward_wall_history(offset,dt,tau)
            mass=rho*(g+charge+volume)
            outward=-np.diff(mass)/dt
            err=outward[i-1:j]/plan['nominal_mass_rate_kg_s']-1.
            rows.append(dict(tau_s=tau,peak_relative_error=float(abs(err).max()),
                rms_relative_error=float(np.sqrt(np.mean(err**2))),
                first_settled_elastic_component_kg_s=float(-rho[i]*(volume[i]-volume[i-1])/dt),
                wall_volume_end_minus_initial_m3=float(volume[-1]-volume[0])))
        cases.append(dict(side=side,stage=2+2*idx,rows=rows))
    expected=cases[1]['rows'][0]['peak_relative_error']
    for i,tau in enumerate(TIMES[1:],1):
        if all(case['rows'][i][n]<case['rows'][0][n]
               for case in cases for n in ('peak_relative_error','rms_relative_error')) and (
                   cases[1]['rows'][i]['peak_relative_error']<=.5*expected):
            return float(tau),cases
    raise ValueError('No isolated replay nominee; do not spend a native cycle')


def prepare(out):
    exec_file=BASE/'round_storage_closeout'/'continuous_C1_execution.json'
    review_file=BASE/'independent_readback'/'continuous_C1_review.json'
    c=verified(exec_file,C1_EXEC_SHA);r=verified(review_file,C1_REVIEW_SHA)
    if (not r['C1_observed_scope_pass'] or r['execution_sha256']!=C1_EXEC_SHA or c['OP_imported_or_saved']
            or r['restart_eligible'] or r['Table4_eligible']):
        raise ValueError('Wrong baseline C1 authority')
    spec=verified(BASE/'preregistered_cycle.json',c['contract_sha256'])
    plan=verified(Path(spec['blow_plan_path']),spec['blow_plan_sha256'])
    rec=c['packets']['drive'];path=Path(rec['path'])
    if sha256(path)!=rec['sha256']:
        raise ValueError('Changed native pressure replay')
    drive=load(path);tau,cases=replay(plan,drive)
    feedback=[]
    for exponent in (.5,1.):
        frozen=exchange_readback(plan,drive,0.,exponent);trial=exchange_readback(plan,drive,tau,exponent)
        if (frozen['first_EOS_or_volume_violation_s'] is not None or frozen['baseline_pressure_max_difference_Pa']>1. or
                frozen['baseline_flow_max_difference_kg_s']>1e-8 or not trial.get('in_design_corridor') or
                not all(trial[s][k]<frozen[s][k] for s in ('stage2','stage4') for k in ('peak','RMS'))):
            raise ValueError('Do not run a candidate with adverse feedback in either pressure-loss screen')
        feedback.append(dict(undamped=frozen,rate_limited=trial))
    src=Path(__file__).with_name('simscape_SE_rate_limited')/'+ecc_se_rate'/'damped_piston.ssc'
    proposal=dict(schema='ecc_se_independent_rate_limited_body_v1',baseline_execution_path=str(exec_file),
        baseline_execution_sha256=C1_EXEC_SHA,baseline_readback_path=str(review_file),baseline_readback_sha256=C1_REVIEW_SHA,
        baseline_drive_sha256=rec['sha256'],component_path=str(src),component_sha256=sha256(src),
        source_sha256=sha256(Path(__file__)),time_constant_s=tau,
        qualification='smallest common tau with both replay peak and RMS reductions and at least half of reverse peak removed',
        sampling_seconds=plan['step_s'],preserved_static_compliance_m3_Pa=plan['compliance_m3_Pa'],
        independent_dashpot_volume_states_no_cross_flow=True,damper_heat_retained_in_same_liquid_inventory=True,
        full_history_replayed_but_pressure_temperature_not_recomputed=True,
        motion_geometry_and_existing_gates_unchanged=True,recovery_source=False,production_claim=False,pressure_replay=cases,
        series_exchange_feedback_screens=feedback,
        series_exchange_scope='Native T/x forcing, both masses and wall displacements evolve; observed series conductance fit; '
                              'no independent pressure prediction, thermal feedback, circuit dynamics or valve validation.')
    out.mkdir(parents=True)
    path=out/'rate_limit_plan.json';write(path,proposal)
    spec['rate_limit_plan_path']=str(path.resolve())
    spec['rate_limit_plan_sha256']=sha256(path)
    write(out/'damped_C1_contract.json',spec)
    print(dict(tau_s=tau,rate_limit_plan_sha256=spec['rate_limit_plan_sha256'],
               executable_contract_sha256=sha256(out/'damped_C1_contract.json')))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();prepare(a.output.resolve())
