"""Independently check the measured B-side fixture, including reversible wall work."""
import argparse
import hashlib
from pathlib import Path
import subprocess

import numpy as np

from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J, MASS_ATOL_KG
from Audit_HeatDriveECC_NativeAccumulation import ENERGY_ATOL_J_KG, energy_tables
from Audit_HeatDriveECC_SMAInlineCompliance import wall_load_energy
from Audit_HeatDriveECC_TLDomainInventory import DENSITY_ATOL_KG_M3
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SESharedPistonFixture import native_scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, protected_inputs, sha256, verify_protected


MODEL = 'ecc_SMA_inline_B_fixture'
SOURCE = 'verification/simscape_SMA_inline/+ecc_sma_inline/passive_inline_chamber.ssc'


def commands(p,g,t):
    def envelope(starts,duration):
        x = t[:,None]-np.array(starts)
        return np.clip(np.minimum(x,duration-x)/p['ramp_s'],0.,1.)
    lobe = envelope(p['mass_lobes_start_s'],p['mass_lobe_duration_s'])
    throughput = g['throughput_kg_s']*(lobe@np.array([1,1,-1,-1]))
    net = g['mass_lobe_area_kg']/(p['mass_lobe_duration_s']-p['ramp_s'])*(lobe@np.array([1,-1,-1,1]))
    heat = p['heat_peak_W']*(envelope(p['heat_lobes_start_s'],p['heat_lobe_duration_s'])@np.array([1,-1]))
    return np.column_stack((throughput+net/2,-throughput+net/2,heat))


def signed_wall_identity(p,volume,energy):
    return np.diff(energy)-.5*(p[:-1]+p[1:])*np.diff(volume)


def geometry(p,e,r):
    old = verified(REPO/p['historical_compensator_design_relative_path'],p['historical_compensator_design_sha256'])
    boundary = verified(REPO/p['boundary_relative_path'],p['boundary_sha256'])
    inline = verified(REPO/p['inline_relative_path'],p['inline_sha256'])
    c28 = verified(Path(boundary['review_C28']['path']),boundary['review_C28']['sha256'])
    b = boundary['geometry']['chambers_at_pump_AB'][1]
    v, = (x['mask_parameters'] for x in r['control_volumes']['storage_blocks'] if x['block_path']==b)
    target, = (x['value'] for x in r['retained_public_targets'] if x['block_path']==b and x['state_name']=='T_I' and x['priority']=='High')
    w = r['packets']['storage']
    if sha256(Path(w['path']))!=w['sha256']:
        raise ValueError('Changed verified cold density reference')
    density = load(Path(w['path']))[b,'rho_I']
    if density['unit']!='kg/m^3' or density['time_s'][0]!=0.:
        raise ValueError('Cannot recover a cold density scale from this packet')
    rho = float(density['values'][0,0])
    k = old['compensator']
    p0 = k['p_environment_Pa']+k['initial_mass_kg']*k['gravity_m_s2']/k['tank_area_m2']
    box = boundary['C28']['original_pressure_box_Pa']
    stroke = 1e-6*inline['site_solutions']['B']['witnesses']['C28']['moving_volume_swing_mL']
    allowance = .5*min(p0-box[0],box[1]-p0)
    flow = min(q['settled_mean_abs_kg_s'] for q in c28['observed_mechanism_and_design']['settled_flow'] if q['stage'] in (1,3))
    expected = dict(original_pressure_box_Pa=box,T_reference_K=target,p_reference_Pa=p0,nominal_volume_m3=v['volume']['value'],
                    area_m2=v['area']['value'],original_required_stroke_m3=stroke,probe_pressure_allowance_Pa=allowance,
                    compliance_m3_Pa=stroke/allowance,native_cold_density_kg_m3=rho,mass_lobe_area_kg=rho*stroke,
                    throughput_kg_s=flow,historical_buffer_mass_elsewhere_kg=k['initial_mass_kg'],
                    historical_buffer_capacity_elsewhere_J_K=k['preserved_reference_auxiliary_capacity_J_K'])
    g = e['geometry']
    if g['legacy_buffer_in_this_fixture'] or not all(np.allclose(g[key],v,rtol=2e-15,atol=0.) for key,v in expected.items()):
        raise ValueError('Measured-source geometry or bounded reference input was changed')
    return g


def case_readback(plan,g,tables,case,root,numerics):
    file = Path(case['packet_path'])
    h = case['step_s']
    dt = float(h)
    expected_numerics = dict(numerics,global_FixedStep=case['solver_witness']['global_FixedStep'],
                             LocalSolverSampleTime=case['solver_witness']['LocalSolverSampleTime'])
    if (file.resolve().parent!=root.resolve() or sha256(file)!=case['packet_sha256'] or not case['completed']
            or case['event']!='ReachedStopTime' or case['duration_s']!=plan['duration_s']
            or case['solver_witness']!=expected_numerics
            or any(float(expected_numerics[key])!=dt for key in ('global_FixedStep','LocalSolverSampleTime'))):
        raise ValueError('A native fixture trajectory or solver contract was substituted')
    packet = load(file)
    t = packet[MODEL+'/Chamber','p_I']['time_s']
    exact = np.arange(round(plan['duration_s']/dt)+1)*dt
    if (len(t)!=len(exact) or len(packet)!=33 or case['trace_count']!=33
            or not np.allclose(t,exact,rtol=0.,atol=16*np.spacing(max(1.,exact[-1])))
            or np.any(np.diff(t)<=0)):
        raise ValueError('Missing or repeated sample on a fixture clock')

    def get(block,key,unit):
        r = packet[MODEL+'/'+block,key]
        if r['values'].shape!=(len(t),1) or not np.array_equal(t,r['time_s']):
            raise ValueError(f'{block}/{key} is not on the native clock')
        return native_scalar(r['values'][:,0],r['unit'],unit)

    c = lambda name,unit: get('Chamber',name,unit)
    P,T,V,dV,M,E,U,W = (c(n,u) for n,u in (('p_I','Pa'),('T_I','K'),('volume','m^3'),('wall_offset','m^3'),
                   ('stored_mass','kg'),('stored_energy','J'),('fluid_energy','J'),('wall_load_energy','J')))
    rh,u = c('rho_I','kg/m^3'),c('u_I','J/kg')
    m = np.column_stack([c('mdot_'+s,'kg/s') for s in 'AB'])
    phi = np.column_stack([c('Phi_'+s,'W') for s in 'AB'])
    q = c('Q_H','W')
    cmd = commands(plan,g,exact)
    lab = ledger(t,M,E,m.sum(1),phi.sum(1)+q)
    p0,V0,C = (g[k] for k in ('p_reference_Pa','nominal_volume_m3','compliance_m3_Pa'))
    xy = np.column_stack((T,P))
    rho,u_lookup = tables['rho'](xy),tables['u'](xy)
    mx = lambda x: float(abs(x).max())
    left,right = g['original_pressure_box_Pa']
    rigid_lo = V0*tables['rho'](np.column_stack((T,np.full_like(T,left))))
    rigid_hi = V0*tables['rho'](np.column_stack((T,np.full_like(T,right))))
    closure_flux = {}
    for j,s in enumerate('AB'):
        f,r = 'Flow_'+s,'Reservoir_'+s
        closure_flux[s] = dict(mass_max_kg_s=max(mx(m[:,j]+get(f,'mdot_B','kg/s')),mx(m[:,j]+get(r,'mdot_A','kg/s'))),
            energy_max_W=max(mx(phi[:,j]+get(f,'Phi_B','W')),mx(phi[:,j]+get(r,'Phi_A','W')),
                              mx(get(f,'Phi_A','W')+get(f,'Phi_B','W')+get(f,'power','W'))),
            power_added_max_W=mx(get(f,'power','W')),
            reservoir_p=compare_initial(float(get(r,'p_I','Pa')[0]),p0),
            reservoir_T=compare_initial(float(get(r,'T_I','K')[0]),case['reservoir_AB_K'][j]))
    initialization = dict(p=compare_initial(float(P[0]),p0),T=compare_initial(float(T[0]),g['T_reference_K']),
                          volume=compare_initial(float(V[0]),V0),wall=compare_initial(float(W[0]),0.))
    err = dict(rho_kg_m3=mx(rho-rh), u_J_kg=mx(u_lookup-u), mass_definition_kg=mx(M-rho*V),
               wall_law_m3=mx(dV-C*(P-p0)),volume_definition_m3=mx(V-V0-dV),
               liquid_stock_J=mx(U-M*u_lookup),wall_stock_J=mx(W-wall_load_energy(p0,dV,C)),
               signed_wall_work_step_J=mx(signed_wall_identity(P,V,W)),
               total_stock_J=mx(E-U-W),flow_command_kg_s=mx(m-cmd[:,:2]),heat_command_W=mx(q-cmd[:,2]))
    checks = dict(cold_both_independent_coordinates_and_reference_wall=all(x['within_strict_comparison'] for x in initialization.values()),
        original_pressure_box=bool((P>=left).all() and (P<=right).all() and (V>0).all()),
        original_used_EOS=(err['rho_kg_m3']<=DENSITY_ATOL_KG_M3 and err['u_J_kg']<=ENERGY_ATOL_J_KG
                          and err['mass_definition_kg']<=MASS_ATOL_KG),
        native_mass_energy_conservation=lab['mass_closure_pass'] and lab['energy_closure_pass'],
        separate_fluid_and_reversible_wall_storage=(
            max(err['wall_law_m3'],err['volume_definition_m3'])<=MASS_ATOL_KG/1000 and max(
                err[k] for k in ('liquid_stock_J','wall_stock_J','signed_wall_work_step_J','total_stock_J'))<=ENERGY_ATOL_J),
        prescribed_port_sign_and_external_boundary_conservation=(err['flow_command_kg_s']<=1e-11 and
            err['heat_command_W']<=1e-8 and all(x['mass_max_kg_s']<=1e-11 and x['energy_max_W']<=1e-8 and
            x['power_added_max_W']<=1e-8 and x['reservoir_p']['within_strict_comparison'] and
            x['reservoir_T']['within_strict_comparison'] for x in closure_flux.values())),
        two_fluid_directions_and_signed_thermal_pulses=bool((m.min(axis=0)<-.9*g['throughput_kg_s']).all() and
            (m.max(axis=0)>.9*g['throughput_kg_s']).all() and q.min()<0<q.max() and mx(m[abs(q)>0])<=1e-11),
        full_measured_volume_stroke_exercised=bool(np.ptp(V)>=g['original_required_stroke_m3'] and V.min()<V0<V.max()),
        signed_mass_schedule_returns_to_its_own_start=abs(float(M[-1]-M[0]))<=MASS_ATOL_KG)
    dt_grid = np.diff(t)
    integrals = dict(flow_port_AB_into_chamber_J=dt_grid@phi[1:],external_H_port_into_chamber_J=float(dt_grid@q[1:]),
                     storage_change_J=float(E[-1]-E[0]),fluid_change_J=float(U[-1]-U[0]),wall_change_J=float(W[-1]-W[0]))
    integrals['flow_port_AB_into_chamber_J'] = integrals['flow_port_AB_into_chamber_J'].tolist()
    result = dict(observations=info(file,case['packet_sha256']),case=case['temperature_case'],step_s=dt,samples=len(t),
                  initial=initialization,native_ledger=lab,flux_readback=closure_flux,peaks=err,checks=checks,
                  full_scope_pass=all(checks.values()),integrals=integrals,pressure_range_Pa=[float(P.min()),float(P.max())],
                  temperature_range_K=[float(T.min()),float(T.max())],volume_range_mL=(1e6*np.array([V.min(),V.max()])).tolist(),
                  wall_load_energy_range_J=[float(W.min()),float(W.max())],
                  conditional_rigid_box_impossible_sample_count=int(np.count_nonzero((M<rigid_lo)|(M>rigid_hi))),
                  time_refinement_not_inferred_from_conservation_alone=True)
    return result,dict(P=P,T=T,V=V)


def run(a):
    plan = verified(a.registration,a.registration_sha256)
    e = verified(a.execution,a.execution_sha256)
    reference = verified(REPO/plan['reference_execution_relative_path'],plan['reference_execution_sha256'])
    if (e['schema']!='ecc_sma_inline_B_native_fixture_execution_v1' or not e['collection_complete']
            or e['registration_sha256']!=a.registration_sha256 or e['source_OP_loaded_or_saved'] or e['full_network_simulated']
            or e['legacy_side_inventory_reallocated'] or e['simulation_calls']!=4 or e['table4_eligible']
            or e['reference_execution_sha256']!=plan['reference_execution_sha256']
            or e['reference_model_sha256']!=reference['model_sha256']
            or e['protected_model_sha256']!=reference['protected_model_sha256']):
        raise ValueError('Not a complete registered isolated B-side fixture')
    check_producer('Run_HeatDriveECC_SMAInlineBFixture.m',e['execution_commit'],e['producer_sha256'])
    wrap = ('git','-C',str(REPO.parent),'show',f'{e["execution_commit"]}:gx101r1_R69_remote/{SOURCE}')
    if hashlib.sha256(subprocess.check_output(wrap)).hexdigest().upper()!=e['component_source_sha256']:
        raise ValueError('Changed passive-volume law')
    model = Path(e['fixture_template_path'])
    if model.resolve().parent!=a.execution.resolve().parent or sha256(model)!=e['fixture_template_sha256']:
        raise ValueError('Changed compiled fixture model input')
    g = geometry(plan,e,reference)
    water, = (r['parameters'] for r in reference['control_volumes']['settings_tables']
              if r['block_path'].endswith('/SMA_ThermalLiquidSettings'))
    if any(e['fluid_settings'][k]!=v for k,v in water.items()):
        raise ValueError('The fixture uses different pressure or property limits')
    table = energy_tables(water)
    completed, arrays = {}, {}
    intended = {(p['name'],s):p['reservoir_AB_K'] for p in plan['cases'] for s in plan['steps_s']}
    for c in e['cases']:
        key = (c['temperature_case'],c['step_s'])
        if key not in intended or key in completed or c['reservoir_AB_K']!=intended[key]:
            raise ValueError('Missing paired cold-boundary/refinement case')
        completed[key],arrays[key] = case_readback(plan,g,table,c,a.execution.parent,reference['execution_numerics'])
    if completed.keys()!=intended.keys():
        raise ValueError('Incomplete matched control set')
    convergence = {}
    for p in plan['cases']:
        name = p['name']
        coarse,fine = arrays[name,.001],arrays[name,.0005]
        convergence[name] = {n:float(abs(coarse[k]-fine[k][::2]).max()*scale)
                             for k,n,scale in (('P','pressure_Pa',1.),('T','temperature_K',1.),('V','volume_mL',1e6))}
    verify_protected(protected_inputs(reference))
    passed = all(k['full_scope_pass'] for k in completed.values())
    write(a.output,dict(schema='ecc_sma_inline_B_fixture_independent_readback_v1',source=info(a.execution,a.execution_sha256),
        registration=info(a.registration,a.registration_sha256),geometry=g,cases=list(completed.values()),
        shared_tick_step_halving_differences=convergence,local_component_scope_pass=passed,
        hydrothermal_connected_cycle_tested=False,historical_ballon_mass_relocated_or_deleted=False,
        whole_model_stroke_and_pump_route_qualified=False,production_recovery_allowed=False,table4_eligible=False))
    print(f'FINAL_JSON={a.output} SHA256={sha256(a.output)} COMPONENT_SCOPE_PASS={passed}')
    return not passed


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for field in ('execution','registration'):
        p.add_argument('--'+field,type=Path,required=True)
        p.add_argument('--'+field+'-sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    raise SystemExit(run(p.parse_args()))
