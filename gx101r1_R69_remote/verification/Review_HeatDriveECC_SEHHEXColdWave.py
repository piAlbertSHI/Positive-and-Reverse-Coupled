"""Audit the split native cold window without granting any full-cycle gate."""
import argparse
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import balance_window, engineering_pumps, mechanical_bridge, signal, sources, storage
from Analyze_HeatDriveECC_EndpointInventoryProbe import initial_target_value
from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CommonExpansionCold import bounded_initial_review
from Review_HeatDriveECC_SECompliantCycle import (DRIVE, PISTON, SE_SOURCE_ROLES, check_producer, load_cycle,
                                                scalar, separated_budget)
from Review_HeatDriveECC_SEPrechargedRestoreProbe import GROUPS, checked_slice, compare_packet
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256


def accept_witness(path,digest,parent):
    if path.resolve().parent!=parent.resolve() or sha256(path)!=digest:
        raise ValueError('Substituted cold waveform observation')


def link_ledger(d, energy, temperature, heat):
    t=d['time'];dt=np.diff(t)
    if (temperature.shape!=(len(t),2) or heat.shape!=(len(t),3) or
            not np.isfinite(temperature).all() or not np.isfinite(heat).all()):
        raise ValueError('Invalid shared thermal boundary trace')
    residual=energy*np.diff(temperature[:,1])+dt*heat[1:].sum(1)
    return dict(cumulative_residual_J=float(residual.sum()),maximum_absolute_step_error_J=float(abs(residual).max()),
                same_tick_side_temperature_difference_K=float(abs(temperature[:,0]-temperature[:,1]).max()))


def piston_ledgers(d,plan):
    t=d['time'];pistons=[];cold=[]
    for i,side in enumerate('AB'):
        g=lambda k,u:scalar(d,PISTON,k+'_'+side,u)
        p=g('p','Pa');M=g('stored_mass','kg');E=g('stored_energy','J');T=g('T','K')
        mdot=g('mdot','kg/s');power=g('Phi','W')+g('Q','W')+g('work','W')
        initial_mass=compare_initial(M[0],plan['initial_mass_kg'][i])
        pistons.append(dict(side=side,**ledger(t,M,E,mdot,power),
            pressure_within_original_property_domain=bool(p.min()>=plan['pressure_domains_Pa'][0] and
                                                         p.max()<=plan['pressure_domains_Pa'][1]),
            initial_mass=initial_mass,temperature_range_K=[float(T.min()),float(T.max())]))
        cold.append(dict(path=PISTON+':'+side,unit='K',**compare_initial(T[0],plan['initial_temperature_K'][i])))
        pistons[-1]['local_isolated_heat_max_W']=float(abs(g('Q','W')).max())
    return pistons,cold


def run(a):
    e=verified(a.execution,a.execution_sha256)
    if (e['schema']!='ecc_se_hhex_wave_cold_execution_v1' or not e['collection_complete'] or
            not e['physical_simulation_completed'] or e['used_complete_operating_point'] or e['window_s']!=[0,.2] or
            e['used_C200_or_C2_terminal_state'] or e['production_recovery_allowed'] or
            sha256(Path(e['model_path']))!=e['model_sha256'] or sha256(REPO/'heatdrive_ecc_coupled_se21.slx')!=e['protected_model_sha256']):
        raise ValueError('Not the completed independent native HHEX short window')
    for name,k in (('Run_HeatDriveECC_SEPrechargedRestoreProbe.m','producer_sha256'),
                   ('Run_HeatDriveECC_SEHHEXColdWave.m','hhex_helper_sha256'),
                   ('Capture_HeatDriveECC_SECyclePackets.m','collector_sha256')):
        check_producer(name,e['execution_commit'],e[k])
    wave=e['hhex_wave']; edge=wave['topology_change']; trial=wave['trials'][-1]
    if (wave['full_cycle_executed'] or len(wave['trials'])!=1 or not wave['converged_and_retained'] or
            not trial['energy_converged'] or not edge['two_native_solvers_requested'] or edge['model_file_saved']):
        raise ValueError('Require the admitted residual-corrected measurement, not the rejected trials')
    ref_path=REPO/'outputs_storage_audit/SE_continuous_C2_20261118/round_storage_closeout/continuous_C2_execution.json'
    config=REPO/'outputs_storage_audit/SE_continuous_C2_20261118/preregistered_native_C2.json'
    ref,d,plan,_,design,_=load_cycle(ref_path,e['reference_execution_sha256'],config,two_cycle=True)
    if ref['model_sha256']!=e['model_sha256'] or e['absolute_command_horizons_s']!=ref['two_cycle_program']['existing_input_horizons_s']:
        raise ValueError('Physical configuration or existing input horizons changed')
    t=np.arange(201)*.001; hhex=edge['removed_stock']; changed={(hhex,'T'),(hhex,'Q')}
    comparison={}; groups={}; parent=Path(trial['interface_trace']['path']).parent
    if parent.resolve().parent!=a.execution.resolve().parent:raise ValueError('Invalid trial directory')
    if set(wave['packets'])!=set(GROUPS):raise ValueError('Incomplete native capture')
    for key,role in (('storage','native'),('sources','sources'),('workspace','workspace'),('drive','drive')):
        witness=wave['packets'][key]; f=Path(witness['path']);accept_witness(f,witness['sha256'],parent)
        obs=load(f); old=d[role]
        retired=changed if key=='storage' else set()
        if obs.keys()!=old.keys()-retired or len(obs)!=witness['columns']:
            raise ValueError('All cold observation identities except the external HHEX stock must survive')
        comparison[key]=compare_packet({n:v for n,v in old.items() if n not in retired},obs,0,200)
        groups[role]={n:dict(v,time_s=t) for n,v in obs.items()}
    w=trial['interface_trace'];f=Path(w['path']);accept_witness(f,w['sha256'],parent)
    s=loadmat(f,simplify_cells=True);checked_slice(s['t'],0,200)
    C=wave['single_external_storage_J_K']; interface=link_ledger(d=dict(time=t),energy=C,temperature=s['T'],heat=s['Q'])
    src_err=float(abs(np.column_stack((s['Q'][:,0],s['Q'][:,1:].sum(1)))-s['src']).max())
    interface['max_measured_two_side_power_error_W']=src_err
    interface['max_native_HHEX_temperature_difference_K']=float(abs(s['T'][:,1]-d['native'][hhex,'T']['values'][:201,0]).max())
    native_phase=signal(d,'ECC_constitutive21_output')[:201,42:84]
    bound=wave['original_source_boundary']; bp=Path(bound['path']);accept_witness(bp,bound['sha256'],parent)
    d.update(groups,time=t,boundary=verified(bp,bound['sha256']))
    # Keep this audited bookkeeping row separate in the evidence, not as a native leaf claim.
    d['native'][hhex,'T']=dict(time_s=t,values=s['T'][:,1:2],unit='K')
    d['native'][hhex,'Q']=dict(time_s=t,values=-s['Q'].sum(1,keepdims=True),unit='W')
    raw_storage=storage(d);pistons,cold=piston_ledgers(d,plan)
    retained=[dict(path=x['path'],unit=x['unit'],**compare_initial(initial_target_value(d,x),x['value']))
              for x in ref['retained_public_targets']]
    common,=(k for k in raw_storage if k['path'].endswith('/SMACommonCompensator'))
    initial=bounded_initial_review(retained+cold,design,common['U'][0])
    local={x['path']:ledger(t,x['M'],x['U'],x['mdot'],x['power']) for x in raw_storage
           if x['kind'] in ('Endpoint Buffer','Endpoint Chamber')}
    moving=[];shaft=-scalar(d,DRIVE,'v','m/s')*scalar(d,DRIVE,'f','N')
    for side in 'AB':
        g=lambda k,u:scalar(d,PISTON,k+'_'+side,u)
        M=g('stored_mass','kg');U=g('stored_energy','J')
        moving.append(dict(path=PISTON+':'+side,kind='Compliant piston stock',basis='measured liquid, elastic and auxiliary storage',
            M=M,U=U,dM=np.diff(M),dE=np.diff(U),power=g('Phi','W')+g('Q','W')+g('work','W'),mdot=g('mdot','kg/s')))
    boundary=sources(d,expected_roles=SE_SOURCE_ROLES);mech=mechanical_bridge(d,boundary,0,.2)
    boundary.append(dict(path=DRIVE,kind='mechanical shaft',sign=1,rule='actual -f*v',role='SE_measured_external_mechanical_shaft',power=shaft))
    balances=balance_window(d,raw_storage+moving,boundary,0,.2)
    pumps=engineering_pumps(d,0,.2,expected_count=1)
    energy=separated_budget(balances,mech,pumps,float(np.dot(np.diff(t),shaft[1:])))
    current_phase=signal(d,'ECC_constitutive21_output')[:,42:84]
    checks=dict(original_cold_temperature_and_compensator_budget=initial['pass_'],
        original_piston_initial_mass=all(r['initial_mass']['within_strict_comparison'] for r in pistons),
        retained_dynamic_inventory_ledgers=all(r['mass_closure_pass'] and r['energy_closure_pass']
                                               for r in [*pistons,*local.values()]),
        original_piston_pressure_domain=all(r['pressure_within_original_property_domain'] for r in pistons),
        original_force_and_displacement=mech['force_and_displacement_checks_pass'],
        original_phase_bounds=bool(((current_phase>=-1e-9)&(current_phase<=1+1e-9)).all()),
        original_port_mass_identity=balances['closed_fluid_port_mass_sum_max_abs_kg_s']<=1e-15 and
                                    abs(balances['endpoint_fluid_mass_change_kg'])<=1e-15,
        original_component_source_identity=balances['source_component_identity_max_abs_W']<=1e-8,
        original_extended_global_energy_balance=abs(energy['conserved_expanded_thermal_endpoint_residual_J'])<=1e-8,
        synchronous_interface_readback=abs(interface['cumulative_residual_J'])<=1e-8 and
            interface['maximum_absolute_step_error_J']<=1e-8 and src_err<=1e-8)
    write(a.output,dict(schema='ecc_se_hhex_cold_wave_readback_v1',producer=info(Path(__file__)),
        source=info(a.execution,a.execution_sha256),original_reference=info(ref_path,e['reference_execution_sha256']),
        window_s=[0,.2],sample_count=201,typed_source_roles_exclude_internal_HHEX_exchange=True,
        native_physical_stock_count=len(raw_storage)+len(moving)-1,external_ledger_stock_count=1,beginning_temperature_checks=initial,
        piston_ledgers=pistons,other_local_ledgers=local,hhex=interface,original_native_short_trace_comparison=comparison,
        maximum_constitutive_phase_difference=float(abs(current_phase-native_phase).max()),
        reported_tolerance_gates=checks,short_scope_subchecks_pass=all(checks.values()),
        aggregate_balances=balances,expanded_thermal_account=energy,full_cycle_gates_evaluated=False,
        full_cycle_performance_equivalence=False,periodic_state_verified=False,production_recovery_allowed=False,table4_eligible=False))
    print(f'FINAL_JSON={a.output.resolve()} SHA256={sha256(a.output)} SHORT_SCOPE_PASS={all(checks.values())}')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execution',type=Path,required=True);p.add_argument('--execution-sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    run(p.parse_args())
