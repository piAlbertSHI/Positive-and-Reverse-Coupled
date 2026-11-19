"""Recheck the first native public thermal pass and locate remaining stored energy."""
import argparse
import csv
from math import fsum, isclose, pi, sqrt
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Audit_HeatDriveECC_TLDomainInventory import literal_vector, scalar as mask_scalar
from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Review_HeatDriveECC_SEPrechargedC2 import temperatures
from Review_HeatDriveECC_SENativeChainWindow import (BUFFER, PISTON_PAIR, RMS_FIELDS,
    original_sink_paths, original_window_index)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import Chain, REPO, info, rolling_thermal, sha256


def one(items):
    item, = items
    return item


def port_transport_intervals(mdot, phi, p, u_out, conductance, density_range):
    """Eliminate unknown inflow energy from the installed smoothed upwind law."""
    if not np.isfinite(conductance) or conductance <= 0 or not 0 < density_range[0] <= density_range[1]:
        raise ValueError('Need positive conductance and table density bounds')
    norm = np.hypot(mdot, 2*conductance)
    part = np.ones_like(mdot, dtype=float)
    incoming = mdot > 0
    # For inflow, smoothing is (norm-mdot)/(norm+mdot) of the excess over mdot*u_out+w.
    part[incoming] = (2*conductance/(norm[incoming]+mdot[incoming]))**2
    w = np.sort(np.array([mdot*p/rho for rho in density_range]), axis=0)
    excess = phi-mdot*u_out-w[::-1]
    return dict(flow_work=w, smoothing=part*excess,
                advection=phi-part*(phi-mdot*u_out)-(1-part)*w[::-1],
                mixed_u=u_out+excess/norm)


def port_contract(ref, data, library):
    model = data['model']; path = model+'/SMACommonCompensator'
    w = ref['topologies']; topologies = {}
    for domain in ('tl','thermal'):
        p = Path(w[domain+'_path']); h = w[domain+'_sha256']
        topologies[domain] = verified(p,h)
    def neighbors(domain, port):
        topology = topologies[domain]; vertices = topology['vertices']
        idx = one(i for i,v in enumerate(vertices,1) if v['key']==path+':'+port)
        return sorted(vertices[e['b' if e['a']==idx else 'a']-1]['key'] for e in topology['edges']
                      if e['kind']=='physical_wire_net' and idx in (e['a'],e['b']))
    faces = neighbors('tl','A')
    if (model+'/SMA Pressure Source (TL):B' not in faces or neighbors('thermal','H') or
            {n for b,n in data['native'] if b==path and n.startswith('Phi_')}!={'Phi_A'}):
        raise ValueError('The frozen one-port compensator topology does not match')

    source = library/'port_convection.ssc'
    settings = library/'+utilities/thermal_liquid_settings.ssc'
    s = source.read_text(encoding='utf-8-sig'); q = settings.read_text(encoding='utf-8-sig')
    if (not all(t in s for t in ('mdot_abs = sqrt(mdot^2 + 4*G^2)',
            'Phi/mdot_abs == step_pos*u_in - step_neg*u_out + pv', 'pv = mdot/mdot_abs * port.p/rho',
            'G = port.k_cv * flow_area / conduction_length')) or
            'k_cv = k_atm/cp_atm' not in q or "max_aspect_ratio = {5, '1'}" not in q):
        raise ValueError('Unsupported installed thermal-liquid source law')
    model_file = Path(ref['model_path'])
    domain = data['assignment'][path]
    with ZipFile(model_file) as z:
        root = ElementTree.fromstring(z.read('simulink/systems/system_root.xml'))
    def params(p):
        block = one(x for x in root.findall('Block') if x.get('Name')==p.rsplit('/',1)[-1])
        return {x.get('Name'):x.text for x in block.iter('P')}
    b,f = params(path),params(domain)
    def val(values,key,unit):
        raw_unit = values[key+'_unit']
        if raw_unit==unit:
            return float(one(literal_vector(values[key])))
        return mask_scalar(values[key],raw_unit,unit)
    if b['SourceFile']!='ecc_buffer_coupled_offset.conservative_buffer' or f['table_dimensions']!='1':
        raise ValueError('Do not extrapolate this audit to other component laws or property modes')
    if f['k_TLU_2_unit']!='mW/m/K':
        raise ValueError('Unexpected one-dimensional conductivity units')
    area = val(b,'port_area','m^2'); diameter = sqrt(4*area/pi)
    aspect = val(f,'max_aspect_ratio','1') if 'max_aspect_ratio' in f else 5.
    table = data['tables'][domain]; t = table['u'].grid[0]
    k = literal_vector(f['k_TLU_2'])*.001
    if k.shape!=t.shape or not np.array_equal(literal_vector(f['T_TLU']),t):
        raise ValueError('Property lookup and compiled conductivity grid differ')
    cp = float(table['cp']([[293.15,val(f,'p_atm','Pa')]])[0])
    return dict(block_path=path, liquid_junction_faces=faces, physical_H_connections=[],
                component_source=b['SourceFile'], port_area_m2=area, hydraulic_diameter_m=diameter,
                tank_area_m2=val(b,'tank_area','m^2'),gravity_m_s2=val(b,'gravity','m/s^2'),
                conductance_kg_s=float(np.interp(293.15,t,k)/cp*area/min(diameter,aspect*diameter)),
                library_port_source=info(source),library_settings_source=info(settings),
                topology=w,model=info(model_file,ref['model_sha256']))


def read_inventories(data, port, ledger):
    time = data['time']; dt = np.diff(time); path = port['block_path']
    v = lambda field,unit: native_value(data,path,field,unit)
    mass, energy, temp, mdot, power, heat = (v(n,u) for n,u in (
        ('stored_mass','kg'),('stored_energy','J'),('T_I','K'),('mdot_A','kg/s'),('Phi_A','W'),('Q_H','W')))
    p = signal(data,'pump_pressure_sma_port_b_MPa').reshape(time.shape)*1e6
    head = v('p_I','Pa')+port['gravity_m_s2']*mass/port['tank_area_m2']
    if not np.allclose(p,head,atol=1e-5,rtol=0):
        raise ValueError('The traced pump B pressure disagrees with the installed tank head law')
    table = data['tables'][data['assignment'][path]]
    u_out = table['u'](np.column_stack((temp,p)))
    rho = table['rho'].values
    bounds = port_transport_intervals(mdot,power,p,u_out,port['conductance_kg_s'],(rho.min(),rho.max()))
    t_lo,t_hi = table['u'].grid[0][[0,-1]]
    if (np.any(bounds['mixed_u'][0]<table['u'](np.column_stack((np.full_like(p,t_lo),p)))) or
            np.any(bounds['mixed_u'][1]>table['u'](np.column_stack((np.full_like(p,t_hi),p))))):
        raise ValueError('Cannot use in-domain density bounds for the upwind port temperature')

    end = np.asarray(data['options']['schedule']['stage_end_s'],dtype=float)
    if end.shape!=(4,) or not np.all(np.diff(np.r_[0,end])>0) or end[-1]!=time[-1]:
        raise ValueError('Unexpected physical phase partition')
    stage = np.searchsorted(end,(time[1:]+time[:-1])/2,side='right')+1
    def port_row(sel):
        integrate = lambda trace: float(np.dot(trace[1:][sel],dt[sel]))
        return dict(positive_mass_kg=integrate(np.maximum(mdot,0)),
            negative_mass_kg=integrate(np.minimum(mdot,0)), Phi_A_J=integrate(power), Q_H_J=integrate(heat),
            **{k+'_range_J':[integrate(x) for x in bounds[k]] for k in ('advection','smoothing','flow_work')})
    tank = port_row(np.ones(dt.shape,dtype=bool))
    tank.update(temperature_K=temp[[0,-1]].tolist(),mass_kg=mass[[0,-1]].tolist(),delta_U_J=float(energy[-1]-energy[0]),
                mass_residual_kg=float(mass[-1]-mass[0])-tank['positive_mass_kg']-tank['negative_mass_kg'],
                energy_residual_J=float(energy[-1]-energy[0])-tank['Phi_A_J']-tank['Q_H_J'],
                pressure_head_readback_max_Pa=float(abs(p-head).max()),
                stages=[dict(stage=k,**port_row(stage==k)) for k in range(1,5)])
    pistons = {}
    for side in 'AB':
        g = lambda name,unit: scalar(data,PISTON,f'{name}_{side}',unit)
        dU = lambda key: float(np.diff(g(key,'J')[[0,-1]])[0])
        integrate = lambda key: float(np.dot(g(key,'W')[1:],dt))
        row = dict(delta_U_J=dU('stored_energy'), delta_fluid_U_J=dU('fluid_energy'),
                   delta_elastic_U_J=dU('elastic_energy'),delta_auxiliary_U_J=dU('auxiliary_energy'),
                   Phi_J=integrate('Phi'),Q_J=integrate('Q'),work_J=integrate('work'),
                   temperature_K=g('T','K')[[0,-1]].tolist(),mass_kg=g('stored_mass','kg')[[0,-1]].tolist())
        row['energy_residual_J']=row['delta_U_J']-fsum(row[k] for k in ('Phi_J','Q_J','work_J'))
        row['storage_partition_error_J']=row['delta_U_J']-fsum(row[k] for k in
            ('delta_fluid_U_J','delta_elastic_U_J','delta_auxiliary_U_J'))
        pistons[side]=row
    totals = {k:r['endpoint_energy_change_J'] for k,r in ledger['inventory_rows'].items()}
    # Replay checks compare the same stored quantities, not an added physical acceptance limit.
    if (not isclose(tank['delta_U_J'],totals[BUFFER],abs_tol=1e-10,rel_tol=0) or
            not isclose(fsum(x['delta_U_J'] for x in pistons.values()),totals[PISTON_PAIR],abs_tol=1e-10,rel_tol=0)):
        raise ValueError('Raw inventory endpoints disagree with the sealed signed ledger')
    return dict(native_sensible_fluid_elastic_J=totals, native_total_J=fsum(totals.values()),
                including_chemical_J=fsum(totals.values())+ledger['chemical_storage_change_J'],
                energy_residual_J=ledger['expanded_thermal_residual_J'],SMA_buffer=tank,SE_chambers=pistons)


def prepare(a):
    chain = Chain(a.registration,a.registration_sha256)
    chain.allow_extension(a.extension,a.extension_sha256)
    chain.resume(info(a.progress,a.progress_sha256))
    final = verified(a.final,a.final_sha256); progress = chain.progress(); n = progress['latest_mechanism_passed_cycle']
    if (final['final_verified_progress']!=progress or final['status']!='rolling_public_thermal_pass' or
            final['production_recovery_allowed'] or final['table4_eligible'] or final['error'] is not None or
            final['protected_input_hashes']!=chain.protected or not 20<n<=final['target_cycle']):
        raise ValueError('Require the verified terminal receipt for the native public thermal pass')
    rolling = rolling_thermal(chain.history,chain.limits); last,data = chain.previous[0],chain.previous[-1]
    if (rolling!=last['rolling_thermal_screen'] or not rolling['public_periodic_pass'] or
            any(rolling_thermal(chain.history[:i],chain.limits)['public_periodic_pass'] for i in range(10,n))):
        raise ValueError('Native replay does not confirm the first public thermal pass')
    index = original_window_index(chain,original_sink_paths(temperatures(data)[3]))
    port = port_contract(chain.reference[0],data,a.library)
    rows=[]
    for j,link in enumerate(chain.reviews[-10:],n-9):
        r,_,_,d = chain.previous if j==n else chain.read_passed(link,j)
        metrics = r['observed_mechanism_and_design']['transient_EQ9_EQ10']
        rows.append(dict(cycle=j,review=link,absolute_window_s=[10*(j-1),10*j],
            Eq9_K=metrics['Eq9_fixed_downstream_port_lift_K'],Eq10_W=metrics['Eq10_measured_pipe_flow_declared_cp_W'],
            Eq10_W_per_g=metrics['Eq10_diagnostic_W_per_g'],CHEX_sensor_W=metrics['all_cycle_CHEX_sensor_W'],
            active_SE_mass_g=metrics['active_SE_solid_mass_g'],
            **read_inventories(d,port,r['control_volume_ledger'])))
    out = a.output; out.mkdir()
    index_file = out/'thermal_window_index.json'; write(index_file,index)
    with (out/'slow_inventory_cycles.csv').open('x',encoding='utf-8',newline='') as csv_file:
        writer = csv.writer(csv_file)
        fields=('cycle','Eq9_K','Eq10_W','CHEX_sensor_W','native_total_J','including_chemical_J')
        writer.writerow([*fields,'SMA_buffer_J','SE_A_J','SE_B_J'])
        for r in rows:
            writer.writerow([*(r[k] for k in fields),r['SMA_buffer']['delta_U_J'],
                *(r['SE_chambers'][s]['delta_U_J'] for s in 'AB')])
    summary = out/'slow_inventory_review.json'
    write(summary,dict(schema='ecc_se_native_slow_inventory_v1',chain_final=info(a.final,a.final_sha256),
        sealed_progress=info(a.progress,a.progress_sha256),current_bounded_candidate=progress['last_candidate'],
        index=info(index_file),producer=info(Path(__file__)),public_thermal_replay=rolling,port_contract=port,
        cycle_readback=rows,port_bounds_basis='Installed upwind equation and full property-table density range; '
        'no incoming temperature assumed. Pointwise bounds are integrated on the observed right-endpoint clock.',
        performance_windows_are_not_post_steady=True,inventory_rates_are_not_Eq10_corrections=True))
    print(f'INDEX_SHA256={sha256(index_file)} SUMMARY_SHA256={sha256(summary)}')


def confirm(a):
    s = verified(a.summary,a.summary_sha256); raw = verified(a.recheck,a.recheck_sha256)
    i = s['index']; index = verified(Path(i['path']),i['sha256'])
    if (raw['schema']!='ecc_se_native_original_thermal_recheck_v1' or raw['index_sha256']!=i['sha256'] or
            raw['absolute_ticks']!=index['absolute_ticks'] or raw['sample_count']!=100001 or
            raw['simulation_executed'] or raw['source_state_loaded'] or
            not raw['joined_values_not_interpolated_or_edited'] or
            raw['original_evaluator_sha256']!=sha256(REPO/'Evaluate_HeatDriveECC_Periodicity.m') or
            raw['producer_sha256']!=sha256(REPO/'verification/Review_HeatDriveECC_SENativeThermalWindow.m')):
        raise ValueError('The independent gate receipt does not match this raw window and evaluator')
    stats = raw['original_statistics']; screen = s['public_thermal_replay']
    differences = {key:stats[field]-screen['current_rolling_limits'][key]['value'] for key,field,_ in RMS_FIELDS}
    if not stats['periodic_steady_state'] or not screen['public_periodic_pass'] or max(map(abs,differences.values()))>3e-12:
        raise ValueError('The original MATLAB evaluator does not agree with the native reconstruction')
    last=s['cycle_readback'][-1]; duration=last['absolute_window_s'][1]-last['absolute_window_s'][0]
    write(a.output,dict(schema='ecc_se_native_steady_admission_v1',slow_inventory_review=info(a.summary,a.summary_sha256),
        original_thermal_recheck=info(a.recheck,a.recheck_sha256),current_bounded_candidate=s['current_bounded_candidate'],
        public_thermal_pass=True,native_mechanism_scope_pass=True,original_gate_replay_differences=differences,
        observed_net_inventory_rate_W=last['including_chemical_J']/duration,
        observed_storage_rate_over_transient_Eq10=last['including_chemical_J']/(duration*last['Eq10_W']),
        complete_native_internal_periodicity_verified=False,qualified_fixed_Tc_outer=False,
        reason='The passed public temperature/phase window does not establish return of the measured native energy stocks.',
        new_inventory_threshold_imposed=False,table4_eligible=False,production_recovery_allowed=False))
    print(f'FINAL_JSON={a.output.resolve()} SHA256={sha256(a.output)}')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode',required=True)
    for name,func,paths in (('prepare',prepare,('registration','extension','progress','final')),
                           ('confirm',confirm,('summary','recheck'))):
        p = modes.add_parser(name); p.set_defaults(func=func)
        for k in paths:
            p.add_argument('--'+k,type=Path,required=True); p.add_argument('--'+k+'-sha256',required=True)
        p.add_argument('--output',type=Path,required=True)
        if name=='prepare': p.add_argument('--library',type=Path,required=True)
    args = parser.parse_args()
    args.func(args)
