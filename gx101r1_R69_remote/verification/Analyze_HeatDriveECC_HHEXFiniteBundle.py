"""Size a constant-charge HHEX tube bundle before any new native integration."""
import argparse
import json
import math
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import h5py
import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_TLDomainInventory import literal_vector
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import peak, read_trace
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE, WINDOW
from Run_HeatDriveECC_HHEXOrderFixture import MODEL, RUNNER, STEPS, actual_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, arm_packets, info, record, same_record, verify_protected,
)


SCHEMA = 'ecc_sma_hhex_finite_parallel_screen_v1'
LAW_ROOT = Path('C:/Program Files/MATLAB/R2025b/toolbox/physmod/simscape/library/m')
ROOT_MODEL = 'heatdrive_ecc_coupled_se21'
NOMINAL_COUNT = 6
LAMINAR_NU = 3.66


def mask_parameters(model, names):
    found = {}
    with ZipFile(model) as slx:
        for key in slx.namelist():
            if not (key.startswith('simulink/systems/system') and key.endswith('.xml')):
                continue
            for b in ET.fromstring(slx.read(key)).findall('Block'):
                name = b.get('Name')
                if name in names:
                    if name in found:
                        raise ValueError(f'Ambiguous original mask: {name}')
                    found[name] = {p.get('Name'):p.text for p in b.iter('P') if 'Name' in p.attrib}
    if found.keys() != set(names):
        raise ValueError('Original pipe, pressure saturation or property table missing')
    return found


def fluid_transport(params):
    if (params['nu_TLU_2_unit'], params['k_TLU_2_unit'], params['T_TLU_unit']) != ('mm^2/s','mW/m/K','K'):
        raise ValueError('Require the original 1D water transport tables with known units')
    table = energy_tables(params)
    rho = table['rho']
    mu = rho.values * (1e-6 * literal_vector(params['nu_TLU_2']))[:,None]
    k = np.broadcast_to((1e-3 * literal_vector(params['k_TLU_2']))[:,None], mu.shape)
    pr = mu * table['cp'].values / k
    if any(np.any(v <= 0) for v in (mu, k, pr)):
        raise ValueError('Invalid viscosity, Prandtl number or conductivity')
    return table | {key: RegularGridInterpolator(rho.grid, values)
                    for key, values in (('mu', mu), ('pr', pr), ('k', k))}


def column_settings(binding, c3, geometry):
    d = record(binding['design'])
    r = record(info(REPO / d['native_program']['path'], d['native_program']['sha256']))
    plan = record(info(Path(r['blow_plan_path']), r['blow_plan_sha256']))
    ws = info(Path(plan['workspace_path']), plan['workspace_sha256'])
    original = info(Path(c3['model_path']), c3['model_sha256'])
    which = ('SMAHotPipe','SMAPressurePI_Saturation','SMA_ThermalLiquidSettings')
    m = mask_parameters(original['path'], which)
    p, sat, settings = (m[k] for k in which)
    with h5py.File(ws['path'], 'r') as f:
        def value(expr):
            if expr in ('D_e','tube_l','sma_pipe_fa','nuh','sma_pressure_pi_min_MPa','pressure_pi_max_MPa'):
                raw = np.asarray(f[expr][()])
                if raw.size != 1 or not np.isfinite(raw).all():
                    raise ValueError(f'Unexpected workspace mask input {expr}')
                return float(raw.item())
            y = literal_vector(expr)
            if len(y) != 1:
                raise ValueError('Expected scalar Pipe mask')
            return float(y[0])
        if [p[k+'_unit'] for k in ('Dh','area','length','length_add','roughness')] != ['m','m^2','m','m','m']:
            raise ValueError('Unexpected original tube geometry units')
        pipe = {k:value(p[k]) for k in ('Dh','area','length','length_add','roughness',
                                       'Re_lam','Re_tur','shape_factor','Nu_lam')}
        limit = [1e6 * value(sat[k]) for k in ('LowerLimit','UpperLimit')]
    if (not all(pipe[k] == geometry[n] for k,n in (('Dh','hydraulic_diameter_m'),('area','bore_area_m2'),
                ('length','length_m'),('length_add','local_loss_length_m')))
            or not math.isclose(pipe['area'], NOMINAL_COUNT*math.pi*pipe['Dh']**2/4, rel_tol=1e-13)
            or pipe['shape_factor'] != 64 or pipe['Nu_lam'] <= LAMINAR_NU or not limit[0] < 0 < limit[1]):
        raise ValueError('The original equal-bore interpretation or pressure command mask changed')
    return pipe, limit, fluid_transport(settings), original, ws


def geometry_at(pipe, count):
    if type(count) is not int or count < NOMINAL_COUNT:
        raise ValueError('The design domain uses integer circular bores at fixed total cross-section')
    return dict(pipe, Dh=math.sqrt(4*pipe['area']/(math.pi*count)))


def blend_weight(x, lo, hi):
    u = np.clip((x-lo)/(hi-lo),0.,1.)
    return u*u*(3.-2.*u)


def haaland(re, dh, roughness):
    return (-1.8*np.log10(6.9/re+(roughness/dh/3.7)**1.11))**-2


def state(table, T, P):
    x = np.column_stack((T,P))
    return tuple(table[k](x) for k in ('mu','pr','k','rho'))


def film(pipe, flow, incoming, wall, liquid, p, table, exterior):
    """Open-boundary operator at imposed positive flow and stated bulk-liquid witness."""
    a,d,l = (pipe[k] for k in ('area','Dh','length'))
    surface = 4*a*l/d
    mif,pif,kif,_ = state(table,incoming,p)
    m,pf,k,_ = state(table,liquid,p)
    mu,pr,k_avg = (mif+m)/2, (pif+pf)/2, (kif+k)/2
    re = flow*d/(a*mu)
    clipped = np.maximum(re,1000.)
    f = haaland(clipped,d,pipe['roughness'])
    turbulent = f/8*(clipped-1000)*pr/np.maximum(1+12.7*np.sqrt(f/8)*(pr**(2/3)-1),1e-6)
    nu = pipe['Nu_lam'] + (turbulent-pipe['Nu_lam'])*blend_weight(re,pipe['Re_lam'],pipe['Re_tur'])
    ntu = np.minimum(30.,nu*surface/(a*pr*np.maximum(re,1e-12)))
    conv = re*a/d*pr*k_avg*-np.expm1(-ntu)
    cond = k*surface/d
    rejected = conv*(incoming-wall) + cond*(liquid-wall)
    if not np.isinf(exterior):
        rejected = exterior*rejected/(exterior+conv+cond)
    return rejected, re


def friction(pipe, flow, T, P, table):
    a,d,l = (pipe[k] for k in ('area','Dh','length'))
    length = l + pipe['length_add']
    mu,_,_,rho = state(table,T,P)
    re = abs(flow)*d/(a*mu)
    f = haaland(np.maximum(re,1.),d,pipe['roughness'])
    lam = flow*mu*pipe['shape_factor']*length/(2*rho*d*d*a)
    turbulent = flow*abs(flow)*f*length/(2*rho*d*a*a)
    return lam + (turbulent-lam)*blend_weight(re,pipe['Re_lam'],pipe['Re_tur'])


def fixture_checkpoints(ref, ex, base, table):
    steps = []
    if [h['step_s'] for h in ref['history']] != STEPS:
        raise ValueError('Reference measure changed native step sequence')
    G = ref['geometry']['native_exterior_conduction_W_K']
    h = ref['benchmark']['target_return_specific_signed_energy_J_kg']
    for (r,t,trace),hist in zip(actual_rows(ex,stop_s=30.), ref['history'], strict=True):
        dt = r['step_s']
        for cycle in (2,3):
            a,b = round((cycle*10-5)/dt),round(cycle*10/dt)
            sl = slice(a,b+1)
            item = dict(step_s=dt, cycle=cycle, clock=t[sl], arms={})
            def observed(arm, component, key, unit):
                return read_trace(trace,f'{MODEL}/{arm}_{component}',key,unit,t)[sl]
            for arm,ext in (('C3Wall',G),('C3Direct',math.inf)):
                f = lambda name,key,unit:observed(arm,name,key,unit)
                q = f('HHEX','mdot_A','kg/s')
                ti = f('Observations','inlet_T_K','K')
                bath = f('Bath','T','K')
                T = f('HHEX','T_I','K')
                P = f('HHEX','p_I','Pa')
                Q = right_integral(t[sl],-f('HHEX','Q_H','W'))
                reconstructed,_ = film(base,q,ti,bath,T,P,table,ext)
                stored, = (p['cycles'][cycle-1]['cold_half_budget'] for p in hist['arms'] if p['name']==arm)
                if abs(stored['rejection_J']-Q) > 1.e-8:
                    raise ValueError('Thermal readback is not the sealed matched reference')
                item['arms'][arm] = dict(flow=q,Tin=ti,Tbath=bath,liquid=T,P=P,
                    measured_rejection_J=Q,reconstructed_rejection_J=right_integral(t[sl],reconstructed),
                    required_rejection_J=stored['inlet_energy_J']-h*stored['mass_return_kg'])
            steps.append(item)
    return steps


def measured_head(c3, ref, base, table, limit, box):
    clock,x,_ = arm_packets(c3,Path(ref['path']).parent,*WINDOW,groups=NATIVE)
    path, = (p for p,k in x if p.endswith('/SMAHotPipe') and k=='p_I')
    # Workspace probes keep their converter unit in the signal contract, not the MAT trace unit tag.
    s = lambda k:read_trace(x,ROOT_MODEL,k,'model-signal',clock)[:,0]
    z = lambda k,u:read_trace(x,path,k,u,clock)
    Q, T, P = (z(k,u) for k,u in (('mdot_A','kg/s'),('T_I','K'),('p_I','Pa')))
    a,b = (s(f'cv_hhex_sma_{f}_P_Pa') for f in 'ab')
    pump_a,pump_b = (1e6*s(f'pump_pressure_sma_port_{f}_MPa') for f in 'ab')
    nominal = friction(base,Q,T,P,table)
    # The head screen covers the resolved forward-flow samples; the fixture still carries every time tick.
    supported = Q >= .005
    abs_pressure = np.stack((a,b,pump_a,pump_b))
    if (not supported.any() or peak(P-(a+b)/2) > 1e-4
            or not box[0] <= abs_pressure.min() <= abs_pressure.max() <= box[1]):
        raise ValueError('Nominal pressures not witnessed on the real HHEX faces')
    case = dict(clock=clock, q=Q, ti=T, p=P, a=a, b=b, pump_a=pump_a, pump_b=pump_b, dp=nominal,
                limit=limit, box=box, supported=supported, rho=table['rho']((T,P)))
    diagnostics = dict(max_resolved_pressure_reconstruction_error_Pa=peak((a-b-nominal)[supported]),
                       real_pressure_command_span_Pa=[float((pump_b-pump_a).min()),float((pump_b-pump_a).max())],
                       active_forward_mass_fraction=float(right_integral(clock,np.where(supported,Q,0.))/
                                                          right_integral(clock,np.maximum(Q,0.))))
    return case, diagnostics


def score(pipe, table, cases, native_need, heat_discrepancy, head, pressure_discrepancy, G):
    windows = []
    for w in cases:
        t = w['clock']
        a,b = (w['arms'][k] for k in ('C3Wall','C3Direct'))
        T = (a['liquid'], b['liquid'], np.minimum(a['Tin'],a['Tbath']))
        q = a['flow']
        results = [film(pipe,q,a['Tin'],a['Tbath'],v,a['P'],table,G) for v in T]
        v = [right_integral(t,h) for h,_ in results]
        target = max(a['required_rejection_J'],b['required_rejection_J'],native_need)
        re = results[0][1]
        fraction = right_integral(t,np.where(re < pipe['Re_tur'],q,0.))/right_integral(t,q)
        windows.append(dict(step_s=w['step_s'], cycle=w['cycle'], rejection_for_three_bulk_temperature_witnesses_J=v,
                            target_no_net_inventory_credit_J=target, conservative_score_J=min(v)-target-heat_discrepancy,
                            observed_clock_mass_fraction_below_turbulent_blend_limit=float(fraction)))
    H = head
    ix = H['supported']
    increment = friction(pipe,H['q'],H['ti'],H['p'],table)-H['dp']
    extra = np.maximum(increment,0.)
    # Only consume the remaining recorded pump and absolute pressure room; a real header loss is not presumed.
    room_dp = (H['pump_b']-H['pump_a']-H['limit'][0]) - extra
    room_abs = H['box'][1] - np.maximum(H['a'],H['pump_a']) - extra
    available = float(min(room_dp[ix].min(),room_abs[ix].min()) - pressure_discrepancy)
    return dict(windows=windows, minimum_thermal_score_J=min(w['conservative_score_J'] for w in windows),
                extra_pipe_pressure_drop_peak_Pa=float(extra[ix].max()),
                additional_hydraulic_work_on_C3_cycle_J=right_integral(H['clock'], extra*np.maximum(H['q'],0)/H['rho']),
                remaining_pressure_room_Pa=available)


def run(reg, receipt, output):
    s = record(reg)
    if (s['schema']!=SCHEMA or s['channel_counts']!=list(range(6,25)) or s['new_laminar_Nu']!=LAMINAR_NU
            or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Require the registered fixed-charge bundle screen')
    f = record(s['reference_four_arm'])
    b, ex = record(f['binding']), record(f['execution'])
    if (not f['component_physics_pass'] or f['closed_loop_gate_evaluated'] or ex['full_network_simulated']
            or not same_record(b['registration'],s['source_fixture_registration'])
            or not same_record(ex['forcing'],b['forcing'])):
        raise ValueError('Require the independent passing matched reference and its original forcing')
    check_producer(RUNNER+'.m',ex['execution_commit'],ex['producer_sha256'])
    c = record(b['C3_execution'])
    pipe, limit, table, model, ws = column_settings(b,c,f['geometry'])
    design = record(b['design'])
    box = design['pressure_design']['original_pressure_box_Pa']
    keep = [reg,s['reference_four_arm'],f['binding'],f['execution'],ex['fixture_model'],b['forcing'],b['C3_execution'],
            model,ws,*c['packets'].values(),*map(lambda w:w['packet'],ex['runs'])]
    laws = [info(LAW_ROOT/path,sha) for path,sha in s['installed_laws'].items()]
    verify_protected({p['path']:p['sha256'] for p in keep+laws})
    cases = fixture_checkpoints(f,ex,pipe,table)
    native_r = f['benchmark']['additional_rejection_or_inlet_reduction_relative_to_actual_C3_J']
    native_need = f['benchmark']['required_rejection_with_zero_cold_half_net_energy_storage_J']
    baseline_bias = max(abs(a['reconstructed_rejection_J']-a['measured_rejection_J'])
                        for w in cases for a in w['arms'].values())
    fixture_basis = max(abs(w['arms']['C3Wall']['required_rejection_J']-w['arms']['C3Wall']['measured_rejection_J']-native_r)
                        for w in cases)
    discrepancy = baseline_bias+fixture_basis
    hd, pd = measured_head(c,b['C3_execution'],pipe,table,limit,box)
    G = f['geometry']['native_exterior_conduction_W_K']
    p_bias = pd['max_resolved_pressure_reconstruction_error_Pa']
    rows = []
    for n in s['channel_counts']:
        q = geometry_at(pipe,n)
        old = score(q,table,cases,native_need,discrepancy,hd,p_bias,G)
        new = score(dict(q,Nu_lam=LAMINAR_NU),table,cases,native_need,discrepancy,hd,p_bias,G)
        rows.append(dict(channels=n, diameter_m=q['Dh'], original_nu_only_diagnostic=old, round_tube=new,
                         candidate=bool(new['minimum_thermal_score_J']>0 and new['remaining_pressure_room_Pa']>0)))
    selected = next((r for r in rows if r['candidate']),None)
    methods = ('Frozen waveform stresses from measured intact/ideal liquid bulk and local colder source/sink level; '
               'minimum across these stresses is not a full dynamic or fabrication bound. No fit to capacity or phase. '
               'Pressure head is a directional envelope at measured temperatures with native C3 flow held; no header loss measured.')
    summary = dict(schema='ecc_sma_hhex_finite_parallel_readback_v1',registration=reg,reference_four_arm=s['reference_four_arm'],
        original_model=model,workspace=ws,screen_producer=receipt,pipe=pipe,pressure_command_limits_Pa=limit,pressure_box_Pa=box,
        geometry=f['geometry'],native_need_J=native_need,benchmark=f['benchmark'],forcing=b['forcing'],pressure_replay=pd,
        steps_s=STEPS,
        reference_heat_replay=[dict(step_s=w['step_s'],cycle=w['cycle'],arms={n:{k:v for k,v in a.items() if k.endswith('_J')}
                              for n,a in w['arms'].items()}) for w in cases],
        reference_heat_reconstruction_error_J=baseline_bias,open_vs_native_excess_discrepancy_J=fixture_basis,
        heat_score_discount_J=discrepancy,new_laminar_Nu=LAMINAR_NU,
        count_sweep=rows,selected=None if selected is None else dict(channels=selected['channels'],diameter_m=selected['diameter_m'],
            screening_minimum_thermal_score_J=selected['round_tube']['minimum_thermal_score_J'],
            screening_remaining_pressure_room_Pa=selected['round_tube']['remaining_pressure_room_Pa']),
        screening_only=True,native_component_pass=False,production_recovery_allowed=False,Table4_eligible=False,scope=methods)
    output.parent.mkdir(exist_ok=False)
    write(output,summary)
    print('FINAL_JSON='+json.dumps(info(output)|dict(selected=summary['selected'])))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    a = cli.parse_args()
    reg = info(a.registration,a.registration_sha256)
    s = record(reg)
    run(reg,info(Path(__file__)),Path(s['screen_output']))
