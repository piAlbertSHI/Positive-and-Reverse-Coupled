"""Audit HHEX stages 3/4 and the conditional SE phase-before-blow time budget."""
import argparse
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal, storage
from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import DRIVE, LIQUID_WIRE, PISTON, SE_INLETS, check_producer, scalar
from Review_HeatDriveECC_SMARoutedColdProbe import peak
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import MODEL, info, sha256, verify_protected


WINDOWS = {'3':(5000,8500),'4':(8500,10000),'3_and_4':(5000,10000)}
SE_FULL_BLOW_CAP_KG_S = .005
MOTION_TOL_M_S = 1e-11


def isolated_net(nets, first, second):
    found=[list(sorted(n)) for n in nets if first in n and second in n]
    if len(found)!=1:
        raise ValueError(f'No unique physical connection for {first} and {second}')
    return found[0]


def hhex_ports(d, stock, pipe, downstream):
    tl=d['tl']
    valves={p:MODEL+'/'+n for p,n in (('V2','SMA_V2_HHEX_to_pump'),('V6','SMA_V6_SMA_to_HHEX'))}
    valve_type='fluids.thermal_liquid.valves.flow_coefficient_valve'
    if not all(any(b['block_path']==p and b['source_file']==valve_type for b in tl['blocks']) for p in valves.values()):
        raise ValueError('V2/V6 must be the original physical valves')
    v2_end,v6_end=((pipe,'A'),(stock,'A')) if downstream else ((stock,'B'),(pipe,'B'))
    common='B' if downstream else 'A'
    nets=wire_nets(tl,**LIQUID_WIRE)
    terminal=lambda pair: ':'.join(pair)
    v2=isolated_net(nets,valves['V2']+':A',terminal(v2_end))
    v6=isolated_net(nets,valves['V6']+':B',terminal(v6_end))
    hx=isolated_net(nets,pipe+':'+common,stock+':'+common)
    all_fluid_faces={p+':'+f for p in (stock,pipe,*valves.values()) for f in 'AB'}
    expected=({valves['V2']+':A',terminal(v2_end)},
              {valves['V6']+':B',terminal(v6_end)},
              {stock+':'+common,pipe+':'+common})
    if any(set(n)&all_fluid_faces!=q for n,q in zip((v2,v6,hx),expected)):
        raise ValueError('Nominated HHEX cut has a third flow component')
    # The sealed C1 topology verifies all nets; verify the relevant signed heat path here.
    parent=pipe.rsplit('/',1)[0]
    sink=parent+'/HotSinkMass'
    link=parent+'/HotSinkSMAFluidLink'
    thermal=wire_nets(d['thermal'])
    pipe_wall=isolated_net(thermal,pipe+':H',link+':B')
    bath_wall=isolated_net(thermal,sink+':M',link+':A')
    return v2_end,v6_end,common,dict(V2_A=v2,V6_B=v6,internal_stock_pipe=hx,
                                    pipe_wall=pipe_wall,sink_link=bath_wall)


def face_integrals(mdot, phi, time):
    """All signs are positive into the named CV; Phi is not inferred from mdot."""
    dt=np.diff(time)
    return dict(signed_mass_kg=float(dt@mdot[1:]),signed_flow_energy_J=float(dt@phi[1:]),
                mass_entering_kg=float(dt@np.maximum(mdot[1:],0.)),
                mass_leaving_kg=float(dt@np.maximum(-mdot[1:],0.)))


def hhex_balance(d, absolute, route, downstream):
    t=d['time']
    s,h=route['block_path'],route['pipe_temperature_proxy_path']
    p2,p6,join,nets=hhex_ports(d,s,h,downstream)
    rows={r['path']:r for r in storage(d) if r['path'] in (s,h)}
    if rows[s]['kind']!='Endpoint Chamber' or rows[h]['kind']!='Pipe (TL)':
        raise ValueError('Expected conservative stock and fixed nominal-mass pipe')
    get=lambda path,n,u:native_value(d,path,n,u)
    flux={p:{f:(get(p,'mdot_'+f,'kg/s'),get(p,'Phi_'+f,'W')) for f in 'AB'} for p in (s,h)}
    shared_mdot,shared_phi=(flux[s][join][k]+flux[h][join][k] for k in (0,1))
    stock_wall,pipe_wall=(get(p,'Q_H','W') for p in (s,h))
    cut_max=dict(common_face_kg_s=peak(shared_mdot),common_face_W=peak(shared_phi),stock_wall_W=peak(stock_wall))
    cut_pass=cut_max['common_face_kg_s']<=1e-11 and cut_max['common_face_W']<=1e-8 and cut_max['stock_wall_W']<=1e-10
    if not cut_pass:
        raise ValueError('Signed internal faces or the isolated stock wall violate the original contract')

    result={}
    for tag,(a,b) in WINDOWS.items():
        j=slice(a,b+1)
        local=t[j]
        dt=np.diff(local)
        faces=lambda p,f:face_integrals(*(q[j] for q in flux[p][f]),local)

        def component(p):
            x=rows[p]
            q=stock_wall if p==s else pipe_wall
            return dict(A=faces(p,'A'),B=faces(p,'B'),wall_heat_into_fluid_J=float(dt@q[a+1:b+1]),
                        delta_mass_kg=float(x['M'][b]-x['M'][a]),delta_stored_energy_J=float(x['U'][b]-x['U'][a]),
                        balance=ledger(local,x['M'][j],x['U'][j],x['mdot'][j],x['power'][j]))

        a2,f2=p2
        a6,f6=p6
        m2,pow2=flux[a2][f2];m6,pow6=flux[a6][f6]
        mm=(rows[s]['M']+rows[h]['M'])[j]
        uu=(rows[s]['U']+rows[h]['U'])[j]
        power=pow2+pow6+stock_wall+pipe_wall
        common=ledger(local,mm,uu,(m2+m6)[j],power[j])
        vv=dict(V2=faces(*p2),V6=faces(*p6))
        result[tag]=dict(absolute_s=absolute[[a,b]].tolist(),stock=component(s),pipe=component(h),
            external_liquid_boundaries=vv,combined_stock_and_pipe=dict(
                delta_mass_kg=float(mm[-1]-mm[0]),delta_stored_energy_J=float(uu[-1]-uu[0]),balance=common),
            direction_V2_to_V6_confirmed=vv['V2']['signed_mass_kg']>0>vv['V6']['signed_mass_kg'])
    if not all(w['direction_V2_to_V6_confirmed'] and all(
            w[key]['balance']['mass_closure_pass'] and w[key]['balance']['energy_closure_pass']
            for key in ('stock','pipe','combined_stock_and_pipe')) for w in result.values()):
        raise ValueError('HHEX signed stage closure or direction did not pass')
    return dict(stock=s,pipe=h,cut_nets=nets,internal_face_maxima=cut_max,
        V6_transport_inferred_at_verified_adjacent_CV_face_not_valve_logging=True,
        wall_heat_role='Stock wall isolated; pipe wall connects to the shared HHEX sink, not a new external heat source',
        stages=result,stage4_fraction_of_total_V6_outflow=result['4']['external_liquid_boundaries']['V6']['mass_leaving_kg']/
            result['3_and_4']['external_liquid_boundaries']['V6']['mass_leaving_kg'],
        stage4_fraction_of_total_pipe_heat_removed=result['4']['pipe']['wall_heat_into_fluid_J']/
            result['3_and_4']['pipe']['wall_heat_into_fluid_J'])


def sustained_index(residual, limit):
    """Index of the first sample after the last excursion, not the first crossing."""
    high=np.flatnonzero(residual>limit)
    index=int(high[-1]+1) if high.size else 0
    return index if index<len(residual) else None


def phase_dose(absolute, phase, x, v, measured, face, power, a,b,direction,limit,min_rho,dose):
    dt=np.diff(absolute[a:b+1])
    interval=np.arange(a+1,b+1)
    move=interval[direction*v[interval]>MOTION_TOL_M_S]
    if move.size==0 or np.any(direction*v[interval]<-MOTION_TOL_M_S) or min_rho<=0 or dose<=0:
        raise ValueError('Require one measured blow direction and a positive dose budget')
    onset=move[0]
    residual=phase if direction<0 else 1.-phase
    mass=float(dt@measured[interval])
    transported=float(dt@face[interval])
    travel=direction*(x[b]-x[a])
    if min(mass,transported,travel)<=0 or peak(measured[a:b+1])>SE_FULL_BLOW_CAP_KG_S:
        raise ValueError('Recorded blow does not implement the available phase/dose contract')
    cap=SE_FULL_BLOW_CAP_KG_S
    latest=float(absolute[b]-dose*min_rho/cap)
    out={}
    for title,rr in (('mean',residual.mean(1)),('worst_node',residual.max(1))):
        readiness=sustained_index(rr[a:b],limit)
        k=None if readiness is None else a+readiness
        remain=0. if k is None else float(absolute[b]-absolute[k])
        mkg=remain*cap
        before=np.ones_like(interval,dtype=bool) if k is None else interval<=k
        out[title]=dict(residual_at_first_motion=float(rr[onset]),residual_last_pre_boundary=float(rr[b-1]),
            first_sustained_ready_absolute_s=None if k is None else float(absolute[k]),
            shift_needed_relative_to_latest_optimistic_ready_s=None if k is None else max(0.,float(absolute[k])-latest),
            remaining_time_s=remain,
            measured_bed_inlet_mass_until_readiness_kg=float(dt@(measured[interval]*before)),
            measured_face_volume_until_readiness_m3=float(dt@(face[interval]*before)),
            measured_signed_shaft_work_until_readiness_J=float(dt@(power[interval]*before)),
            optimistic_remaining_mass_kg_at_existing_cap=mkg,
            optimistic_remaining_volume_m3_at_native_domain_rho_min=mkg/min_rho,
            enough_for_registered_face_dose_at_frozen_readiness=bool(mkg/min_rho>=dose),
            enough_for_original_bed_mass_at_frozen_readiness=bool(mkg>=mass))
    return dict(window_absolute_s=absolute[[a,b]].tolist(),first_measured_piston_motion_s=float(absolute[onset]),
        measured_bed_inlet_total_mass_kg=mass,measured_full_face_dose_m3=transported,
        actual_piston_travel_m=float(travel),measured_peak_piston_speed_m_s=peak(v[interval]),
        existing_full_blow_ceiling_kg_s=cap,registered_face_dose_m3=dose,
        optimistic_native_property_domain_min_density_kg_m3=min_rho,
        latest_optimistic_ready_absolute_s_for_registered_dose=latest,
        phase_residual_screen_limit=limit,phase_limits_used_as_diagnostic_not_new_gate=True,
        budget_ignores_ramps_and_freezes_observed_readiness_not_a_retimed_solution=True,
        by_readiness=out)


def dose_cases(d,absolute,plan):
    p=signal(d,'ECC_constitutive21_output')[:,63:84]
    if p.shape!=(len(absolute),21) or not np.all(np.isfinite(p)) or p.min()<-1e-9 or p.max()>1.+1e-9:
        raise ValueError('Meaningful phase timing needs the actual 21 bounded SE nodes')
    x,v=(scalar(d,PISTON,k,u) for k,u in (('x','m'),('v','m/s')))
    force,speed=(scalar(d,DRIVE,k,u) for k,u in (('f','N'),('v','m/s')))
    if peak(speed-v)>MOTION_TOL_M_S:
        raise ValueError('Shaft and piston motion clocks disagree')
    min_rho=float(energy_tables(plan['fluid_settings'])['rho'].values.min())
    dose=d['precharge']['nominal_bed_void_utilization_target_mL']*1e-6
    limit=1.-d['options']['validation']['min_se_phase_swing']
    out={}
    for side,tag,a,b,direction,index in (('A','2',3500,5000,1,0),('B','4',8500,10000,-1,1)):
        observed_rho=scalar(d,PISTON,'face_rho_'+side,'kg/m^3')
        mass=-scalar(d,PISTON,'mdot_'+side,'kg/s')
        observed=signal(d,SE_INLETS[index])[:,0]
        j=slice(a,b+1)
        if np.min(observed_rho[j])<min_rho or peak(mass[j])>SE_FULL_BLOW_CAP_KG_S:
            raise ValueError('The optimistic full-blow budget must enclose the actual face')
        report=phase_dose(absolute,p,x,v,observed,mass/observed_rho,-force*speed,a,b,direction,limit,min_rho,dose)
        out[tag]=dict(report,inlet_signal=SE_INLETS[index],actual_piston_supply_face=side,
                      actual_face_density_range_kg_m3=[float(observed_rho[j].min()),float(observed_rho[j].max())])
    return out


def main(a):
    source,readback,protected,design,plan,cases=observed_cases(a)
    head=commit()
    own=info(Path(__file__))
    binder=info(Path(observed_cases.__code__.co_filename))
    for p in (own,binder):
        check_producer(Path(p['path']).name,head,p['sha256'])
    route,=tuple(r for r in design['routes'] if r['tag']=='hhex_sma')
    result={}
    for name,(d,t) in cases.items():
        b=hhex_balance(d,t,route,downstream=name!='upstream_C2')
        ref=readback['C2_cooling_comparisons'][name]
        if (abs(b['stages']['3']['external_liquid_boundaries']['V6']['mass_leaving_kg']-ref['active_return_mass_kg'])>1e-12
                or abs(b['stages']['3']['pipe']['wall_heat_into_fluid_J']+ref['HHEX_liquid_stage3_removed_heat_J'])>1e-8):
            raise ValueError('Stage 3 cut does not reproduce the archived return and wall heat')
        result[name]=dict(HHEX_stage_CVs=b,SE_blow_phase_timing=dose_cases(d,t,plan))
    verify_protected(protected)
    write(a.output,dict(schema='ecc_sma_hhex_stage_CV_and_blow_phase_timing_v1',source=source,
        readback_commit=head,analyzer=own,observed_case_binder=binder,cases=result,simulation_calls=0,
        current_scientific_gates_changed=False,periodic_gate_evaluated=False,
        production_recovery_allowed=False,Table4_eligible=False))
    print('HHEX_STAGE_LEDGER_SHA256='+sha256(a.output))
    return 0


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--post-exit',type=Path,required=True)
    cli.add_argument('--post-exit-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    raise SystemExit(main(cli.parse_args()))
