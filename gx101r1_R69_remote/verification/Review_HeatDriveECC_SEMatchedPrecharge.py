"""Read the actual 20 ms cold build without releasing any periodic or performance claim."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from HeatDriveECC_SELaminarHead import stock_series
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer, scalar, wall_balance
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Screen_HeatDriveECC_SEFullStroke import AUDIT, DRIVE, EXEC_SHA, PISTON, READ_SHA, actual_openings, packet


def examine(execution,execution_sha,contract,output):
    e=verified(execution,execution_sha);spec=verified(contract,e['contract_sha256'])
    r=verified(Path(spec['matched_precharge_path']),spec['matched_precharge_sha256'])
    source=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    source_review=verified(AUDIT/'independent_readback'/'continuous_C1_review.json',READ_SHA)
    if (e['window_s']!=[0,.02] or e['stop_event']!='ReachedStopTime' or not e['collection_complete']
            or e['OP_imported_or_saved'] or e['restart_eligible'] or e['periodic_gate_evaluated']
            or e['precharge']['recipe_sha256']!=spec['matched_precharge_sha256']
            or not e['precharge']['physical_PS_fanout_unchanged'] or len(e['precharge']['exclusive_SE_valve_input_replacements'])!=6):
        raise ValueError('Require a real held-valve cold preflight without a saved checkout state')
    check_producer('Run_HeatDriveECC_SECompliantCycle.m',e['execution_commit'],e['producer_sha256'])
    check_producer('Apply_HeatDriveECC_SEMatchedPrecharge.m',e['execution_commit'],e['precharge']['source_sha256'])
    for side in ('tl','thermal'):
        def read(which):
            fields=which['topologies'];return verified(Path(fields[side+'_path']),fields[side+'_sha256'])
        kwargs=LIQUID_WIRE if side=='tl' else {}
        if wire_nets(read(e),**kwargs)!=wire_nets(read(source),**kwargs):
            raise ValueError('Changed conserving net at installation')
    if sha256(Path(e['model_path']))!=e['model_sha256'] or set(e['packets'])!={'drive','workspace','sources','storage'}:
        raise ValueError('Changed effective model or absent native evidence')
    for piece in e['packets'].values():
        if sha256(Path(piece['path']))!=piece['sha256']:
            raise ValueError('Changed raw native preflight fixture')
    d=packet(e);t=d['time'];validate_grid(t,0.,.02,.001)
    stock=load(Path(e['packets']['storage']['path']))
    rows=[];temps=[]
    budget=source_review['bounded_initial_review']['budget']
    for row in e['retained_public_targets']:
        n=row['state_name'];path=row['block_path']
        if n in ('T','T_I'):
            temps.append(dict(path=path,unit='K',**compare_initial(stock_series(stock,path,n,'K',t)[0],row['value'])))
    for item in r['pistons']:
        side=item['side'];get=lambda k,u:scalar(d,PISTON,k+'_'+side,u)
        p=get('p','Pa');T=get('T','K');mass=get('stored_mass','kg');E=get('stored_energy','J');mdot=get('mdot','kg/s')
        power=get('Phi','W')+get('Q','W')+get('work','W')
        damper=wall_balance(t,p,get('spring_pressure','Pa'),get('wall_offset','m^3'),get('wall_rate','m^3/s'),
                           get('damping_power','W'),item['stiffness_inverse_m3_Pa'],r['wall_tau_s'],item['pressure_Pa'])
        temps.append(dict(path=PISTON+':'+side,unit='K',**compare_initial(T[0],item['temperature_K'])))
        rows.append(dict(side=side,initial_mass=compare_initial(mass[0],item['mass_kg']),
            initial_energy=compare_initial(E[0],item['extensive_energy_target_J']),
            p0_Pa=float(p[0]),pressure_request_Pa=item['pressure_Pa'],
            pressure_min_max_Pa=[float(p.min()),float(p.max())],closed_port_mass_max_abs_kg_s=float(abs(mdot).max()),
            mass_series_kg=mass.tolist(),**ledger(t,mass,E,mdot,power),**damper))
    pipe=[]
    for item in r['matched_SE_pipe_EOS_targets']:
        path=item['block_path'];u=stock_series(stock,path,'u_I','J/kg',t)[0]
        declared=1000*item['new_energy_target']['value'];p=stock_series(stock,path,'p_I','Pa',t)[0]
        pipe.append(dict(path=path,p0_Pa=float(p),expected_p0_Pa=item['initial_pressure_proposal_Pa'],
            u0_J_kg=float(u),target_u0_J_kg=declared,u0_strict_diagnostic=compare_initial(u,declared)))
    common,=e['control_volumes']['endpoint_buffer_paths']
    b=source_review['bounded_initial_review'];m=stock_series(stock,common,'stored_mass','kg',t)[0]
    E=stock_series(stock,common,'stored_energy','J',t)[0]
    dm=float(m-b['actual_common_initial_mass_kg']);dE=float(E-b['actual_common_initial_expanded_energy_J'])
    max_temp=max(z['abs_error'] for z in temps)
    closed=bool(np.all(actual_openings(d)==0.) and abs(scalar(d,DRIVE,'v','m/s')).max()<1e-12)
    checks=dict(all_97_registered_temperatures=len(temps)==97 and max_temp<=budget['temperature_budget_K'],
        tube_pressure_coordinate_match=all(abs(x['p0_Pa']-x['expected_p0_Pa'])<=.01 for x in pipe),
        two_preserved_piston_masses=all(x['initial_mass']['within_strict_comparison'] for x in rows),
        two_extensive_energies=all(x['initial_energy']['within_strict_comparison'] for x in rows),
        intended_initial_preload=all(abs(x['pressure_request_Pa']-x['p0_Pa'])<=.01 for x in rows),
        matched_common_SMA_stock=abs(dm)<=budget['common_mass_budget_kg'] and abs(dE)<=budget['common_expanded_energy_budget_J'],
        two_independent_held_liquid_ledgers=all(x['mass_closure_pass'] and x['energy_closure_pass'] and x['passive_wall_balance_pass'] for x in rows),
        six_closed_valves_and_stationary_shaft=closed,
        no_change_of_pressure_or_thermal_conserving_wires=True)
    verdict=dict(schema='ecc_se_native_matched_precharge_readback_v1',source_sha256=sha256(Path(__file__)),
        execution_commit=e['execution_commit'],execution_sha256=execution_sha,contract_sha256=e['contract_sha256'],
        recipe_sha256=spec['matched_precharge_sha256'],cold_window_s=[0.,.02],actual_samples=len(t),simulation_wall_s=e['sim_wall_s'],
        gate_results=checks,readiness_for_a_single_separately_registered_native_C1=all(checks.values()),
        complete_installation_with_active_commutation_observed=False,periodic_gate_evaluated=False,Table4_eligible=False,
        maximum_declared_temperature_difference_K=max_temp,temperature_budget_K=budget['temperature_budget_K'],
        all_declared_temperature_coordinates=temps,new_tube_coordinates=pipe,piston_initial_and_window_checks=rows,
        common_SMA_stock_mass_difference_kg=dm,common_SMA_stock_energy_difference_J=dE)
    write(output,verdict)
    print(dict(ready=all(checks.values()),temperature_error_K=max_temp,failed=[k for k,v in checks.items() if not v],sha256=sha256(output)))
    return verdict


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execution',type=Path,required=True);p.add_argument('--sha256',required=True)
    p.add_argument('--contract',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();examine(a.execution,a.sha256,a.contract,a.output)
