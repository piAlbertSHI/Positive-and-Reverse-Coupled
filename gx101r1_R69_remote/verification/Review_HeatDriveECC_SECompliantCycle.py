"""Read the first continuous SE piston cycle, never as an accepted resume point."""
import argparse
import csv
import hashlib
import re
import subprocess
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import (
    balance_window, engineering_pumps, exchanger_metrics, mechanical_bridge, native_value, signal, sources, storage,
)
from Analyze_HeatDriveECC_CoupledCVTrajectories import flow_metrics, right_integral, stage_coordinates
from Analyze_HeatDriveECC_EndpointInventoryProbe import initial_target_value
from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Audit_HeatDriveECC_TLDomainInventory import resolve_domains
from HeatDriveECC_TraceColumns import load
from Register_HeatDriveECC_SEPrechargedC2 import C2_FIELDS
from Review_HeatDriveECC_CommonExpansionCold import bounded_initial_review, metadata_equal
from Review_HeatDriveECC_SECompliantBlows import DRIVE, MODEL, PISTON, interlocked_speed, scalar_with_elastic_units
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


WINDOWS = ((0.,3.5),(3.5,5.),(5.,8.5),(8.5,10.))
SE_SOURCE_ROLES = {
    'external_fixed_temperature':3, 'external_controlled_load':1,
    'constitutive_to_thermal_solver_NOT_device_external_heat':42, 'native_pressure_source_thermal_input':1,
}
SE_INLETS = ('mass_flow_v1_cold_inlet_kgps','mass_flow_v4_hot_inlet_kgps')
LIQUID_WIRE = {'schema':'heatdrive_ecc_tl_connectivity_v2','domain':'foundation.thermal_liquid.thermal_liquid'}
PRECHARGE_SPEC={'matched_precharge_path','matched_precharge_sha256','cold_preflight_s','passed_preflight_execution_path',
                'passed_preflight_execution_sha256','passed_preflight_readback_path','passed_preflight_readback_sha256'}


def liquid_cutover(old_groups, plan):
    expected = set(map(frozenset,old_groups))
    for witness in plan['old_wire_plan']:
        piston = PISTON+':'+witness['new_piston_port']
        old_buffer = witness['old_storage_port']
        old_pump = witness['old_ideal_pressure_source']
        face_a, face_b = old_pump+':A', old_pump+':B'
        buffer, = (group for group in expected if old_buffer in group)
        a, = (group for group in expected if face_a in group)
        b, = (group for group in expected if face_b in group)
        if len({buffer,a,b})!=3:
            raise ValueError('The declared three endpoint nets overlap')
        left = buffer-{old_buffer}
        joined = (a|b)-{face_a,face_b}
        if left!=set(witness['storage_wire_survivors']) or joined!=set(witness['inlet_and_junction_wires_to_join_if_pressure_source_removed']):
            raise ValueError('Original port registration and native wire topology differ')
        expected.difference_update((buffer,a,b))
        expected.update((left|{piston},joined))
    return expected


def check_producer(name, commit, digest):
    if not re.fullmatch(r'[0-9a-f]{40}',commit):
        raise ValueError('Require the exact execution commit')
    path=Path(__file__).with_name(name)
    rel=f'gx101r1_R69_remote/verification/{name}'
    blob=subprocess.check_output(['git','-C',str(path.parents[2]),'show',f'{commit}:{rel}'])
    if hashlib.sha256(blob).hexdigest().upper()!=digest:
        raise ValueError('Execution source does not match the committed producer: '+name)


def precharge_contract(execution,spec):
    used=PRECHARGE_SPEC.intersection(spec)
    if not used:
        if 'precharge' in execution:
            raise ValueError('Unregistered precharge installation')
        return None
    if used!=PRECHARGE_SPEC or spec['cold_preflight_s']!=.02:
        raise ValueError('Only a verified and matched cold trial may authorize a fresh C1')
    e=verified(Path(spec['passed_preflight_execution_path']),spec['passed_preflight_execution_sha256'])
    r=verified(Path(spec['passed_preflight_readback_path']),spec['passed_preflight_readback_sha256'])
    recipe=verified(Path(spec['matched_precharge_path']),spec['matched_precharge_sha256'])
    if (e['window_s']!=[0,.02] or e['OP_imported_or_saved'] or e['restart_eligible']
            or r['recipe_sha256']!=spec['matched_precharge_sha256'] or r['execution_sha256']!=spec['passed_preflight_execution_sha256']
            or not r['readiness_for_a_single_separately_registered_native_C1'] or not all(r['gate_results'].values())
            or not metadata_equal(e['precharge'],execution['precharge'])
            or execution['precharge_readiness']['readback_sha256']!=spec['passed_preflight_readback_sha256']
            or not execution['precharge_readiness']['fresh_public_cold_targets_not_a_resume']):
        raise ValueError('Changed precharge or valve installation after cold admission')
    check_producer('Apply_HeatDriveECC_SEMatchedPrecharge.m',execution['execution_commit'],execution['precharge']['source_sha256'])
    return recipe


def rate_limit_contract(execution,spec,plan,precharge):
    recorded=execution.get('rate_limited')
    if recorded is None:
        if 'rate_limit_plan_path' in spec or 'rate_limit_plan_sha256' in spec:
            raise ValueError('No physical piston replacement in the registered rate-limited execution')
        return None
    proposal=verified(Path(spec['rate_limit_plan_path']),spec['rate_limit_plan_sha256'])
    old=verified(Path(proposal['baseline_execution_path']),proposal['baseline_execution_sha256'])
    baseline=verified(Path(proposal['baseline_readback_path']),proposal['baseline_readback_sha256'])
    frozen=Path(__file__).parents[1]/'outputs_storage_audit/SE_compliant_C1_20261118/preregistered_cycle.json'
    prior_spec=verified(frozen,old['contract_sha256'])
    fields={'rate_limit_plan_path','rate_limit_plan_sha256'}|(PRECHARGE_SPEC if precharge is not None else set())
    current_spec={k:v for k,v in spec.items() if k not in fields}
    if (not metadata_equal(prior_spec,current_spec) or not baseline['C1_observed_scope_pass']
            or baseline['execution_sha256']!=proposal['baseline_execution_sha256']
            or old['r8_source_model_sha256']!=execution['r8_source_model_sha256']
            or not metadata_equal(old['execution_numerics'],execution['execution_numerics'])
            or recorded['plan_sha256']!=spec['rate_limit_plan_sha256']
            or recorded['source']!='ecc_se_rate.damped_piston'
            or recorded['source_sha256']!=proposal['component_sha256']
            or recorded['time_constant_s']!=proposal['time_constant_s'] or proposal['time_constant_s']<=0.
            or recorded['cold_wall_offsets_m3']!=[0,0]
            or set(recorded['unchanged_typed_neighbors'])!={'A','B','C','HA','HB','R'}
            or proposal['preserved_static_compliance_m3_Pa']!=plan['compliance_m3_Pa']
            or sha256(Path(proposal['component_path']))!=proposal['component_sha256']
            or sha256(Path(recorded['library_path']))!=recorded['library_sha256']):
        raise ValueError('Rate-only matched-pair installation or evidence mismatch')
    check_producer('Install_HeatDriveECC_SERateLimitedPiston.m',execution['execution_commit'],recorded['installer_sha256'])
    return dict(tau=proposal['time_constant_s'],baseline=baseline,baseline_sha256=proposal['baseline_readback_sha256'])


def check_continuous_pair(e,spec):
    if (C2_FIELDS.difference(spec) or spec['continuous_diagnostic_cycles']!=2
            or spec['continuous_window_s']!=[0,20] or not spec['quarantine_terminal_snapshot']
            or e['schema']!='ecc_se_precharged_continuous_c2_execution_v1' or e['window_s']!=[0,20]
            or e['complete_state_imported'] or e['periodic_gate_evaluated'] or e['Table4_eligible']):
        raise ValueError('Require the separately registered, uninterrupted cold C2, never a restart')
    prior=verified(Path(spec['admitted_C1_execution_path']),spec['admitted_C1_execution_sha256'])
    review=verified(Path(spec['admitted_C1_readback_path']),spec['admitted_C1_readback_sha256'])
    parent=verified(Path(spec['admitted_C1_contract_path']),spec['admitted_C1_contract_sha256'])
    program=e['two_cycle_program'];horizons=program['existing_input_horizons_s']
    commands={f'SE_PhaseSynchronousValve_{j}' for j in range(1,7)}|{'SE_compliant_requested_velocity'}
    inherited={'SMA_L_valve_command','SMA_pressure_feedback_reset_command'}
    if (not metadata_equal(parent,{k:v for k,v in spec.items() if k not in C2_FIELDS})
            or prior['contract_sha256']!=spec['admitted_C1_contract_sha256'] or prior['window_s']!=[0,10]
            or not prior['collection_complete'] or prior['OP_imported_or_saved']
            or review['execution_sha256']!=spec['admitted_C1_execution_sha256'] or not review['C1_observed_scope_pass']
            or not review['matched_precharge_and_phase_program']['C1_diagnostic_capacity_conditions_met']
            or review['restart_eligible'] or not metadata_equal(prior['execution_numerics'],e['execution_numerics'])
            or not metadata_equal(prior['precharge'],e['precharge']) or e['C1_reference']!=dict(
                execution_sha256=spec['admitted_C1_execution_sha256'],readback_sha256=spec['admitted_C1_readback_sha256'],
                state_transfer=False,identical_registered_recipe=True)
            or program['period_s']!=10 or program['requested_cycles']!=2
            or not all(program[k] for k in ('repeated_only_new_SE_valve_and_shaft_waveform',
                'one_continuous_integration_no_external_reset','original_SMA_and_constitutive_control_unchanged'))
            or (commands|inherited)-horizons.keys()
            or any(horizons[k]!=[0,20] for k in commands)
            or any(len(h)!=2 or not np.isfinite(h).all() or h[0]>0 or h[1]<20 for h in horizons.values())):
        raise ValueError('The C2 recipe, source coverage, or C1 admission changed')
    q=e['quarantine_snapshot']
    if (q['written']!=e['OP_imported_or_saved'] or q['restart_qualified'] or q['production_recovery_allowed']
            or q['modified_dataset']):
        raise ValueError('Any captured native snapshot must remain quarantined')
    if q['written']:
        path=Path(q['path'])
        if (path.resolve().parent!=Path(e['model_path']).resolve().parent or q['window_end_s']!=20
                or path.name!='QUARANTINE_C2_snapshot_not_resume_source.mat' or sha256(path)!=q['sha256']):
            raise ValueError('Changed quarantined native state')
    return parent


def load_cycle(execution, digest, contract_file, *, two_cycle=False):
    e = verified(execution,digest)
    spec = verified(contract_file,e['contract_sha256'])
    if (not e['collection_complete'] or not e['physical_simulation_completed'] or e['stop_event']!='ReachedStopTime'
            or e['restart_eligible'] or e['r8_readback_sha256']!=spec['r8_readback_sha256']):
        raise ValueError('Require a completed native window, not a promoted partial run')
    if two_cycle:
        spec=check_continuous_pair(e,spec)
    elif (e['schema']!='ecc_se_compliant_continuous_c1_execution_v1' or e['OP_imported_or_saved']
          or e['window_s']!=[0,10] or C2_FIELDS.intersection(spec)):
        raise ValueError('Require one fresh uninterrupted native C1')
    check_producer('Run_HeatDriveECC_SECompliantCycle.m',e['execution_commit'],e['producer_sha256'])
    if sha256(Path(e['model_path']))!=e['model_sha256']:
        raise ValueError('Changed effective model')
    plan=verified(Path(spec['blow_plan_path']),spec['blow_plan_sha256'])
    precharge=precharge_contract(e,spec)
    rate=rate_limit_contract(e,spec,plan,precharge)
    init=verified(Path(spec['initialization_path']),spec['initialization_sha256'])
    base=Path(plan['source_root'])
    old=verified(base/'CV_contract.json',spec['original_CV_sha256'])
    old_tl=verified(base/'CV_tl_topology.json',plan['source_TL_sha256'])
    old_thermal=verified(base/'CV_thermal_topology.json',spec['original_thermal_wires_sha256'])
    tl=verified(Path(e['topologies']['tl_path']),e['topologies']['tl_sha256'])
    thermal=verified(Path(e['topologies']['thermal_path']),e['topologies']['thermal_sha256'])
    expected=liquid_cutover(wire_nets(old_tl,**LIQUID_WIRE),plan)
    new_liquid=set(map(frozenset,wire_nets(tl,**LIQUID_WIRE)))
    if new_liquid!=expected:
        raise ValueError('Unexpected native C1 liquid port connectivity')
    buffer={r['old_storage_port'].split(':')[0] for r in plan['old_wire_plan']}
    old_heat=set(map(frozenset,wire_nets(old_thermal)))
    for name in buffer:
        old_heat.remove(frozenset({name+':H'}))
    if set(map(frozenset,wire_nets(thermal)))!=old_heat|{frozenset({PISTON+':HA'}),frozenset({PISTON+':HB'})}:
        raise ValueError('Unexpected rewiring of C1 thermal ports')
    c=e['control_volumes']
    if not metadata_equal(c['storage_blocks'],[r for r in old['storage_blocks'] if r['block_path'] not in buffer]):
        raise ValueError('Changed retained native CV inventory or parameters')
    cold=verified(base/'cold_public_targets.json',plan['source_targets_sha256'])
    expected_targets=[r for r in cold['targets'] if r['block_path'] not in buffer]
    if precharge is not None:
        by_state={r['original']['path']:r for r in precharge['matched_SE_pipe_EOS_targets']}
        for x in expected_targets:
            pair=by_state.get(x['path'])
            if pair is not None:
                if not metadata_equal(x,pair['original']):
                    raise ValueError('Nonmatching original u target')
                x['value']=pair['new_energy_target']['value']
        if precharge['wall_tau_s']!=rate['tau'] or precharge['preserved_geometry_fluid_area_m2']!=plan['piston_area_m2']:
            raise ValueError('Changed registered wall or area outside matched preload')
        plan['physical_maximum_stroke_m']=precharge['physical_stroke_limit_m']
        plan['request_travel_m']=precharge['predicted_travel_m']
        for a,b in (('initial_pressure_Pa','pressure_Pa'),('initial_temperature_K','temperature_K'),('initial_mass_kg','mass_kg')):
            plan[a]=[r[b] for r in precharge['pistons']]
        plan['cases'][0]['charged_compliance_volume_m3']=[r['charge_volume_m3'] for r in precharge['pistons']]
        init['initial_total_energy_J']=[r['extensive_energy_target_J'] for r in precharge['pistons']]
    if not metadata_equal(e['retained_public_targets'],expected_targets):
        raise ValueError('Changed retained cold public coordinates')
    opts=base/'CV_options.mat'
    if sha256(opts)!=plan['source_options_sha256']:
        raise ValueError('Changed original gate and window definitions')
    options=loadmat(opts,simplify_cells=True,variable_names=['options'])['options']
    be=e['execution_numerics']
    if be['global_Solver']!='ode3' or be['LocalSolverChoice']!='NE_BACKWARD_EULER_ADVANCER' or (
            float(be['global_FixedStep'])!=.001 or float(be['LocalSolverSampleTime'])!=.001):
        raise ValueError('The physical clock is not the registered global/local 1 ms clock')
    packets={}
    for key,r in e['packets'].items():
        path=Path(r['path'])
        if sha256(path)!=r['sha256']:
            raise ValueError('Changed '+key+' evidence')
        packets[key]=load(path)
        if len(packets[key])!=r['columns']:
            raise ValueError('Changed native packet column coverage')
    if set(packets)!={'drive','sources','storage','workspace'}:
        raise ValueError('All four disjoint observation groups are required')
    time=packets['drive'][PISTON,'x']['time_s']
    validate_grid(time,0,20 if two_cycle else 10,.001)
    ab,_=resolve_domains(old_tl)
    properties={r['block_path']:r['parameters'] for r in old['settings_tables']}
    if any(not metadata_equal(properties[ab[b]],plan['fluid_settings']) for b in buffer):
        raise ValueError('New stocks do not share the frozen SE property domain')
    boundary=verified(Path(e['boundary']['path']),e['boundary']['sha256'])
    design_src=verified(base/'common_expansion_execution.json',plan['source_execution_sha256'])
    design=verified(Path(design_src['design_file']),design_src['design_sha256'])
    d=dict(model=MODEL,time=time,contract=c,options=options,tl=tl,thermal=thermal,native=packets['storage'],
        workspace=packets['workspace'],sources=packets['sources'],drive=packets['drive'],boundary=boundary,
        assignment=ab,parameters=properties,tables={n:energy_tables(p) for n,p in properties.items()},rate_limited=rate,precharge=precharge)
    return e,d,plan,init,design,[sorted(g) for g in new_liquid]


def scalar(data,block,name,unit):
    r=data['drive'][block,name];t=data['time']
    if not np.array_equal(r['time_s'],t) or r['values'].shape!=(len(t),1):
        raise ValueError('New piston or drive moved off the common scalar clock')
    compound={('bar*m^4*s/kg','m^3/s'):1e5,('bar^2*m^4*s/kg','W'):1e10,('kg*m^2/s^3','W'):1.}
    scale=compound.get((r['unit'],unit))
    if scale is not None:
        return scale*r['values'][:,0]
    return scalar_with_elastic_units(r['values'][:,0],r['unit'],unit)


def wall_balance(t,p,spring,wall,rate,damping,C,tau,p0,*,cold_start=True):
    dt=np.diff(t);dv=np.diff(wall)
    storage=.5*(spring[:-1]+spring[1:])*dv
    numerical=.5*dv**2/C
    dissipated=dt*damping[1:]
    row=dict(initial_offset_abs_m3=float(abs(wall[0])),minimum_damping_power_W=float(damping.min()),
        spring_pressure_equation_abs_max_Pa=float(abs(spring-p0-wall/C).max()),
        damping_rate_equation_abs_max_m3_s=float(abs(rate-(p-spring)*C/tau).max()),
        damping_power_equation_abs_max_W=float(abs(damping-(p-spring)*rate).max()),
        wall_BE_step_abs_residual_max_m3=float(abs(dv-dt*rate[1:]).max()),
        physical_damping_heat_inside_stock_J=float(dissipated.sum()),
        backward_euler_spring_work_defect_not_physical_heat_J=float(numerical.sum()),
        elastic_plus_damping_work_partition_max_error_J=float(abs(p[1:]*dv-storage-dissipated-numerical).max()))
    row['cold_zero_offset_applicable']=cold_start
    row['passive_wall_balance_pass']=((not cold_start or row['initial_offset_abs_m3']<=1e-14) and row['minimum_damping_power_W']>=-1e-12
        and row['spring_pressure_equation_abs_max_Pa']<=1e-3 and row['damping_rate_equation_abs_max_m3_s']<=1e-13
        and row['damping_power_equation_abs_max_W']<=1e-8 and row['wall_BE_step_abs_residual_max_m3']<=1e-14
        and row['elastic_plus_damping_work_partition_max_error_J']<=1e-8)
    return row


def compliant_terms(data,plan,init,*,cold_start=True,whole_cycle=True):
    t=data['time'];get=lambda n,u:scalar(data,PISTON,n,u)
    shaft=lambda n,u:scalar(data,DRIVE,n,u)
    x,v=get('x','m'),get('v','m/s')
    drive_v,drive_f=shaft('v','m/s'),shaft('f','N')
    openings=np.column_stack([shaft(f'opening{i}','1') for i in range(1,7)])
    requested=shaft('requested_speed','m/s')
    expected=interlocked_speed(requested,openings,plan['model_installed_valve_open_min'],plan['other_route_max'])
    power=-drive_f*drive_v
    table=energy_tables(plan['fluid_settings'])
    volumes,locals_,stocks,initial,drives=[],[],[],[],[]
    for j,side in enumerate('AB'):
        g=lambda name,unit:get(name+'_'+side,unit)
        T,p,M,E=(g(n,u) for n,u in (('T','K'),('p','Pa'),('stored_mass','kg'),('stored_energy','J')))
        V,q,Eel=(g(n,u) for n,u in (('volume','m^3'),('mdot','kg/s'),('elastic_energy','J')))
        w=g('work','W');incoming=g('Phi','W')+g('Q','W')+w
        t0,p0,m0,k,aux=(plan[key][j] for key in ('initial_temperature_K','initial_pressure_Pa','initial_mass_kg',
                                               'compliance_m3_Pa','old_auxiliary_capacity_J_K'))
        geometry=plan['cylinder_dead_volume_m3']+plan['piston_area_m2']*((plan['physical_maximum_stroke_m']-x) if j==0 else x)
        rate_info=data['rate_limited'];damper={};spring=p;wall=k*(p-p0)
        if rate_info is not None:
            spring,wall=g('spring_pressure','Pa'),g('wall_offset','m^3')
            damper=wall_balance(t,p,spring,wall,g('wall_rate','m^3/s'),g('damping_power','W'),k,rate_info['tau'],p0,
                                cold_start=cold_start)
        elasticity=plan['cases'][0]['charged_compliance_volume_m3'][j]+wall
        coordinates=np.column_stack((T,p));mass_law=table['rho'](coordinates)*(geometry+elasticity)
        energy_law=M*table['u'](coordinates)+.5*k*spring*spring+aux*(T-t0)
        name=PISTON+':'+side
        stocks.append(dict(path=name,kind='Compliant piston stock',basis='M*u + elastic preload-inclusive energy + prior auxiliary heat capacity',
            U=E,M=M,dE=np.diff(E),dM=np.diff(M),power=incoming,mdot=q))
        locals_.append(dict(path=name, **ledger(t,M,E,q,incoming),
            mass_definition_error_kg=float(abs(M-mass_law).max()),energy_definition_error_J=float(abs(E-energy_law).max()),
            volume_definition_error_m3=float(abs(V-geometry-elasticity).max()),
            elastic_pressure_work_error_J=float(abs(np.diff(Eel)-.5*(spring[:-1]+spring[1:])*np.diff(elasticity)).max()),
            elasticity_min_m3=float(elasticity.min()),isolated_heat_abs_max_W=float(abs(g('Q','W')).max()),
            pressure_min_max_Pa=[float(p.min()),float(p.max())],temperature_min_max_K=[float(T.min()),float(T.max())],**damper))
        if cold_start:
            locals_[-1].update(initial_pressure_error_Pa=float(abs(p[0]-p0)),
                initial_energy_error_J=float(abs(E[0]-init['initial_total_energy_J'][j])),
                initial_mass=compare_initial(M[0],m0),initial_temperature=compare_initial(T[0],t0))
            initial.append(dict(unit='K',path=name,**compare_initial(T[0],t0)))
        volumes.append(q/g('face_rho','kg/m^3'));drives.append(w)
    pos_error=float(abs(x-x[0]-np.r_[0.,np.cumsum(np.diff(t)*v[1:])]).max())
    motion=dict(x_end_m=float(x[-1]),max_travel_m=float(x.max()-x.min()),
        native_x_error_m=pos_error,
        max_physical_interlock_error_m_s=max(float(abs(expected-v).max()),float(abs(drive_v-v).max())),
        force_balance_max_N=float(abs(get('effort','N')+drive_f).max()),
        shaft_vs_chambers_max_W=float(abs(power-drives[0]-drives[1]).max()),
        drive_energy_signed_J=right_integral(t,power),drive_energy_positive_J=right_integral(t,np.maximum(power,0.)),
        phase_transition_interlock_verified_on_requested_actual_clocks=True)
    if whole_cycle:
        motion.update(stage2_sweep_mL=float(1e6*(x[5000]-x[3500])*plan['piston_area_m2']),
            stage4_sweep_mL=float(1e6*(x[8500]-x[10000])*plan['piston_area_m2']),
            forward_travel_error_m=float(abs(x[5000]-x[3500]-plan['request_travel_m'])),
            reverse_travel_error_m=float(abs(x[10000]-x[8500]+plan['request_travel_m'])))
    return stocks,locals_,initial,motion,power,openings,volumes


def stage_flow(data, core, stage_id, elapsed, *, completed=(1,2,3,4)):
    o=data['options'];v=o['validation'];b=o['branch'];t=data['time']
    sma=.5*(b['m_dot_sma_shex_kg_per_s']+b['m_dot_sma_the_kg_per_s'])
    se=.5*(b['m_dot_se_the_kg_per_s']+b['m_dot_se_chex_kg_per_s'])
    values=[signal(data,n)[:,0] for n in SE_INLETS]
    q_sma=signal(data,'mass_flow_sma_stage13_kgps')[:,0]
    cols=[];checks=[]
    for k,(a,z) in enumerate(WINDOWS,1):
        if k not in completed:
            continue
        is_sma=k in (1,3);target=sma if is_sma else se
        limit=1. if is_sma else v['se_settled_guard_s']+.001
        sig=q_sma if is_sma else values[0 if k==2 else 1]
        instantaneous=v['max_sma_settled_flow_relative_error'] if is_sma else v['max_se_settled_flow_relative_error']
        rms=None if is_sma else v['max_se_settled_flow_rms_relative_error']
        mask=core&(stage_id==k)&(elapsed>=limit)
        # Check the original floating-point ownership and also both exact grid endpoints.
        fixed=(t>=a+limit-1e-12)&(t<=z-b['stage_command_ramp_s']+1e-12)
        left=flow_metrics(sig,target,mask,-1 if is_sma else 1,instantaneous,rms)
        right=flow_metrics(sig,target,fixed,-1 if is_sma else 1,instantaneous,rms)
        if not is_sma:
            off=values[1 if k==2 else 0]
            cross=float(np.mean(abs(off[core&(stage_id==k)]))/se)
            cross_ok=cross<=v['max_cross_route_flow_fraction_of_target']
        else:
            cross=None;cross_ok=True
        q=all(r['direction_pass'] and r['instantaneous_target_pass'] and r.get('RMS_target_pass',True) for r in (left,right))
        checks.append(q and cross_ok)
        cols.append(dict(stage=k,measured_original_clock_gate=left,explicit_boundary_sample_gate=right,
                         settled_mean_abs_kg_s=float(abs(sig[mask]).mean()),
                         signed_stage_integral_kg=right_integral(t[round(1000*a):round(1000*z)+1],sig[round(1000*a):round(1000*z)+1]),
                         inactive_SE_route_relative=cross,local_flow_gate_pass=q and cross_ok))
    return cols,all(checks)


def rate_comparison(rate_info,flows,local,plan,observed_pass):
    differences=[]
    for group in ('measured_original_clock_gate','explicit_boundary_sample_gate'):
        for k in (1,3):
            old=rate_info['baseline']['settled_flow'][k][group];new=flows[k][group]
            if old['samples']!=new['samples'] or old['instantaneous_limit']!=new['instantaneous_limit'] or old['RMS_limit']!=new['RMS_limit']:
                raise ValueError('Flow comparison requires the same point ownership and gate thresholds')
            fields=('max_abs_relative_error','RMS_relative_error')
            differences.append(dict(clock=group,stage=k+1,baseline={key:old[key] for key in fields},
                rate_limited={key:new[key] for key in fields},both_improved=all(new[key]<old[key] for key in fields)))
    lo,hi=plan['design_corridor_Pa']
    P=[min(r['pressure_min_max_Pa'][0] for r in local),max(r['pressure_min_max_Pa'][1] for r in local)]
    design=lo<=P[0] and P[1]<=hi
    return dict(baseline_readback_sha256=rate_info['baseline_sha256'],time_constant_s=rate_info['tau'],
        two_blow_flow=differences,pressure_design_corridor_Pa=[lo,hi],observed_pressure_min_max_Pa=P,
        in_design_corridor=design,admitted_as_single_cycle_rate_intervention=(observed_pass and design
            and all(x['both_improved'] for x in differences)),
        geometry_or_1_7_utilization_changed=False,periodic_or_performance_qualified=False)


def precharge_motion_review(d,plan,body,motion,openings,face_volume,local):
    t=d['time'];requested=np.zeros_like(t);declared=np.zeros_like(openings);volumes=[]
    for j,profile in enumerate(body['velocity_programs']):
        local_time=t-profile['start_s'];a=int(round(profile['start_s']/.001));b=a+1500
        requested+=np.interp(local_time,profile['knot_local_time_s'],profile['requested_signed_velocity_m_s'],left=0.,right=0.)
        rise,fall=body['two_openings_s']
        command=np.clip(np.minimum(local_time/rise,(1.5-local_time)/fall),0.,1.)
        declared[:,3*j:3*j+3]=command[:,None]
        upstream=signal(d,SE_INLETS[j])[:,0];outward=-scalar(d,PISTON,'mdot_'+('A' if j==0 else 'B'),'kg/s')
        uvol=-1e6*right_integral(t[a:b+1],face_volume[j][a:b+1]);goal=body['nominal_bed_void_utilization_target_mL']
        volumes.append(dict(stage=profile['stage'],useful_supply_face_mL=uvol,whole_stage_bed_inlet_mass_g=1000.*right_integral(t[a:b+1],upstream[a:b+1]),
            whole_stage_bed_inlet_abs_peak_g_s=float(1000.*abs(upstream[a:b+1]).max()),
            actual_piston_port_abs_peak_g_s=float(1000.*abs(outward[a:b+1]).max()),
            port_vs_inlet_abs_max_kg_s=float(abs(upstream[a+1:b+1]-outward[a+1:b+1]).max()),
            useful_delivery_utilization=1.7*uvol/goal,registered_dose_mL=goal))
    error=float(abs(declared-openings).max());speed_error=float(abs(requested-scalar(d,DRIVE,'requested_speed','m/s')).max())
    p=[min(x['pressure_min_max_Pa'][0] for x in local),max(x['pressure_min_max_Pa'][1] for x in local)]
    # The 5 g/s and nominal dose are engineering projection comparisons, not the old settled mechanism gate.
    return dict(actual_max_valve_command_error=error,actual_request_error_m_s=speed_error,
        programmed_phase_mechanism_verified=error<=1e-8 and speed_error<=1e-10,
        observed_chamber_absolute_pressure_min_max_Pa=p,in_pressure_design_corridor=p[0]>=plan['design_corridor_Pa'][0] and p[1]<=plan['design_corridor_Pa'][1],
        mechanical_stop_m=body['physical_stroke_limit_m'],actual_max_shaft_travel_m=motion['max_travel_m'],
        actual_motion_inside_physical_stroke=motion['max_travel_m']<=body['physical_stroke_limit_m'],
        whole_blow_port_and_bed_delivery=volumes,both_dose_goals_met=all(v['useful_supply_face_mL']>=goal for v in volumes),
        diagnostic_5_g_s_full_blow_ceiling_met=all(max(v['actual_piston_port_abs_peak_g_s'],v['whole_stage_bed_inlet_abs_peak_g_s'])<=5. for v in volumes),
        projection_not_a_new_steady_gate=True)


def separated_budget(balance,bridge,pump,se_shaft):
    terms=balance['source_terms']
    exterior=sum(r['BE_net_input_J'] for r in terms if r['role'].startswith('external_'))
    native_pump=sum(r['BE_net_input_J'] for r in terms if r['role']=='native_pressure_source_thermal_input')
    latent=float(bridge['solid_mL_delta_phase_J'])
    return dict(external_thermal_sources_only_J=exterior,native_SMA_source_thermal_input_J=native_pump,
        supplemental_SMA_hydraulic_signed_work_J=pump[0]['hydraulic_work_signed_J'],
        actual_SE_shaft_signed_work_J=se_shaft,internal_constitutive_heat_J=bridge['native_constitutive_heat_BE_J'],
        expanded_sensible_liquid_and_elastic_inventory_change_J=balance['endpoint_energy_change_J'],
        solid_chemical_inventory_change_J=-latent,
        conserved_expanded_thermal_endpoint_residual_J=exterior+native_pump+se_shaft-balance['endpoint_energy_change_J']+latent,
        SMA_hydraulic_work_not_counted_as_heat_from_an_unpowered_source=True,
        no_external_COP_or_complete_mechanical_first_law_claim=True)


def routed_initial_budget(initial, design, routed, stocks, additional_chambers=()):
    budget=design['initialization_admission']
    T=[r for r in initial if r['unit']=='K']
    sites={r['block_path'] for r in routed['routes']}
    count=98+len(additional_chambers)
    # Native public target paths are model-relative, unlike inventory block paths.
    names={r['path'].rsplit('/',1)[0].removeprefix(MODEL+'/') for r in T}
    added={p.removeprefix(MODEL+'/') for p in additional_chambers}
    if (routed['schema']!='ecc_sma_routed_inventory_cold_prefix_v1' or len(sites)!=2
            or len(T)!=count or len({r['path'] for r in T})!=count or set(stocks)!=sites
            or not added.issubset(names)
            or budget['authorizes_long_chain_seed']):
        raise ValueError('Incorrect coverage of the routed cold inventory')
    mass=sum(float(x['M'][0]) for x in stocks.values())
    energy=sum(float(x['U'][0]) for x in stocks.values())
    error_mass=abs(mass-routed['actual_common_mass0_kg'])
    error_E=abs(energy-routed['actual_common_E0_J'])
    error_T=max(r['abs_error'] for r in T)
    gates={f'all_{count}_initial_temperatures':error_T<=budget['temperature_budget_K']}
    gates.update(matched_common_mass=error_mass<=budget['common_mass_budget_kg'],
               matched_common_expanded_energy=error_E<=budget['common_expanded_energy_budget_J'])
    return dict(budget=budget,checks=gates,pass_=all(gates.values()),temperature_count=len(T),
                maximum_initial_temperature_error_K=error_T,combined_initial_mass_kg=mass,
                combined_initial_expanded_energy_J=energy,combined_initial_mass_error_kg=error_mass,
                combined_initial_expanded_energy_error_J=error_E,not_strict_coordinate_equivalence=True,
                not_a_long_chain_seed=True)


def evaluate_cycle(e,d,plan,init,design,liquid,*,cold_start,expected_hex_routes=None,routed=None,
                   additional_endpoint_chambers=()):
    t=d['time'];o=d['options'];v=o['validation']
    rows=storage(d);stock,local,new_initial,motion,power,openings,face_volume=compliant_terms(d,plan,init,cold_start=cold_start)
    sma=[r for r in rows if r['kind'] in ('Endpoint Buffer','Endpoint Chamber')]
    sma_local=[dict(path=r['path'],**ledger(t,r['M'],r['U'],r['mdot'],r['power'])) for r in sma]
    added=set(additional_endpoint_chambers)
    if len(added)!=len(additional_endpoint_chambers) or (added and routed is None):
        raise ValueError('Additional endpoint chambers require a separate routed inventory contract')
    if routed is None and len(sma)!=3:
        raise ValueError('The two retained SMA chambers and common buffer are required')
    if routed is not None:
        extra={r['block_path'] for r in routed['routes']}
        if (len(extra)!=2 or len(sma)!=4+len(added) or added & extra
                or not (extra|added).issubset({x['path'] for x in sma})
                or any(r['kind']!='Endpoint Chamber' for r in sma)):
            raise ValueError('The two retained SMA chambers and both separate routed stocks are required')
    initial_budget=None;old_initial=[]
    if cold_start:
        old_initial=[dict(path=r['path'],unit=r['unit'],priority=r['priority'],
                          **compare_initial(initial_target_value(d,r),r['value'])) for r in e['retained_public_targets']]
        if routed is None:
            sma_comp=next(row for row in sma if row['path']==MODEL+'/'+design['compensator']['block_name'])
            initial_budget=bounded_initial_review(old_initial+new_initial,design,sma_comp['U'][0])
        else:
            for x in routed['routes']:
                p=x['block_path']
                old_initial.append(dict(path=p+'/T_I',unit='K',priority='High',
                    **compare_initial(native_value(d,p,'T_I','K')[0],x['T0_K'])))
            initial_budget=routed_initial_budget(old_initial+new_initial,design,routed,
                {r['path']:r for r in sma if r['path'] in extra},additional_endpoint_chambers)
    boundary=sources(d,expected_roles=SE_SOURCE_ROLES)
    pump=engineering_pumps(d,0,10,expected_count=1)
    pump_path=pump[0]['source_path']
    labels={key:i for i,n in enumerate(liquid) for key in n}
    pump_pressure=[]
    for r in d['contract']['pump_pressure_contract']['probes']:
        if MODEL+'/'+r['source_block']!=pump_path:
            continue
        face=r['source_port_name']
        if labels[pump_path+':'+face]!=labels[MODEL+'/'+r['sensor_block']+':A']:
            raise ValueError('SMA pressure probe moved to a different fluid face')
        a=convert(signal(d,r['workspace_variable'])[:,0],r['unit'],'Pa')
        bounds=[1e6*v['minimum_valid_liquid_pressure_MPa'],1e6*v['max_sma_water_pressure_MPa']]
        pump_pressure.append(dict(face=face,min_Pa=float(a.min()),max_Pa=float(a.max()),bounds_Pa=bounds,
                                  in_original_pressure_limits=bool(a.min()>=bounds[0] and a.max()<=bounds[1])))
    if {r['face'] for r in pump_pressure}!={'A','B'} or len(pump_pressure)!=2:
        raise ValueError('Incomplete SMA pump face observations')
    heat_bridge=mechanical_bridge(d,boundary,0,10)
    boundary.append(dict(path=DRIVE,kind='mechanical shaft',sign=1,
                         rule='actual -f*v into common piston; elastic work is stored, not an extra source',
                         role='SE_measured_external_mechanical_shaft',power=power))
    balance=balance_window(d,rows+stock,boundary,0,10)
    energy=separated_budget(balance,heat_bridge,pump,motion['drive_energy_signed_J'])
    cycle,stage,elapsed=stage_coordinates(t,o)
    core=(cycle==1)&(elapsed>=o['branch']['stage_command_ramp_s'])&(
        elapsed<=np.asarray(o['schedule']['stage_durations_s']).ravel()[stage-1]-o['branch']['stage_command_ramp_s'])
    flows,flow_ok=stage_flow(d,core,stage,elapsed)
    c=signal(d,'ECC_constitutive21_output')
    x_phase=c[:,42:84]
    phase_mean=np.stack([x_phase[:,:21].mean(1),x_phase[:,21:].mean(1)],axis=-1)
    phase=dict(phase_range=[float(x_phase.min()),float(x_phase.max())],mean_bed_swings=np.ptp(phase_mean,axis=0).tolist(),
        mean_bed_phase_at_boundaries=phase_mean[[0,3500,5000,8500,10000]].tolist(),
        start_end_max_node_change=float(abs(x_phase[-1]-x_phase[0]).max()),
        bounds_pass=bool(((x_phase>=-1e-9)&(x_phase<=1+1e-9)).all()))
    metric=exchanger_metrics(d,0,10,expected_routes=expected_hex_routes)
    mass_error=abs(balance['endpoint_fluid_mass_change_kg'])
    expected_volume=plan['geometric_full_sweep_m3']
    actual_volume=motion['stage2_sweep_mL']*1e-6
    ratio=expected_volume/actual_volume
    properties=all(row['elasticity_min_m3']>0 and row['pressure_min_max_Pa'][0]>=plan['pressure_domains_Pa'][0]
                   and row['pressure_min_max_Pa'][1]<=plan['pressure_domains_Pa'][1] for row in local)
    product=all(row['mass_definition_error_kg']<=1e-15 and row['energy_definition_error_J']<=1e-8
                and row['isolated_heat_abs_max_W']<=1e-10 and row['elastic_pressure_work_error_J']<=1e-8 for row in local)
    checks=dict(original_settled_flow_limits=flow_ok,phase_bounds=phase['bounds_pass'],
        phase_swing_targets=phase['mean_bed_swings'][0]>=v['min_sma_phase_swing'] and
                            phase['mean_bed_swings'][1]>=v.get('min_se_phase_swing',.99),
        piston_properties_and_volume=properties,retained_and_new_local_inventory_equations=(
            product and all(r['mass_closure_pass'] and r['energy_closure_pass'] for r in local+sma_local)),
        shaft_and_interlock=motion['max_physical_interlock_error_m_s']<=1e-11 and
            max(motion[n] for n in ('native_x_error_m','forward_travel_error_m','reverse_travel_error_m'))<=1e-9 and
            motion['force_balance_max_N']<=1e-8 and motion['shaft_vs_chambers_max_W']<=1e-8,
        two_SMA_pump_faces_and_four_HEX_directions=all(r['in_original_pressure_limits'] for r in pump_pressure)
            and all(r['settled_route_direction_pass'] for r in metric['channels'].values()),
        global_port_mass_closure=balance['closed_fluid_port_mass_sum_max_abs_kg_s']<=1e-15 and mass_error<=1e-15,
        global_port_source_identity=balance['source_component_identity_max_abs_W']<=1e-8,
        global_expanded_thermal_endpoint=abs(energy['conserved_expanded_thermal_endpoint_residual_J'])<=1e-8,
        constitutive_force_displacement=heat_bridge['force_and_displacement_checks_pass'])
    if cold_start:
        checks.update(bounded_native_cold_coordinate_budget=initial_budget['pass_'],
                      new_stock_initial_mass=all(r['initial_mass']['within_strict_comparison'] for r in local))
    rate=d['rate_limited']
    if rate is not None:
        checks['two_independent_passive_wall_balances']=all(r['passive_wall_balance_pass'] and r['volume_definition_error_m3']<=1e-13
                                                          for r in local)
    hardware=None
    if d['precharge'] is not None:
        hardware=precharge_motion_review(d,plan,d['precharge'],motion,openings,face_volume,local)
        checks['real_phase_synchronous_valves_request_and_travel']=hardware['programmed_phase_mechanism_verified'] and hardware['actual_motion_inside_physical_stroke']
    record=dict(retained_CVs=len(rows),new_distinct_CVs=2,cold_coordinate_checks_applicable=cold_start,
        check_results=checks,failed_checks=[k for k,q in checks.items() if not q],
        observed_scope_pass=all(checks.values()),original_flow_limits_pass=flow_ok,
        bounded_initial_review=initial_budget,retained_initial_coordinates=old_initial,new_stock_ledgers=local,SMA_stock_ledgers=sma_local,
        fluid_mass_endpoint_error_kg=mass_error,native_balance=balance,energy_boundaries=energy,SMA_engineering_pump=pump,
        SMA_pressure_faces=pump_pressure,SE_actual_shaft=motion,SE_face_stage_volumes_mL={
            str(k+1):[1e6*right_integral(t[round(1000*a):round(1000*b)+1],v[round(1000*a):round(1000*b)+1]) for v in face_volume]
            for k,(a,b) in enumerate(WINDOWS)},phase=phase,settled_flow=flows,transient_EQ9_EQ10=metric,
        geometric_stroke_contract=dict(nominal_utilization=1.7,registered_geometry_limit_mL=1e6*expected_volume,
            observed_utilization=1.7/ratio,height_multiplier_for_full_sweep=ratio,not_a_pressure_or_flow_prediction=True))
    if rate is not None and hardware is None:
        record['rate_intervention_comparison']=rate_comparison(rate,flows,local,plan,all(checks.values()))
    if hardware is not None:
        hardware['diagnostic_capacity_conditions_met']=all(checks.values()) and all(hardware[k] for k in (
            'in_pressure_design_corridor','both_dose_goals_met','diagnostic_5_g_s_full_blow_ceiling_met'))
        record['matched_precharge_and_phase_program']=hardware
    return record,(stage,phase_mean,power)


def write_cycle_signals(w,d,plot_columns):
    stage,phase_mean,power=plot_columns
    with w.open('x',encoding='utf-8',newline='') as out:
        writer=csv.writer(out);writer.writerow(('time_s','stage','x_m','p_A_Pa','p_B_Pa','T_A_K','T_B_K','SMA_xM','SE_xM',
            'SE_2_kg_s','SE_4_kg_s','SMA_kg_s','SE_shaft_W'))
        traces=(scalar(d,PISTON,k,u) for k,u in (('x','m'),('p_A','Pa'),('p_B','Pa'),('T_A','K'),('T_B','K')))
        writer.writerows(zip(d['time'],stage,*traces,*phase_mean.T,*(signal(d,n)[:,0] for n in SE_INLETS),
                             signal(d,'mass_flow_sma_stage13_kgps')[:,0],power))


def examine(execution,digest,contract_file,output):
    e,d,plan,init,design,liquid=load_cycle(execution,digest,contract_file)
    record,plot_columns=evaluate_cycle(e,d,plan,init,design,liquid,cold_start=True)
    output.mkdir(parents=True)
    w=output/'window_signals.csv';write_cycle_signals(w,d,plot_columns)
    record.update(schema='ecc_se_continuous_c1_independent_readback_v1',execution_sha256=digest,contract_sha256=e['contract_sha256'],
        audit_sha256=sha256(Path(__file__)),C1_observed_scope_pass=record.pop('observed_scope_pass'),
        C1_completed_with_original_flow_limits=record.pop('original_flow_limits_pass'),
        C1_transient_EQ9_EQ10=record.pop('transient_EQ9_EQ10'),restart_eligible=False,full_device_mechanism_gate_released=False,
        periodic_gate_evaluated=False,Table4_eligible=False,phase_terminal_single_cycle_difference_is_not_same_phase_periodicity=True,
        figure_source_csv_sha256=sha256(w))
    hardware=record.get('matched_precharge_and_phase_program')
    if hardware is not None:
        hardware['C1_diagnostic_capacity_conditions_met']=hardware.pop('diagnostic_capacity_conditions_met')
    write(output/'continuous_C1_review.json',record)
    return record


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execution',type=Path,required=True);p.add_argument('--sha256',required=True)
    p.add_argument('--contract',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    result=examine(a.execution,a.sha256,a.contract,a.output)
    print({k:result[k] for k in ('C1_observed_scope_pass','failed_checks','energy_boundaries','geometric_stroke_contract')})
