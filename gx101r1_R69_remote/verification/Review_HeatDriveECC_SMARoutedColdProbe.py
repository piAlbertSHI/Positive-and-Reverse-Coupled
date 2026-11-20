"""Audit the actual cold SMA two-route intervention over the registered prefix."""
import argparse
import hashlib
from pathlib import Path
import subprocess

import numpy as np

from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J, MASS_ATOL_KG
from Audit_HeatDriveECC_NativeAccumulation import ENERGY_ATOL_J_KG, energy_tables
from Audit_HeatDriveECC_SMAInlineCompliance import wall_load_energy
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Audit_HeatDriveECC_TLDomainInventory import DENSITY_ATOL_KG_M3
from HeatDriveECC_TraceColumns import load
from Prepare_HeatDriveECC_SMARoutedInventory import DT, MODEL, STOP_TICKS
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer
from Review_HeatDriveECC_SESharedPistonFixture import native_scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, protected_inputs, sha256, verify_protected


COMPONENT='verification/simscape_SMA_routed/+ecc_sma_routed/routed_inventory.ssc'


def connected_nets(topology):
    return {frozenset(g) for g in wire_nets(topology,**LIQUID_WIRE) if len(g)>1}


def check_wiring(d, original, specimen):
    expected=connected_nets(original)
    key=d['retired']+':A'
    common,=(g for g in expected if key in g)
    expected.remove(common)
    expected.add(common-{key})
    for r in d['routes']:
        before=frozenset(r['original_full_net'])
        expected.remove(before)
        expected.add((before-{r['valve_port']})|{r['block_path']+':A'})
        expected.add(frozenset((r['valve_port'],r['block_path']+':B')))
    if expected!=connected_nets(specimen):
        raise ValueError('Current full typed network differs from the registered three changes')


def observed(p,record):
    path=Path(record['path'])
    if sha256(path)!=record['sha256'] or (p is not None and path.resolve().parent!=p.resolve()):
        raise ValueError('Changed observation dependency')
    packet=load(path)
    if len(packet)!=record['columns']:
        raise ValueError('Observation count mismatch')
    return packet


def read_trace(packet,path,key,unit,t):
    row=packet[path,key]
    n=len(t)
    if (row['values'].shape[0]<n or not np.allclose(row['time_s'][:n],t,rtol=0,atol=8*np.spacing(max(1.,t[-1])))):
        raise ValueError(f'Wrong native observation clock: {path}/{key}')
    y=row['values'][:n,:]
    return y if unit=='model-signal' else native_scalar(y[:,0],row['unit'],unit)


def peak(values):
    return float(np.max(abs(values)))


def merged_route_heat(t, route, tube, stock, *, shared_face='A'):
    """Join the two measured CVs, cancelling their actual common liquid face."""
    assert len(t)>1
    integrate=lambda q: float(np.diff(t)@q[1:])
    outside=other_face(shared_face)
    common=tube['Phi_'+shared_face]+stock['Phi_'+shared_face]
    cut=stock['Phi_'+outside]+tube['Phi_'+outside]
    routed=tube['Phi_A']+tube['Phi_B']+tube['Q_H']
    return dict(tag=route, merged_external_enthalpy_J=integrate(cut),
                HEX_wall_to_liquid_J=integrate(tube['Q_H']),
                HX_advective_plus_wall_J=integrate(routed),
                stock_advective_plus_wall_J=integrate(stock['Phi_A']+stock['Phi_B']+stock['Q_H']),
                merged_total_port_input_J=integrate(cut+tube['Q_H']+stock['Q_H']),
                common_face_energy_rate_max_W=peak(common),
                not_independent_full_plant_first_law=True)


def other_face(shared_face):
    if shared_face not in ('A','B'):
        raise ValueError('A signed stock/exchanger comparison needs a physical A or B face')
    return 'B' if shared_face=='A' else 'A'


def read_stock(t, r, table, get, *, shared_face='A'):
    other_face(shared_face)
    p=r['block_path']
    P,T,V,dV,M,E,U,W,A=(get(p,k,u) for k,u in (('p_I','Pa'),('T_I','K'),('volume','m^3'),
        ('wall_offset','m^3'),('stored_mass','kg'),('stored_energy','J'),('fluid_energy','J'),
        ('wall_load_energy','J'),('auxiliary_energy','J')))
    rh,u,mdA,mdB,phiA,phiB,Q=(get(p,k,u) for k,u in (('rho_I','kg/m^3'),('u_I','J/kg'),
        ('mdot_A','kg/s'),('mdot_B','kg/s'),('Phi_A','W'),('Phi_B','W'),('Q_H','W')))
    rho=table['rho']((T,P));liquid_u=table['u']((T,P))
    hx=r['pipe_temperature_proxy_path']
    p0,V0,C=r['p0_Pa'],r['nominal_volume_m3'],r['compliance_m3_Pa']
    errors=dict(rho=peak(rh-rho),u=peak(u-liquid_u),mass=peak(M-rho*V),
        wall_law_m3=peak(dV-C*(P-p0)),volume_m3=peak(V-V0-dV),
        U=peak(U-M*liquid_u),W=peak(W-wall_load_energy(p0,dV,C)),
        C_aux=peak(A-r['auxiliary_capacity_J_K']*(T-r['auxiliary_T_reference_K'])),
        E=peak(E-U-W-A-r['frozen_preload_datum_J']),
        wall_work=peak(np.diff(W)-.5*(P[:-1]+P[1:])*np.diff(V)),
        HX_shared_face_mdot=peak((mdA if shared_face=='A' else mdB)+get(hx,'mdot_'+shared_face,'kg/s')),
        HX_shared_face_Phi=peak((phiA if shared_face=='A' else phiB)+get(hx,'Phi_'+shared_face,'W')),closed_H=peak(Q))
    law_ok=(errors['rho']<=DENSITY_ATOL_KG_M3 and errors['u']<=ENERGY_ATOL_J_KG and
            errors['mass']<=MASS_ATOL_KG and max(errors[k] for k in ('wall_law_m3','volume_m3'))<=1e-18 and
            max(errors[k] for k in ('U','W','C_aux','E','wall_work'))<=ENERGY_ATOL_J)
    b=ledger(t,M,E,mdA+mdB,phiA+phiB+Q)
    cuts_pass=errors['HX_shared_face_mdot']<=1e-11 and errors['HX_shared_face_Phi']<=1e-8 and errors['closed_H']<=1e-10
    ranges=lambda x:[float(np.min(x)),float(np.max(x))]
    rec=dict(tag=r['tag'],pressure_Pa=ranges(P),temp_K=ranges(T),volume_mL=ranges(V*1e6),
        volume_positive=bool(np.all(V>0)),law_pass=law_ok,linked_port_pass=cuts_pass,
        ledger=b,component_errors=errors,temperature0=compare_initial(T[0],r['T0_K']),
        mass0=compare_initial(M[0],r['mass0_kg']),expanded_E0=compare_initial(E[0],r['E0_J']),
        signed_A_volume_mass_integral_kg=float(DT*mdA[1:].sum()),mdot_A_range_kg_s=ranges(mdA),
        signed_A_enthalpy_J=float(DT*phiA[1:].sum()),expanded_E_change_J=float(E[-1]-E[0]))
    leaves=('Phi_A','Phi_B','Q_H')
    combo=merged_route_heat(t,r['tag'],{k:get(hx,k,'W') for k in leaves},dict(zip(leaves,(phiA,phiB,Q))),
                           shared_face=shared_face)
    if shared_face!='A':
        combo['stock_and_HX_common_liquid_face']=shared_face
    return rec,(M,E,P),combo


def main(a):
    design=verified(a.design,a.design_sha256)
    e=verified(a.execution,a.execution_sha256)
    e_sha=design['reference']['sha256']
    ref=verified(REPO/design['reference']['path'],e_sha)
    evidence=design['sources']
    root=a.execution.parent
    if (e['schema']!='ecc_sma_routed_inventory_cold_prefix_execution_v1'
            or e['registration_sha256']!=a.design_sha256 or e['reference_execution_sha256']!=e_sha
            or e['full_state_imported_or_saved'] or e['Table4_eligible'] or e['restart_eligible']
            or not e['root_liquid_nets_match_registered_intervention'] or not e['collection_complete']
            or not e['physics_completed'] or e['simulation_calls']!=1 or e['window_s']!=[0.,STOP_TICKS*DT]
            or e['numerics']['after']!=ref['execution_numerics'] or e['material_law_changed']
            or e['control_program_changed'] or e['solver_event']!='ReachedStopTime'):
        raise ValueError('Not a matched completed native prefix')
    check_producer('Run_HeatDriveECC_SMARoutedColdProbe.m',e['execution_commit'],e['producer_sha256'])
    buf=subprocess.check_output(['git','-C',str(REPO.parent),'show',f'{e["execution_commit"]}:gx101r1_R69_remote/{COMPONENT}'])
    if hashlib.sha256(buf).hexdigest().upper()!=e['component_source_sha256']:
        raise ValueError('Changed native equations')
    model=Path(e['model_path'])
    if model.resolve().parent!=root.resolve() or sha256(model)!=e['model_sha256']:
        raise ValueError('Only a verified isolated specimen is eligible')
    topo=verified(Path(e['topology']['path']),e['topology']['sha256'])
    check_wiring(design,verified(Path(ref['topologies']['tl_path']),ref['topologies']['tl_sha256']),topo)
    old=verified(REPO/evidence['old_inventory']['path'],evidence['old_inventory']['sha256'])
    bound=verified(REPO/evidence['original_bounds']['path'],evidence['original_bounds']['sha256'])
    table=energy_tables(next(r['parameters'] for r in ref['control_volumes']['settings_tables']
                             if r['block_path']==bound['geometry']['fluid_settings']))
    full=observed(root,e['packet'])
    former=observed(None,ref['packets']['workspace'])
    original_storage=observed(None,ref['packets']['storage'])
    original_pump=observed(None,ref['packets']['sources'])
    t=np.arange(STOP_TICKS+1)*DT
    if any(len(x['time_s'])!=len(t) for x in full.values()):
        raise ValueError('Require all 501 actual prefix observations, no interpolation')
    get=lambda p,k,u: read_trace(full,p,k,u,t)
    obs=lambda pack,p,k,u: read_trace(pack,p,k,u,t)
    left,right=design['pressure_design']['original_pressure_box_Pa']
    ranges=lambda x:[float(np.min(x)),float(np.max(x))]
    all_M=[];all_P=[];all_E=[];reports=[];linked=[]
    for r in design['routes']:
        hx=r['pipe_temperature_proxy_path']
        rec,(M,E,P),combo=read_stock(t,r,table,get)
        reports.append(rec)
        old_hx={k:obs(original_storage,hx,k,'W') for k in ('Phi_A','Phi_B','Q_H')}
        linked.append(dict(combined_route_CV=combo,
            former_HX_wall_to_fluid_J=float(np.diff(t)@old_hx['Q_H'][1:]),
            former_HX_advective_plus_wall_J=float(np.diff(t)@sum(old_hx.values())[1:]),
            route_stock_measured_change_J=float(E[-1]-E[0])))
        all_M.append(M);all_P.append(P);all_E.append(E)
    wanted=old['initialization_admission']
    new_M=float(sum(x[0] for x in all_M))
    new_E=float(sum(x[0] for x in all_E))
    cold_mass_error=abs(new_M-design['actual_common_mass0_kg'])
    cold_E_error=abs(new_E-design['actual_common_E0_J'])
    retained_chambers=[]
    for p in bound['geometry']['chambers_at_pump_AB']:
        all_M.append(get(p,'stored_mass','kg'))
        P,T=get(p,'p_I','Pa'),get(p,'T_I','K')
        all_P.append(P)
        retained_chambers.append(dict(path=p,p0_delta_Pa=float(P[0]-obs(original_storage,p,'p_I','Pa')[0]),
            T0_delta_K=float(T[0]-obs(original_storage,p,'T_I','K')[0])))
    mass_span=float(np.ptp(np.sum(all_M,axis=0)))
    sink=lambda pack,tag: obs(pack,MODEL,tag,'model-signal')[:,0]
    pump=MODEL+'/SMA Pressure Source (TL)'
    flow=get(pump,'q_A','m^3/s')
    pa,pb=[1e6*sink(full,'pump_pressure_sma_port_'+s+'_MPa') for s in 'ab']
    fa,fb=[1e6*sink(former,'pump_pressure_sma_port_'+s+'_MPa') for s in 'ab']
    pmodel,oldp=(obs(z,pump,'power','W') for z in (full,original_pump))
    hydro=(pa-pb)*-flow
    old_hydro=(fa-fb)*-obs(original_pump,pump,'q_A','m^3/s')
    model_work_error=peak(get(pump,'Phi_A','W')+get(pump,'Phi_B','W')+pmodel)
    phases=get(MODEL,'ECC_constitutive21_output','model-signal')[:,42:84]
    if phases.shape!=(STOP_TICKS+1,42):
        raise ValueError('Missing signed solid phase measurements')
    piston=MODEL+'/SE_CompliantSharedPiston'
    se_pressure=[get(piston,k,'Pa') for k in ('p_A','p_B')]
    se_plan=verified(REPO/design['native_program']['path'],design['native_program']['sha256'])
    lo_SE,hi_SE=verified(Path(se_plan['blow_plan_path']),se_plan['blow_plan_sha256'])['pressure_domains_Pa']
    checks=dict(cold_total_mass_and_expanded_energy_resolution=(
        cold_mass_error<=wanted['common_mass_budget_kg'] and cold_E_error<=wanted['common_expanded_energy_budget_J']
        and max(r['temperature0']['abs_error'] for r in reports)<=wanted['temperature_budget_K']),
        original_sma_pressure_bounds=all(np.min(p)>=left and np.max(p)<=right for p in [*all_P,pa,pb]),
        se_prefix_pressure_bounds=all(np.min(p)>=lo_SE and np.max(p)<=hi_SE for p in se_pressure),
        original_phase_bounds=bool(np.min(phases)>=-1e-10 and np.max(phases)<=1+1e-10),
        closed_sma_storage_mass=mass_span<=MASS_ATOL_KG,
        local_laws_and_observed_ports=all(r['volume_positive'] and r['law_pass'] and r['linked_port_pass']
            and r['ledger']['mass_closure_pass'] and r['ledger']['energy_closure_pass'] for r in reports),
        zero_added_pump_work_mode_unchanged=(e['pump_power_spec']=='foundation.enum.power_spec.none' and
            peak(oldp)<=1e-8 and peak(pmodel)<=1e-8 and model_work_error<=1e-8))
    driving_signals={}
    for n in ('mass_flow_sma_stage1_route_kgps','mass_flow_sma_stage3_route_kgps','shex_source_heat_flow_W',
              'Qdot_cold_sink_mass_to_hx_pipe_W'):
        after=sink(full,n);before=sink(former,n)
        driving_signals[n]=dict(prefix_reference_range=ranges(before),prefix_current_range=ranges(after),
                                 signed_reference_integral=float(DT*before[1:].sum()),signed_current_integral=float(DT*after[1:].sum()))
    verify_protected(protected_inputs(ref))
    admitted=all(checks.values())
    b_low=int(np.argmin(pb))
    common=obs(original_storage,design['retired'],'stored_energy','J')
    result=dict(schema='ecc_sma_routed_inventory_cold_prefix_readback_v1',design=info(a.design,a.design_sha256),
                source=info(a.execution,a.execution_sha256),reviewer=info(Path(__file__)),checks=checks,scope_pass=admitted,
                cases=reports,cold_match=dict(mass_error_kg=cold_mass_error,expanded_energy_error_J=cold_E_error,
                    new_mass_kg=new_M,new_expanded_energy_J=new_E,basis=wanted,other_chambers=retained_chambers),
                closed_sma_mass_span_kg=mass_span,phase_range=ranges(phases),sma_pump_range_Pa=[ranges(pa),ranges(pb)],
                se_piston_pressure_Pa=[ranges(x) for x in se_pressure],signed_prefix_signals=driving_signals,
                nominal_sma_hydraulic_work_J=dict(original=float(DT*old_hydro[1:].sum()),current=float(DT*hydro[1:].sum())),
                pump_modeled_energy_injected_J=float(DT*pmodel[1:].sum()),pump_volume_work_is_not_electrical_or_full_first_law=True,
                supplementary_port_resolved_HEX_heat=linked,baseline_common_stock_change_J=float(common[-1]-common[0]),
                minimum_suction_witness=dict(time_s=float(t[b_low]),p_B_Pa=float(pb[b_low]),
                    p_A_Pa=float(pa[b_low]),reference_p_B_Pa=float(fb[b_low])),
                second_active_SMA_leg_not_reached=True,full_cycle_eligible=False,
                rejected_diagnostic=not admitted,production_recovery_allowed=False,table4_eligible=False)
    write(a.output,result)
    print(f'FINAL_JSON={a.output} SHA256={sha256(a.output)} COUPLED_PREFIX_SCOPE_PASS={admitted}')
    return not admitted


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('design','execution','output'):
        p.add_argument('--'+k,type=Path,required=True)
    for k in ('design','execution'):
        p.add_argument('--'+k+'-sha256',required=True)
    raise SystemExit(main(p.parse_args()))
