"""Independent conservation and kinematic checks of the native SE fixture."""
import argparse
import csv
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_NativeAccumulation import ENERGY_ATOL_J_KG, energy_tables
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SMAFlowCoordinates import liquid_wire_labels
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import DENSITY_ATOL_KG_M3, scalar
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


PLAN = Path(__file__).with_name('se_shared_piston_fixture_plan_20261118.json')


def motion(t, ramp, peak):
    phase = np.remainder(t, 10.)
    def blow(start):
        elapsed = phase-start
        return np.clip(np.minimum(elapsed, 1.5-elapsed)/ramp, 0., 1.)
    return peak*(blow(3.5)-blow(8.5))


def storage_error(time, state, rate):
    # Compare the integrated right-endpoint ledger to actual stock, not a trapezoid replacement.
    delta = np.cumsum(np.diff(time)*rate[1:])
    return float(abs(state[1:]-state[0]-delta).max())


def native_scalar(values, unit, target):
    if unit==target: return values
    if unit=='bar*m^3/s' and target=='W': return 1e5*values
    return convert(values,unit,target)


def measured_topology_bridge(plan):
    path = Path(plan['source_root'])/'CV_tl_topology.json'
    t = verified(path,plan['source_TL_topology_sha256']); wire = liquid_wire_labels(t)
    data = []
    for endpoint,junction,stage,inlet,face,return_valve in (
        ('ColdFluidBuffer','SE_ColdChamberJunction',2,'V1_cold_inlet','A','V5_cold_return'),
        ('HotFluidBuffer','SE_HotChamberJunction',4,'V4_hot_inlet','B','V2_hot_return')):
        old, = (k for k in wire if k.endswith('/'+endpoint+':A'))
        model = old.split('/')[0]; pre = model+'/'
        source = f'{pre}SE_Stage{stage}_PistonPressureSource'
        if (wire[old]!=wire[pre+junction+':A'] or wire[source+':B']!=wire[pre+junction+':C']
                or wire[source+':A']!=wire[pre+inlet+':A'] or wire[source+':A']==wire[source+':B']
                or len({wire[k] for k in wire if k.startswith(pre+return_valve+':')})!=2):
            raise ValueError('Saved branch ports do not support the proposed shared-piston interface')
        data.append(dict(old_storage_port=old,new_piston_port=face,
            storage_wire_survivors=sorted(k for k,v in wire.items() if v==wire[old] and k!=old),
            old_ideal_pressure_source=source,
            inlet_and_junction_wires_to_join_if_pressure_source_removed=sorted(k for k,v in wire.items()
                if v in (wire[source+':A'],wire[source+':B']) and not k.startswith(source+':')),
            return_valve_retained=pre+return_valve,
            original_thermal_attachment_absolute_inventory_and_pressure_reference_need_new_contract=True))
    if wire[data[0]['old_storage_port']]==wire[data[1]['old_storage_port']]:
        raise ValueError('Do not merge the double acting piston fluid faces')
    return dict(source_topology_sha256=sha256(path),actual_original_faces_verified=True,proposed_interfaces=data,
        new_full_device_wiring_executed=False,do_not_migrate_original_pressure_controller_state_across_model_epoch=True)


def analyze_case(record, case, plan):
    source = Path(case['file']); model='ecc_SE_shared_piston_fixture'; g=record['geometry']
    if sha256(source)!=case['sha256'] or sha256(Path(case['model_path']))!=case['model_sha256']:
        raise ValueError('Changed assembly or native observation')
    decoded = unpack(loadmat(source, simplify_cells=True, variable_names=['packet'])['packet'])
    t = decoded[model+'/Piston','x']['time_s'];dt=case['step_s'];duration=case['duration_s']
    demand=10.*plan['complete_cycles']
    if (duration!=demand or not np.array_equal(t.shape,(round(duration/dt)+1,))
            or np.max(abs(t-dt*np.arange(len(t))))>2e-13 or not np.all(np.diff(t)>0.)):
        raise ValueError('Require exactly two complete native clocks, without re-timing')
    def get(block,n,u):
        r=decoded[model+'/'+block,n];v=on_grid(r,t)
        if v.shape!=(len(t),1): raise ValueError('Unexpected spatial value in a scalar measurement')
        return native_scalar(v[:,0],r['unit'],u)
    def p(n,u): return get('Piston',n,u)
    def l(n,u): return get('ResistiveStock',n,u)
    x,v,f=p('x','m'),p('v','m/s'),p('effort','N'); speed, force=get('Drive','v','m/s'),get('Drive','f','N')
    pA,pB,pL=p('p_A','Pa'),p('p_B','Pa'),l('p_I','Pa');a,dV=g['piston_area_m2'],g['swept_volume_m3']
    pressures=np.vstack((pA,pB,pL));temperatures=np.vstack((p('T_A','K'),p('T_B','K'),l('T_I','K')))
    table=record['fluid_settings'];rho_energy=energy_tables(table)
    pmin=scalar(table['p_min_1D'],table['p_min_1D_unit'],'Pa');pmax=scalar(table['p_max_1D'],table['p_max_1D_unit'],'Pa')
    Tmin,Tmax=float(table['T_min_1D']),float(table['T_max_1D'])
    # Native direct port pressure plus loss, independent of position and applied drive force.
    mass_rows=[];energy_rows=[];heat_rows=[];flows=[];rho_faces=[];phases=[];err={}
    for pump_side,P,T in zip(('A','B','load'),pressures,temperatures):
        if pump_side=='load':
            mass,e,vol=l('stored_mass','kg'),l('stored_energy','J'),g['void_m3']
            rho,u=l('rho_I','kg/m^3'),l('u_I','J/kg');heat=l('Q_H','W')
            mass_rate=l('mdot_A','kg/s')+l('mdot_B','kg/s');adv=l('Phi_A','W')+l('Phi_B','W');wall_power=0.
        else:
            side=pump_side
            mass,e,vol=p('stored_mass_'+side,'kg'),p('stored_energy_'+side,'J'),p('volume_'+side,'m^3')
            rho,u=p('rho_'+side,'kg/m^3'),p('u_'+side,'J/kg');heat=p('Q_'+side,'W')
            mass_rate=p('mdot_'+side,'kg/s');adv=p('Phi_'+side,'W');wall_power=p('work_'+side,'W')
            flows.append(mass_rate);rho_faces.append(p('face_rho_'+side,'kg/m^3'))
            # -p dV is checked again using observed geometric increments rather than the logged rate.
            measured_dV=np.diff(vol)
            q_pressure=-P[1:]*measured_dV
            err[side+'_pressure_volume_work_max_abs_J']=float(abs(np.cumsum(q_pressure-np.diff(t)*wall_power[1:])).max())
        mass_rows.append(mass);energy_rows.append(e);heat_rows.append(heat)
        coords=np.column_stack((T,P));err[pump_side+'_density_oracle_kg_m3']=float(abs(rho-rho_energy['rho'](coords)).max())
        err[pump_side+'_u_oracle_J_kg']=float(abs(u-rho_energy['u'](coords)).max())
        err[pump_side+'_mass_storage_identity_kg']=float(abs(mass-rho*vol).max())
        err[pump_side+'_energy_storage_identity_J']=float(abs(e-mass*u).max())
        err[pump_side+'_mass_integral_kg']=storage_error(t,mass,mass_rate)
        err[pump_side+'_energy_integral_J']=storage_error(t,e,adv+heat+wall_power)
    volume_A,volume_B=p('volume_A','m^3'),p('volume_B','m^3')
    err.update(common_shaft_displacement_m=storage_error(t,x,v),command_velocity_m_s=float(abs(v-motion(t,plan['ramp_s'],g['peak_shaft_speed_mps'])).max()),
        one_physical_drive_velocity_m_s=float(abs(v-speed).max()),
        closed_total_volume_m3=float(abs(volume_A+volume_B-2*g['dead_volume_m3']-dV).max()),
        volume_A_geometry_m3=float(abs(volume_A-(g['dead_volume_m3']+dV-a*x)).max()),
        volume_B_geometry_m3=float(abs(volume_B-(g['dead_volume_m3']+a*x)).max()),
        net_fluid_mass_kg=storage_error(t,np.sum(mass_rows,axis=0),np.zeros_like(t)),
        net_energy_vs_actual_drive_J=storage_error(t,np.sum(energy_rows,axis=0),np.sum(heat_rows,axis=0)-force*speed),
        drive_force_balance_N=float(abs(f+force).max()),
        pressure_force_identity_N=float(abs(f-a*(pA-pB)).max()),
        p_A_face_identity_Pa=float(abs(pA-pL-l('pressure_loss_A','Pa')).max()),
        p_B_face_identity_Pa=float(abs(pB-pL-l('pressure_loss_B','Pa')).max()),
        heat_into_closed_test_max_W=float(abs(np.vstack(heat_rows)).max()))
    ports = dict(shaft=float(abs((p('work_A','W')+p('work_B','W'))-f*v).max()))
    for side in ('A','B'):
        err[side+'_joined_port_mass_kg_s']=float(abs(p('mdot_'+side,'kg/s')+l('mdot_'+side,'kg/s')).max())
        ports[side]=float(abs(p('Phi_'+side,'W')+l('Phi_'+side,'W')).max())
    err['port_energy_and_mechanical_power_max_W']=max(ports.values())
    q=[m/rho for m,rho in zip(flows,rho_faces)]
    for cy in range(plan['complete_cycles']):
        for stage,lo,hi in ((1,0.,3.5),(2,3.5,5.),(3,5.,8.5),(4,8.5,10.)):
            first,last=round((cy*10+lo)/dt),round((cy*10+hi)/dt)
            idx=slice(first+1,last+1);step=np.diff(t[first:last+1]);integral=lambda v:float(step@v[idx])
            phases.append(dict(cycle=cy+1,stage=stage,time_begin_s=float(t[first]),time_end_s=float(t[last]),
                shaft_delta_m=float(x[last]-x[first]),volume_A_delta_m3=float(volume_A[last]-volume_A[first]),
                volume_B_delta_m3=float(volume_B[last]-volume_B[first]),
                delivered_A_into_chamber_m3=integral(q[0]),delivered_B_into_chamber_m3=integral(q[1]),
                delivered_A_into_chamber_kg=integral(flows[0]),delivered_B_into_chamber_kg=integral(flows[1]),
                actual_drive_work_J=integral(-force*speed)))
    limits=plan['limits']
    positive_and_in_domain=bool(pressures.min()>=pmin and pressures.max()<=pmax and temperatures.min()>=Tmin
        and temperatures.max()<=Tmax and min(volume_A.min(),volume_B.min(),min(r.min() for r in rho_faces))>0.)
    expected_travel={1:0.,2:g['stroke_m'],3:0.,4:-g['stroke_m']}
    max_stroke_error=max(abs(r['shaft_delta_m']-expected_travel[r['stage']]) for r in phases)
    movement_pass=bool(max_stroke_error<=limits['position_m'] and abs(x[0])<=limits['position_m'] and abs(x[-1])<=limits['position_m']
        and all((r['delivered_A_into_chamber_kg']<0<r['delivered_B_into_chamber_kg'] if r['stage']==2
            else r['delivered_B_into_chamber_kg']<0<r['delivered_A_into_chamber_kg']) for r in phases if r['stage'] in (2,4)))
    unit_limits={'_kg':limits['mass_kg'],'_J':limits['energy_J'],'_m3':limits['volume_m3'],
        '_m':limits['position_m'],'_N':limits['force_N'],'_Pa':limits['pressure_identity_Pa'],
        '_m_s':limits['velocity_m_s'],'_kg_m3':DENSITY_ATOL_KG_M3,'_J_kg':ENERGY_ATOL_J_KG,
        '_joined_port_mass_kg_s':limits['port_mass_kg_s'],'_max_W':limits['port_power_W'],
        'heat_into_closed_test_max_W':limits['zero_heat_W']}
    ordered=sorted(unit_limits,key=len,reverse=True)
    failed={k:y for k,y in err.items() if y>next(unit_limits[unit] for unit in ordered if k.endswith(unit))}
    return dict(name=case['name'],step_s=dt,initial_chambers_K=case['initial_chambers_K'],model_sha256=case['model_sha256'],
        original_observation_path=str(source),original_observation_sha256=case['sha256'],
        window_s=[float(t[0]),float(t[-1])],pressure_range_Pa=[float(pressures.min()),float(pressures.max())],
        temperature_range_K=[float(temperatures.min()),float(temperatures.max())],
        chamber_volume_range_m3=[float(min(volume_A.min(),volume_B.min())),float(max(volume_A.max(),volume_B.max()))],
        observed_drive_effort_peak_N=float(abs(force).max()),shaft_max_travel_error_m=max_stroke_error,
        maximum_absolute_residual=err,failed_subchecks=failed,declared_component_budgets_pass=not failed and positive_and_in_domain and movement_pass,
        pressure_temperature_and_positive_volume_pass=positive_and_in_domain,nominal_motion_and_net_delivery_direction_pass=movement_pass,
        phases=phases,cumulative_actual_drive_work_J=float(np.diff(t)@(-force*speed)[1:]),
        no_complete_device_flow_periodic_or_seed_granted=True)


def run(execution, digest, output):
    r=verified(execution,digest);plan=verified(PLAN,r['plan_sha256'])
    if not r['collection_complete'] or r['operating_point_loaded_or_saved'] or r['coupled_device_simulated'] or len(r['cases'])!=4:
        raise ValueError('Not four fresh completed component trials')
    cases=[analyze_case(r,c,plan) for c in r['cases']];bridge=measured_topology_bridge(plan)
    output.mkdir(parents=True)
    csv_path=output/'phase_motion_mass_and_power.csv';rows=[dict(case=c['name'],**p) for c in cases for p in c['phases']]
    with csv_path.open('x',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    passed=all(c['declared_component_budgets_pass'] for c in cases)
    report=dict(schema='heatdrive_ecc_SE_shared_piston_fixture_readback_v1',execution_sha256=digest,
        all_four_fixture_cases_pass=passed,cases=cases,graph_bridge=bridge,derived_csv_sha256=sha256(csv_path),
        analysis_source_sha256=sha256(Path(__file__)),pressure_source_scalar_equality_is_not_a_hardware_motion_constraint=True,
        entire_SMA_SE_device_periodicity_or_outer_solve_qualified=False,strict_Table4_eligible=False)
    write(output/'piston_fixture_review.json',report)
    print({c['name']:dict(pass_=c['declared_component_budgets_pass'],failed=c['failed_subchecks'],p_Pa=c['pressure_range_Pa'],
        mechanical_J=c['cumulative_actual_drive_work_J']) for c in cases})
    return 0 if passed else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--execution',type=Path,required=True)
    p.add_argument('--sha256',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();raise SystemExit(run(a.execution,a.sha256,a.output))
