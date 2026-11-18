"""Build an explicit public cold-coordinate recipe for a nominated SE pressure design."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import resolve_domains
from HeatDriveECC_SELaminarHead import stock_series
from HeatDriveECC_TraceColumns import load
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Screen_HeatDriveECC_SEFullStroke import AUDIT, EXEC_SHA, STAGES, basis_for_strokes, inputs, phase_valves


def piston_seed(plan,stop,offset,fluid):
    T=np.asarray(plan['initial_temperature_K']);old_pressure=np.asarray(plan['initial_pressure_Pa'])
    p=old_pressure+offset;m=np.asarray(plan['initial_mass_kg']);C=np.asarray(plan['compliance_m3_Pa'])
    a=plan['piston_area_m2'];d=plan['cylinder_dead_volume_m3']
    coords=np.column_stack((T,p));before=np.column_stack((T,old_pressure))
    density=fluid['rho'](coords);cylinder=d+np.array([a*stop,0.]);total=m/density;charge=total-cylinder
    if offset<=0. or stop<plan['physical_maximum_stroke_m'] or min(charge)<=0.:
        raise ValueError('New geometry cannot hold the same cold fluid mass at the new pressure')
    spring=.5*C*p*p;ener=m*fluid['u'](coords)+spring
    rows=[]
    for j,side in enumerate('AB'):
        rows.append(dict(side=side,temperature_K=float(T[j]),pressure_Pa=float(p[j]),mass_kg=float(m[j]),
            cylinder_volume_m3=float(cylinder[j]),cold_total_liquid_volume_m3=float(total[j]),
            charge_volume_m3=float(charge[j]),stiffness_inverse_m3_Pa=float(C[j]),
            unchanged_auxiliary_heat_capacity_J_K=plan['old_auxiliary_capacity_J_K'][j],initial_wall_offset_m3=0.,
            extensive_energy_target_J=float(ener[j]),pressure_loading_delta_stored_energy_J=float(
                m[j]*(fluid['u'](coords)[j]-fluid['u'](before)[j])+spring[j]-.5*C[j]*old_pressure[j]**2),
            old_cold_temperature_K=float(T[j]),piston_start_m=0.,mass_definition_residual_kg=float(density[j]*(cylinder[j]+charge[j])-m[j])))
    return rows


def build(candidate_file,digest,output):
    selected=verified(candidate_file,digest)
    if (not selected['last_feasible_forecasts'] or selected['reference_execution_sha256']!=EXEC_SHA
            or selected['qualified_as_native'] or not selected['cold_initial_only']
            or not selected['synchronous_valve_arm'] or selected['wall']!='rate_limited'
            or not selected['laminar_head_witness'] or selected['conductance_factor']!=1.
            or selected['projection_full_blow_flow_cap_g_s']!=5.):
        raise ValueError('Require the bounded native-informed laminar candidate, not a continuation source')
    plan,data,_,tau,_=inputs();case=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    floor,ceiling=plan['design_corridor_Pa'];target=plan['geometric_full_sweep_m3']*1e6
    for r in selected['last_feasible_forecasts']:
        if not floor<r['pressure_Pa'][0]<r['pressure_Pa'][1]<ceiling or any(
                not j['settled_direction_pass'] or j['supply_face_volume_mL']<target or j['peak']>.15 or j['RMS']>.05
                or j['peak_settled_and_transition_flow_g_s']>5. for j in r['stages']):
            raise ValueError('Projection is not a defensible cold inspection candidate')
    stop=selected['hardware_stop_m'];p_shift=selected['counterfactual_common_preload_Pa']
    t=data['time'];v,S,equal,accel,stages=basis_for_strokes(plan,data,synchronous=True)
    knots=np.asarray(selected['velocity_knots_mm_s']);axis=np.r_[0.,np.cumsum((v@knots)[1:])]*plan['step_s']/1000.
    shaft=v@knots/1000.;cmd=phase_valves(t)[0]
    pos=np.all(cmd[:,:3]>=.999,axis=1)&np.all(cmd[:,3:]<=.001,axis=1)
    neg=np.all(cmd[:,3:]>=.999,axis=1)&np.all(cmd[:,:3]<=.001,axis=1)
    if (not np.isfinite(knots).all() or np.any(knots<0.) or np.any((shaft>1e-12)&~pos) or np.any((shaft<-1e-12)&~neg)
            or abs(axis[-1])>1e-10 or axis.min()<-1e-10 or axis.max()>=stop or np.max(abs(S@knots-axis))>1e-11
            or abs(accel@knots).max()>selected['screening_accel_cap_m_s2']+1e-8):
        raise ValueError('Changed request exceeded its physical clock, geometry or stroke return')
    motions=[];i=0
    for (_,phase_start,sign),st in zip(STAGES,stages):
        knots_t=st['knot_times_in_stage_s'];count=len(knots_t)-2
        motions.append(dict(stage=st['stage'],start_s=phase_start,sign=sign,knot_local_time_s=knots_t.tolist(),
            requested_signed_velocity_m_s=(1e-3*sign*np.r_[0.,knots[i:i+count],0.]).tolist(),
            expected_signed_travel_m=float(sign*(equal@knots)[len(motions)]/1000.)))
        i+=count
    table=energy_tables(plan['fluid_settings']);pistons=piston_seed(plan,stop,p_shift,table)
    if max(abs(r['mass_definition_residual_kg']) for r in pistons)>1e-15:
        raise ValueError('Unmatched cold piston mass')
    dep=case['packets']['storage'];p=Path(dep['path']);old_tl=Path(plan['source_root'])/'CV_tl_topology.json'
    if sha256(p)!=dep['sha256'] or sha256(old_tl)!=plan['source_TL_sha256']:
        raise ValueError('Changed original inventory capture or typed domain')
    raw=load(p);links=verified(old_tl,plan['source_TL_sha256']);domains,_=resolve_domains(links)
    buffer=[spec['old_storage_port'].rsplit(':',1)[0] for spec in plan['old_wire_plan']]
    if len({domains[spec] for spec in buffer})!=1:
        raise ValueError('Unclear SE properties before cutover')
    domain=domains[buffer[0]];shell=[];pipe=[]
    targets={(row['block_path'],row['state_name']):row for row in case['retained_public_targets']}
    for old in case['retained_public_targets']:
        path=old['block_path'];n=old['state_name']
        if domains.get(path)!=domain or n!='u_I':
            shell.append(old)
            continue
        if old['priority']!='High' or old['unit']!='kJ/kg' or len(old['path'])==0:
            raise ValueError('Unexpected incoming EOS coordinate signature')
        k=lambda leaf,unit:stock_series(raw,path,leaf,unit,t)[0]
        T=k('T_I','K');p0=k('p_I','Pa');pnew=p0+p_shift;u0=k('u_I','J/kg')
        nominal=targets[path,'T_I']
        if nominal['unit']!='K':
            raise ValueError('Require original nominal cold temperature in Kelvin')
        # Do not apply the previous solver's first-frame temperature error twice.
        lookup=table['u']([[T,p0],[nominal['value'],pnew]])
        if abs(u0-lookup[0])>1e-6:
            raise ValueError('Previously recorded native u does not agree with the frozen EOS')
        target_row=dict(old);target_row['value']=float(lookup[1]/1000.)
        pipe.append(dict(block_path=path,original=old,new_energy_target=target_row,
            initial_temperature_held_K=float(nominal['value']),old_temperature_observed_K=float(T),
            initial_pressure_proposal_Pa=float(pnew),old_pressure_observed_Pa=float(p0),
            old_u_agreement_J_kg=float(abs(u0-lookup[0])),
            thermodynamic_shift_delta_u_J_kg=float(lookup[1]-lookup[0]),
            keep_nominal_pipe_mass_heat_capacity_and_geometry=True))
    if len(pipe)!=23 or len(pipe)+len(shell)!=len(case['retained_public_targets']):
        raise ValueError('Pressurization left the intended 21-bed plus two-HEX pipe domain')
    record=dict(schema='ecc_se_matched_cold_precharge_recipe_v1',
        source_execution_sha256=EXEC_SHA,source_storage_packet_sha256=dep['sha256'],source_TL_sha256=plan['source_TL_sha256'],
        producing_source_sha256=sha256(Path(__file__)),candidate_path=str(candidate_file.resolve()),candidate_sha256=digest,
        two_openings_s=[.02,.01],window_s=[0.,10.],nominal_bed_void_utilization_target_mL=target,
        cold_absolute_pressure_shift_Pa=p_shift,physical_stroke_limit_m=stop,wall_tau_s=tau,
        preserved_geometry_fluid_area_m2=plan['piston_area_m2'],predicted_travel_m=float(axis.max()),
        ideal_remaining_stroke_reserve_m=float(stop-axis.max()),pistons=pistons,velocity_programs=motions,
        matched_SE_pipe_EOS_targets=pipe,retained_unmodified_public_targets=shell,
        public_initialization_only=True,private_Operating_Point_loaded=False,
        compiled_initialization_verified=False,native_valve_and_motion_installation_verified=False,
        native_C1_admission=False,periodic_or_performance_qualified=False,
        note='EOS target uses original declared T, not a previous solver offset; native first-frame and actual valve values still need measurement.')
    write(output,record)
    print(dict(cold_spec_sha256=sha256(output),pistons=[{k:r[k] for k in ('side','pressure_Pa','charge_volume_m3','extensive_energy_target_J')} for r in pistons],
               matched_SE_pipe_EOS_targets=len(pipe),retained_public_coordinates=len(shell),compiled_preflight_only=True))
    return record


def preflight_contract(recipe,output):
    e=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    spec=verified(AUDIT/'feedback_preregistration'/'damped_C1_contract.json',e['contract_sha256'])
    spec.update(matched_precharge_path=str(recipe.resolve()),matched_precharge_sha256=sha256(recipe),cold_preflight_s=.020)
    write(output,spec)
    print(dict(preflight_contract_sha256=sha256(output),native_held_valves_window_s=[0,.020]))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--candidate',type=Path,required=True);a.add_argument('--sha256',required=True);a.add_argument('--output',type=Path,required=True)
    a.add_argument('--preflight-contract',type=Path)
    args=a.parse_args();build(args.candidate,args.sha256,args.output)
    if args.preflight_contract:preflight_contract(args.output,args.preflight_contract)
