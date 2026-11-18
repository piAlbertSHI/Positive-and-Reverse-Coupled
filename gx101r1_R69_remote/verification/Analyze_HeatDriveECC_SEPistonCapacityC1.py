"""Upper bounds for the nominal full stroke under frozen-density kinematics."""
import argparse
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantBlows import DRIVE, MODEL, PISTON
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def sample_distance(indices, anchors):
    anchors=np.asarray(anchors,dtype=np.int64)
    if len(anchors)==0 or np.any(np.diff(anchors)<=0):
        raise ValueError('Require ordered unique allowed-domain anchors')
    j=np.searchsorted(anchors,indices)
    lo=anchors[np.maximum(j-1,0)]
    hi=anchors[np.minimum(j,len(anchors)-1)]
    return np.minimum(abs(indices-lo),abs(indices-hi))


def kinematic_cap(open_mask, core_mask, dt, nominal_velocity, acceleration, instant, rms):
    """A necessary, optimistic envelope, not a candidate waveform.

    Rest anchors and acceleration bound every unlocked speed. A nearby
    settled sample supplies another bound. RMS bounds the settled mean by
    Cauchy-Schwarz, even when the instantaneous peak could be larger.
    """
    open_mask=np.array(open_mask,dtype=bool,copy=True)
    core_mask=np.asarray(core_mask,dtype=bool)
    if open_mask.shape!=core_mask.shape or open_mask.ndim!=1 or len(open_mask)<3:
        raise ValueError('Mismatched stage support')
    open_mask[[0,-1]]=False
    if not core_mask.any() or np.any(core_mask&~open_mask) or min(dt,nominal_velocity,acceleration)<=0 or min(instant,rms)<0:
        raise ValueError('Entire settled core must be supported by the observed direction')
    i=np.arange(len(open_mask))
    rest=acceleration*dt*sample_distance(i,i[~open_mask])
    core=acceleration*dt*sample_distance(i,i[core_mask])+nominal_velocity*(1+instant)
    speed_cap=np.minimum(rest,core)
    mean_cap=nominal_velocity*(1+rms)*int(core_mask.sum())*dt
    core_cap=min(float(speed_cap[core_mask].sum()*dt),mean_cap)
    outside=~core_mask
    return core_cap+float(speed_cap[outside].sum()*dt)


def displaced_mass_terms(rho, cylinder, elastic):
    """Exact discrete product on the outgoing sign, in kg per native step."""
    r=np.asarray(rho);g=np.asarray(cylinder);e=np.asarray(elastic)
    if r.shape!=g.shape or r.shape!=e.shape or r.ndim!=1 or len(r)<2 or not np.isfinite([r,g,e]).all():
        raise ValueError('Require the same positive physical stock coordinates')
    if min(r.min(),g.min(),e.min())<=0.:
        raise ValueError('Require positive density and both volume terms')
    return np.stack((-r[1:]*np.diff(g),-r[1:]*np.diff(e),-(g[:-1]+e[:-1])*np.diff(r)),axis=1)


def analyze(execution,digest,contract,review_path,review_sha,output):
    e=verified(execution,digest);spec=verified(contract,e['contract_sha256'])
    review=verified(review_path,review_sha)
    if review['execution_sha256']!=digest or not review['C1_observed_scope_pass']:
        raise ValueError('Require admitted continuous-C1 evidence')
    plan=verified(Path(spec['blow_plan_path']),spec['blow_plan_sha256'])
    source=e['packets']['drive'];path=Path(source['path'])
    if sha256(path)!=source['sha256']:
        raise ValueError('Actuator clock changed')
    obs=load(path);dt=plan['step_s'];a0=plan['request_speed_m_s']/plan['request_ramp_s']
    workspace=e['packets']['workspace'];workspace_path=Path(workspace['path'])
    if sha256(workspace_path)!=workspace['sha256']:
        raise ValueError('Native flow observation changed')
    signals=load(workspace_path)
    area=plan['piston_area_m2'];stroke=plan['geometric_full_sweep_m3']/area
    v=plan['request_speed_m_s'];registered=plan['request_sweep_m3'];ratio=plan['geometric_full_sweep_m3']/registered
    ts=obs[DRIVE,'v']['time_s']
    leaves=[obs[DRIVE,f'opening{i}'] for i in range(1,7)]
    if any(r['unit']!='1' or not np.array_equal(ts,r['time_s']) for r in leaves):
        raise ValueError('Require dimensionless native valve openings on the drive clock')
    openings=np.stack([r['values'][:,0] for r in leaves],axis=-1)
    results=[];delivery=[]
    for trial in plan['cases']:
        i=int(round(trial['start_s']/dt));j=int(round(trial['stop_s']/dt))
        time=ts[i:j+1]-ts[i]
        if (len(time)!=1501 or abs(ts[i]-trial['start_s'])>1e-12 or abs(ts[j]-trial['stop_s'])>1e-12
                or np.max(abs(time-dt*np.arange(1501)))>1e-12):
            raise ValueError('Actual native stage and registered sample clocks differ')
        phase=trial['stage']
        native=openings[i:j+1]
        active,idle=(native[:,:3],native[:,3:]) if phase==2 else (native[:,3:],native[:,:3])
        on=np.all(active>=plan['model_installed_valve_open_min'],axis=1)&np.all(idle<=plan['other_route_max'],axis=1)
        on[[0,-1]]=False
        endpoint=plan['flow_readback']
        core=(time>=endpoint['settled_start_s']-1e-12)&(time<=endpoint['settled_end_s']+1e-12)
        gate=review['settled_flow'][phase-1]['explicit_boundary_sample_gate']
        peak,rms=gate['instantaneous_limit'],gate['RMS_limit']
        def cap(a):
            return kinematic_cap(on,core,dt,v,a,peak,rms)
        ceiling=cap(a0)
        if cap(16*a0)<=stroke:
            raise ValueError('No bracket for optimistic necessary acceleration')
        need=brentq(lambda a:cap(a)-stroke,a0,16*a0) if ceiling<stroke else a0
        results.append(dict(stage=phase,observed_eligible_samples=int(on.sum()),settled_samples=int(core.sum()),
            first_last_eligible_time_s=[float(time[on][0]),float(time[on][-1])],
            imaginary_flat_nominal_plateau_volume_mL=1e6*area*v*dt*int(on.sum()),
            same_acceleration_and_proxy_flow_upper_bound_mL=1e6*area*ceiling,
            shortfall_against_full_geometry_mL=1e6*area*(stroke-ceiling),
            optimistic_acceleration_needed_m_s2=need,
            registered_acceleration_m_s2=a0,registered_settled_peak_fraction=peak,registered_settled_RMS_fraction=rms,
            higher_acceleration_is_not_a_sufficient_dynamic_admission_test=True))
        supply,other,flow=('A','B','mass_flow_v1_cold_inlet_kgps') if phase==2 else ('B','A','mass_flow_v4_hot_inlet_kgps')
        def series(block,name,unit,source=obs):
            r=source[block,name]
            if r['unit']!=unit or r['values'].shape!=(len(ts),1) or not np.array_equal(r['time_s'],ts):
                raise ValueError('Native mass ledger requires original scalar clock and units')
            return r['values'][:,0]
        stock=lambda n,u:series(PISTON,n+'_'+supply,u)
        terms=displaced_mass_terms(stock('rho','kg/m^3'),stock('cylinder','m^3'),stock('elastic_volume','m^3'))
        mass=stock('stored_mass','kg');residual=terms.sum(axis=1)+np.diff(mass)
        outward=-stock('mdot','kg/s')
        observed=series(MODEL,flow,'model-signal',signals)
        sample=np.flatnonzero(core)+i
        worst=sample[np.argmax(abs(observed[sample]/plan['nominal_mass_rate_kg_s']-1.))]
        instant=terms[worst-1]/(ts[worst]-ts[worst-1])
        p,po=stock('p','Pa'),series(PISTON,'p_'+other,'Pa')
        delivery.append(dict(stage=phase,actual_supply_side=supply,worst_settled_time_s=float(ts[worst]),
            term_order=['cylinder_displacement','elastic_volume_change','density_accumulation'],
            sampled_worst_terms_kg_s=instant.tolist(),observed_outward_native_stock_kg_s=float(outward[worst]),
            adjacent_inlet_sensor_kg_s=float(observed[worst]),
            term_sum_minus_native_stock_outward_kg_s=float(instant.sum()-outward[worst]),
            actual_supply_pressure_slope_Pa_s=float((p[worst]-p[worst-1])/dt),
            opposite_pressure_slope_Pa_s=float((po[worst]-po[worst-1])/dt),
            integrated_terms_kg=terms[i:j].sum(axis=0).tolist(),
            entire_cycle_mass_product_residual_kg=float(abs(residual).max())))
    report=dict(schema='ecc_se_c1_native_mass_attribution_and_frozen_density_bounds_v2',execution_sha256=digest,review_sha256=review_sha,
        drive_packet_sha256=source['sha256'],workspace_packet_sha256=workspace['sha256'],
        analysis_source_sha256=sha256(Path(__file__)),
        assumptions=['keep observed native valve timing, phase-end rest and registered acceleration',
                     'constant effective inlet density; mass-rate proxy proportional to shaft speed',
                     'use the original settled peak and RMS limits on that proxy; RMS bounds the mean',
                     'outside the settled window the bound does not impose pressure, measured flow or power limits'],
        model_independent_physical_impossibility_claim=False,real_conservative_pressure_transfer_modeled=False,
        full_stroke_mL=1e6*plan['geometric_full_sweep_m3'],
        same_ramp_height_increase_percent=100*(ratio-1.),
        changed_waveform_or_stroke_released_for_a_run=False,stages=results,
        actual_native_discrete_delivery_attribution=delivery,
        attribution_does_not_prescribe_accumulator_or_hardware_design=True)
    write(output,report)
    print(results)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('execution','contract','review','output'):
        p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--sha256',required=True);p.add_argument('--review-sha256',required=True)
    a=p.parse_args()
    analyze(a.execution,a.sha256,a.contract,a.review,a.review_sha256,a.output)
