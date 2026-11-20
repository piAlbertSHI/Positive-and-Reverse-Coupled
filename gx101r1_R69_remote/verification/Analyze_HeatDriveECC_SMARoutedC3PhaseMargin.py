"""Localize a rejected C3 phase swing without rerunning or changing the model."""
import argparse
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from Review_HeatDriveECC_SMARoutedColdProbe import peak, read_trace
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmC3 import ARM, WINDOW, local_cycle, mechanism_context, registered_inputs
from Run_HeatDriveECC_SMARoutedWarmHandoff import DT, MODEL, REPO, arm_packets, info, record, sha256, verify_protected


def sma_stress(xma, xmr, o):
    g, a, r = o['geometry'], o['material']['SMA'], o['material']['SE']
    ratio = g['S_r_m2']/g['S_a_m2']
    denom = g['L_a_m']*ratio/a['E_m_Pa']+g['L_r_m']/r['E_m_Pa']
    return ratio*(g['L_a_m']*a['epsilon_T']*(1-xma)-g['L_r_m']*r['epsilon_T']*xmr)/denom


def frozen_forward_limit(temp, phase, se_mean, opts, target):
    """Conditional fixed point with the observed one-sided phase floor, not a new run."""
    m = opts['material']['SMA']
    width = m['T_As_K']-m['T_Ms_K']
    c_m = m['C_M_Pa_per_K']
    if (not 0 < target < 1 or width <= 0 or c_m <= 0 or not 0 <= se_mean <= 1
            or temp.shape != phase.shape or not np.all((phase >= 0) & (phase <= 1))):
        raise ValueError('Invalid frozen phase coordinates')

    def projected(mean, uniform_cooling=0.):
        sigma = sma_stress(mean, se_mean, opts)
        return np.clip((m['T_As_K'] + sigma/c_m - temp + uniform_cooling)/width, phase, 1.)

    low = float(phase.mean())
    limit = float(brentq(lambda x: projected(x).mean()-x, low, 1., xtol=1e-14)) if low < 1 else low
    drop = 0.
    if limit < target:
        high = float(np.max(temp) - (m['T_Ms_K'] + sma_stress(target, se_mean, opts)/c_m)+1.)
        drop = float(brentq(lambda d: projected(target, d).mean()-target, 0., high, xtol=1e-12))
    return dict(frozen_equilibrium_mean_xM=limit, further_mean_xM_at_unchanged_frozen_inputs=limit-low,
                conditional_uniform_solid_cooling_to_target_K=drop, target_mean_xM=target,
                observed_temperature_and_SE_phase_frozen=True, SMA_stress_recomputed_on_mean_phase=True,
                measured_state_modified=False, not_a_longer_stage_or_sink_temperature_prediction=True)


def hhex_observations(d, stock, clock):
    t = d['time']
    p, hx = stock['block_path'], stock['pipe_temperature_proxy_path']
    get = lambda q,k,u: read_trace(d['native'], q, k, u, t)
    sig = lambda k: read_trace(d['workspace'], MODEL, k, 'model-signal', t)[:,0]
    a,b = 5000,8500
    j = slice(a+1,b+1)
    interval = np.diff(clock[a:b+1])
    mdot = get(p,'mdot_A','kg/s')
    pipe_in = get(hx,'mdot_A','kg/s')
    pipe_out = get(hx,'mdot_B','kg/s')
    link = peak(mdot+pipe_in)
    discharge = np.maximum(-mdot[j],0.)
    transported = float(interval@discharge)
    stock_mass = get(p,'stored_mass','kg')
    if link > 1e-11 or transported <= 0 or not float(interval@pipe_in[j]) > 0 > float(interval@pipe_out[j]):
        raise ValueError('Stage-3 observations do not show the expected true HHEX flow direction')
    stock_temp = get(p,'T_I','K')
    energy = get(p,'stored_energy','J')
    hhex_A = sig('cv_hhex_sma_a_T_K')
    hhex_B = sig('cv_hhex_sma_b_T_K')
    sink = get(hx.rsplit('/',1)[0]+'/HotSinkMass','T','K')
    weighted = lambda q: float(interval@(discharge*q[j])/transported)
    return dict(stage3_absolute_s=clock[[a,b]].tolist(), stage3_stock_T_K=stock_temp[[a,b]].tolist(),
        independently_measured_stock_discharge_kg=transported, stock_turnover=transported/float(stock_mass[a]),
        mean_discharge_weighted_stock_K=weighted(stock_temp), mean_HHEX_SMA_inlet_A_K=weighted(hhex_A),
        mean_HHEX_SMA_exit_B_K=weighted(hhex_B), HHEX_sink_K=sink[[a,b]].tolist(),
        mean_HHEX_exit_minus_sink_K=weighted(hhex_B-sink),
        HHEX_stage3_heat_rejected_from_SMA_liquid_J=float(-interval@get(hx,'Q_H','W')[j]),
        stock_stage3_delta_J=float(energy[b]-energy[a]), stock_net_cycle_delta_J=float(energy[-1]-energy[0]),
        stock_A_to_HHEX_A_mass_link_max_abs_kg_s=link,
        independently_detected_outlet_not_assumed_from_valve_name=True)


def phase_margin(d, clock):
    t=d['time']
    o=d['options']
    m=o['material']['SMA']
    c_m=m['C_M_Pa_per_K']
    get = lambda k: read_trace(d['workspace'], MODEL, k, 'model-signal', t)
    q, temp=get('ECC_constitutive21_output'),get('SMA_Tx21_internal')
    if q.shape!=(10001,252) or temp.shape!=(10001,21):
        raise ValueError('Missing named 21-node constitutive and temperature observations')
    x, y, measured, drive, rate=q[:,42:63],q[:,63:84],q[:,84:105],q[:,168:189],q[:,210:231]
    mean, other=x.mean(axis=1),y.mean(axis=1)
    k=np.r_[5050:8499,8550:9999]
    sigma=sma_stress(mean,other,o)
    inverted=m['T_As_K']+(m['T_Ms_K']-m['T_As_K'])*x+(measured-drive)/c_m
    err=peak(inverted[k]-temp[k-1])
    eq=peak(measured-sigma[:,None])
    if err>1e-6 or eq>1e-4:
        raise ValueError('Recorded force/forward drive do not match the actual one-tick-lag material law')
    target=float(o['validation']['min_sma_phase_swing'])
    after_heating=float(mean[1:5001].min())
    rows={}
    for name,j in (('before_stage4',8499),('before_next_cycle_event',9999)):
        worst=int(x[j].argmin())
        frozen=frozen_forward_limit(temp[j-1],x[j],float(other[j]),o,target+after_heating)
        rows[name]=dict(time_s=float(clock[j]), SMA_mean_xM=float(mean[j]), SE_mean_xM=float(other[j]),
            worst_SMA_node_one_based=worst+1, worst_node_xM=float(x[j,worst]),
            SMA_kernel_input_temp_mean_K=float(temp[j-1].mean()), SMA_kernel_input_temp_max_K=float(temp[j-1].max()),
            observed_SMA_stress_Pa=float(measured[j,0]), observed_forward_drive_range_Pa=[float(drive[j].min()),float(drive[j].max())],
            nodes_with_nonpositive_forward_drive=int((drive[j]<=0).sum()),
            worst_node_forward_rate_per_s=float(rate[j,worst]), conditional_frozen_inputs=frozen)
    new_max=float(mean[5001:10000].max())
    return dict(absolute_cycle_s=clock[[0,-1]].tolist(), project_SMA_phase_swing_floor=target,
        observed_SMA_mean_full_window_swing=float(np.ptp(mean)), observed_SMA_peak_clock_s=float(clock[mean.argmax()]),
        post_heating_SMA_mean_xM=after_heating, observed_SMA_new_cooling_maximum_xM=new_max,
        observed_new_cooling_swing=new_max-after_heating,
        observed_SMA_mean_at_next_cycle_event=float(mean[-1]), frozen_snapshots=rows,
        forward_drive_inverse_relative_to_actual_one_tick_lag_max_abs_K=err,
        frozen_compatible_SMA_stress_max_abs_difference_Pa=eq)


def diagnose_cycle(d, stock, clock):
    return dict(phase_margin(d,clock),hhex=hhex_observations(d,stock,clock))


def main(a):
    spec=verified(a.inputs,a.inputs_sha256)
    if spec['schema']!='ecc_sma_routed_C3_phase_localization_inputs_v1' or spec['production_recovery_allowed'] or spec['table4_eligible']:
        raise ValueError('This is an evidence-only analysis')
    r=spec['registration']
    a.registration=REPO/r['repo_path'];a.registration_sha256=r['sha256']
    c,s,context,*_=registered_inputs(a)
    sources={str(REPO/p): h for p,h in spec['implementation'].items()}
    verify_protected(sources)
    result=record(spec['rejected_C3_result'])
    terminal=record(result['terminal_decision'])
    readback=record(result['readback'])
    x=result['MATLAB']['execution']
    e=record(x)
    if (result['MATLAB']['process_exit']!=1 or not e['collection_complete'] or not e['physics_completed']
            or result['candidate_written'] or terminal['written'] or readback['C3_scope_pass']
            or readback['C3_failed_cycle_checks']!=['phase_swing_targets']
            or readback['exact_warm_prefix']['bitwise_matching_trace_keys']!=750):
        raise ValueError('Not the completed rejected phase-only C3')
    folder=Path(x['path']).parent
    if folder.resolve()!=(Path(c['fresh_output_root'])/ARM).resolve():
        raise ValueError('Wrong C3 evidence packet root')
    now,full,_=arm_packets(e,folder,*WINDOW)
    _,template,*_=mechanism_context(s,context)
    ref_clock=next(iter(context['groups']['native'].values()))['time_s']
    stock=next(z for z in context['design']['routes'] if z['tag']=='hhex_sma')
    rows=[]
    for i in range(3):
        start=i*10000
        data, origin, clock=(full, WINDOW[0], now) if i==2 else (
            context['full'], 0, ref_clock[start:start+10001])
        body=local_cycle(context,data,origin,start,template)
        rows.append(dict(cycle=i+1,**diagnose_cycle(body,stock,clock)))
    output=folder/'C3_phase_margin_readback.json'
    write(output,dict(schema='ecc_sma_routed_C3_phase_margin_readback_v1',
        evidence_registration=info(a.inputs,a.inputs_sha256), analyzer=info(Path(__file__)),
        original_C2_execution=s['C2_execution'], observed_C3_execution=x, independent_C3_readback=result['readback'],
        bound_kernel_sha256=sources, cycles=rows, existing_gate_changed=False, simulation_calls=0,
        production_recovery_allowed=False, periodic_gate_evaluated=False, Table4_eligible=False))
    print('PHASE_MARGIN_JSON='+str(output)+' SHA256='+sha256(output))
    return 0


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs',type=Path,required=True)
    p.add_argument('--inputs-sha256',required=True)
    raise SystemExit(main(p.parse_args()))
