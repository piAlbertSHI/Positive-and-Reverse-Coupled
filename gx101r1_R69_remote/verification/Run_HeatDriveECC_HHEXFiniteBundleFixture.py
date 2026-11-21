"""Integrate one screened HHEX bore bundle under prescribed and finite shared-sink boundaries."""
import argparse
import json
from pathlib import Path
import subprocess

import h5py
import numpy as np
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Analyze_HeatDriveECC_HHEXFiniteBundle import LAW_ROOT, LAMINAR_NU, column_settings, friction, geometry_at
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import peak, read_trace
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE, WINDOW
from Run_HeatDriveECC_HHEXLoadExteriorFixture import CHARGE, review_arm
from Run_HeatDriveECC_HHEXOrderFixture import FINITE_BUNDLE, MODEL, RUNNER, STEPS, actual_rows, topology_checks
from Run_HeatDriveECC_HHEXPipeWrapFixture import same_forcing
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, arm_packets, info, matlab_string, record, same_record, verify_protected,
)


def checked_inputs(reg):
    s = record(reg)
    screen = record(s['screen'])
    selected = screen['selected']
    f = record(screen['reference_four_arm'])
    b = record(f['binding'])
    e = record(f['execution'])
    old = record(b['registration'])
    if (s['schema'] != FINITE_BUNDLE or s['steps_s'] != STEPS or (s['period_s'],s['periods']) != (10,3)
            or s['production_recovery_allowed'] or s['table4_eligible']
            or not screen['screening_only'] or screen['native_component_pass'] or not selected
            or min(selected['screening_minimum_thermal_score_J'],selected['screening_remaining_pressure_room_Pa']) <= 0
            or screen['new_laminar_Nu'] != LAMINAR_NU or not f['component_physics_pass']
            or f['closed_loop_gate_evaluated'] or s['outlet_valve'] != old['outlet_valve']
            or not same_record(screen['forcing'],b['forcing'])):
        raise ValueError('Only the registered finite design, with the exact completed C3 drive')
    arms = [dict(name=name,cells=1,stock_upstream=False,load_case='C3',ideal_exterior=False,finite_sink=finite,
                 bundle_channels=selected['channels'],bundle_diameter_m=selected['diameter_m'],bundle_laminar_Nu=LAMINAR_NU)
            for name,finite in (('BundleLocked',False),('BundleFinite',True))]
    if s['arms'] != arms:
        raise ValueError('The native fixture must run only the selected geometry')
    check_producer('Analyze_HeatDriveECC_HHEXFiniteBundle.py',s['screen_producer_commit'],screen['screen_producer']['sha256'])
    c3 = record(b['C3_execution'])
    nominal,_,table,model,ws = column_settings(b,c3,screen['geometry'])
    if not same_record(model,screen['original_model']) or not same_record(ws,screen['workspace']) or nominal!=screen['pipe']:
        raise ValueError('The physical source should be the original downstream C3 model')
    law_hashes = record(screen['registration'])['installed_laws'] | s['additional_installed_laws']
    refs = [reg,s['screen'],screen['registration'],screen['reference_four_arm'],f['binding'],f['execution'],
            b['C3_execution'],b['forcing'],model,ws,*c3['packets'].values(),
            *(info(LAW_ROOT/k,v) for k,v in law_hashes.items())]
    keep = {r['path']:r['sha256'] for r in refs}
    verify_protected(keep)
    forcing = loadmat(b['forcing']['path'],variable_names=['time_s','commands'],simplify_cells=True)
    clock, traces,_ = arm_packets(c3,Path(b['C3_execution']['path']).parent,*WINDOW,groups=NATIVE)
    pipe = b['source_pipe']['block_path'].rsplit('/',1)[0]+'/HotPipe'
    hx_se = -read_trace(traces,pipe,'Q_H','W',clock)
    if forcing['commands'].shape != (30001,4) or len(hx_se)!=10001:
        raise ValueError('Wrong original C3/SE cycle shape')
    expanded = np.column_stack((forcing['commands'],np.r_[hx_se[0],np.tile(hx_se[1:],3)]))
    with h5py.File(ws['path'],'r') as w:
        val = lambda name: float(w[name][()].item())
        sink = dict(capacity_J_K=val('hot_sink_mass_kg')*val('thermal_mass_cp_ref'),
                    initial_temperature_K=val('hot_sink_T_init'),ambient_temperature_K=val('ambient_T_init'),
                    ambient_conduction_W_K=val('hot_sink_ambient_G_W_per_K'))
    raw = dict(time_s=forcing['time_s'],commands=expanded)
    p = dict(geometry_at(nominal,selected['channels']),Nu_lam=LAMINAR_NU)
    b = dict(b,registration=reg,reference_model=model,original_forcing=b['forcing'],screen=s['screen'],
             measured_SE_boundary=dict(C3_execution=b['C3_execution'],native_path=pipe,
                                       signal='negative Q_H into SE fluid, positive into copied sink',ticks=list(WINDOW)))
    del b['forcing']
    return s,screen,f,e,b,raw,table,p,sink,keep


def audit_finite_sink(t, val, expected, target_Q):
    T = val('Bath','T','K')
    Q_se = val('SEInput','Q','W')
    Q_amb = val('Ambient','Q','W')
    ambient_link = val('AmbientLink','Q','W')
    dT = val('AmbientLink','T','K')
    Q = -val('HHEX','Q_H','W')+Q_se-Q_amb
    err = dict(SE_measurement_W=peak(Q_se-target_Q),sink_constitutive_W=peak(Q-val('Bath','Q','W')),
        ambient_faces_W=peak(ambient_link-Q_amb),ambient_law_W=peak(ambient_link-expected['ambient_conduction_W_K']*dT),
        ambient_temperature_K=peak(T-dT-expected['ambient_temperature_K']),
        initial_temperature_K=abs(float(T[0])-expected['initial_temperature_K']),
        sink_energy_J=peak(expected['capacity_J_K']*(T-T[0])-np.r_[0.,np.cumsum(Q[1:]*np.diff(t))]))
    limits = dict(SE_measurement_W=1e-8,sink_constitutive_W=1e-8,ambient_faces_W=1e-8,
                  ambient_law_W=1e-8,ambient_temperature_K=1e-8,initial_temperature_K=1e-6,sink_energy_J=ENERGY_ATOL_J)
    return dict(errors=err,all_pass=all(err[k]<=v for k,v in limits.items()),temperature_K=[float(T.min()),float(T.max())],
                copied_parameters=expected,source_SE_full_J=right_integral(t,Q_se),ambient_full_J=right_integral(t,Q_amb),
                change_in_sink_energy_J=expected['capacity_J_K']*float(T[-1]-T[0]))


def audit(inputs, binding, src, log, code):
    s,screen,f,old,b,_,table,p,sink,keep=inputs
    root = Path(s['fresh_output_root']).resolve()
    e = record(src)
    actual_binding = record(binding)
    if (Path(src['path']).resolve()!=root/'fixture'/'execution.json' or not e['collection_complete']
            or e['simulation_calls']!=2 or e['source_OP_loaded_or_saved'] or e['full_network_simulated']
            or e['production_recovery_allowed'] or e['Table4_eligible']
            or e['registration_sha256']!=b['registration']['sha256'] or e['binding_sha256']!=binding['sha256']
            or e['V6_fixed_observed_opening']!=old['V6_fixed_observed_opening']
            or e['V6_source_command_sha256']!=b['source_valve_command_sha256'] or e['arms']!=s['arms']
            or not same_record(e['forcing'],actual_binding['forcing']) or e['finite_sink']!=sink):
        raise ValueError('The native fixture violated a sealed input or source/stock scope')
    check_producer(RUNNER+'.m',e['execution_commit'],e['producer_sha256'])
    g = e['geometry']['BundleLocked']
    base = screen['geometry']
    equal = ('bore_area_m2','length_m','local_loss_length_m','outer_wall_area_m2',
             'outer_wall_thickness_m','outer_wall_conductivity_W_mK')
    if (g!=e['geometry']['BundleFinite'] or any(g[k]!=base[k] for k in equal)
            or g['hydraulic_diameter_m']!=p['Dh'] or g['laminar_Nu']!=p['Nu_lam']
            or g['equivalent_circular_channel_count']!=screen['selected']['channels']):
        raise ValueError('Actual geometry/film differed from the fixed-charge selected bundle')
    geom = dict(g,pipe_liquid_mass_kg=base['pipe_liquid_mass_kg'],
                native_exterior_conduction_W_K=base['native_exterior_conduction_W_K'],
                wetted_area_m2=4*g['bore_area_m2']*g['length_m']/g['hydraulic_diameter_m'])
    nets = topology_checks(e,s)
    raw = loadmat(e['forcing']['path'],variable_names=['time_s','commands'],simplify_cells=True)
    old_key = 'excess_without_storage_credit_vs_observed_C2_J'
    history = []
    for j,(r,t,traces) in enumerate(actual_rows(e,stop_s=30.)):
        cmd = np.column_stack([np.interp(t,raw['time_s'],c) for c in raw['commands'].T])
        x, = (x for x in f['history'][j]['arms'] if x['name']=='C3Wall')
        h = screen['benchmark']['target_return_specific_signed_energy_J_kg']
        view = []
        for a in s['arms']:
            tag = MODEL+'/'+a['name']+'_'
            val = lambda n,k,u:read_trace(traces,tag+n,k,u,t)
            z = review_arm(a,t,traces,b,geom,table,screen['pressure_box_Pa'],cmd,h,imposed_bath=not a['finite_sink'])
            p_in = val('Observations','inlet_P_Pa','Pa')
            p_joint = val('Observations','joint_P_Pa','Pa')
            pp = val('HHEX','p_I','Pa')
            lo,hi = screen['pressure_box_Pa']
            q = val('HHEX','mdot_A','kg/s')
            yp = friction(p,q,val('HHEX','T_I','K'),pp,table)
            z['pipe_port_A_B_pressure_drop_peak_Pa'] = peak(p_in-p_joint)
            pressure_err = peak(yp-(p_in-p_joint))
            z['pipe_pressure_replay_error_Pa'] = pressure_err
            z['checks']['signed_pressure_faces_and_pipe_law'] = bool(
                lo <= p_joint.min() <= p_joint.max() <= hi and peak(pp-(p_in+p_joint)/2) <= 1e-5 and pressure_err<=1e-5)
            start_error = {k:abs(z[k]-x[k]) for k in CHARGE}
            z['equal_original_liquid_cold_charge_difference'] = start_error
            z['checks']['equal_original_liquid_cold_charge'] = all(start_error[k]<=v for k,v in CHARGE.items())
            if a['finite_sink']:
                z['finite_sink'] = audit_finite_sink(t,val,sink,cmd[:,4])
                z['checks']['actual_shared_sink_closed'] = z['finite_sink']['all_pass']
            view.append(z)
        history.append(dict(step_s=r['step_s'],sim_wall_s=r['sim_wall_s'],arms=view))
    margins = np.array([[[-c['cold_half_budget'][old_key] for c in a['cycles'][1:]]
                         for a in step['arms']] for step in history])
    actual = bool(margins.shape==(2,2,2) and np.isfinite(margins).all()
                  and all(all(a['checks'].values()) for w in history for a in w['arms']))
    numerical = peak(margins[0]-margins[1])
    minimum = float(margins.min()-screen['heat_score_discount_J']-numerical)
    candidate = actual and minimum>0
    keep.update({j['path']:j['sha256'] for j in (binding,e['forcing'],e['fixture_model'],e['tl'],e['thermal'])})
    verify_protected(keep)
    out = root/'finite_parallel_native_readback.json'
    write(out,dict(schema='ecc_sma_hhex_finite_parallel_fixture_readback_v1',registration=b['registration'],
        binding=binding,screen=s['screen'],execution=src,log=log,matlab_exit=code,geometry=geom,topology=nets,history=history,
        minimum_late_margin_after_native_scope_and_step_allowance_J=minimum,measured_late_C2_energy_margins_J=margins.tolist(),
        step_difference_J=numerical,prior_scope_allowance_J=screen['heat_score_discount_J'],component_physics_pass=actual,
        candidate_for_independent_cold_C1_design_review=candidate,closed_loop_mechanism_or_steady_evaluated=False,
        shared_sink_scope='One copied finite thermal mass, original passive ambient path, fixed ambient and replayed SE heat. '
          'No SMA/SE material, controller or dynamic SE feedback is integrated; no measured header maldistribution.',
        production_recovery_allowed=False,Table4_eligible=False))
    print('FINAL_JSON='+json.dumps(info(out)|dict(component_physics_pass=actual,cold_C1_design_review=candidate)))
    return 0 if candidate else 2


def run(a):
    ref = info(a.registration,a.registration_sha256)
    inputs = checked_inputs(ref)
    if a.preflight:
        print(json.dumps(dict(proposed_pipe=inputs[7],finite_sink=inputs[8],input_shape=list(inputs[5]['commands'].shape))))
        return 0
    s,_,_,_,b,raw,*_ = inputs
    root = Path(s['fresh_output_root']).resolve()
    tag = root/'binding.json'
    log = root/'matlab_stdout.log'
    if a.audit_only:
        bound = info(tag)
        z = record(bound)
        if any(z[k]!=v for k,v in b.items()):
            raise ValueError('Not the registered native integration')
        f = info(Path(z['forcing']['path']),z['forcing']['sha256'])
        if not same_forcing(loadmat(f['path'],variable_names=['time_s','commands'],simplify_cells=True),raw):
            raise ValueError('The combined commands are not identical to the sealed observations')
        return audit(inputs,bound,info(root/'fixture'/'execution.json',a.audit_only),info(log),0)
    root.mkdir()
    p = root/'forcing.mat'
    with p.open('xb') as stream:
        savemat(stream,raw,do_compression=True)
    write(tag,b|{'forcing':info(p)})
    bound = info(tag)
    args = (REPO,a.registration,a.registration_sha256,bound['path'],bound['sha256'],root/'fixture')
    cmd = f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    with log.open('xb') as stream:
        code = subprocess.run([str(a.matlab),'-wait','-batch',cmd],cwd=root,stdout=stream,stderr=subprocess.STDOUT).returncode
    final = [json.loads(x.split('=',1)[1]) for x in log.read_text(encoding='utf-8',errors='replace').splitlines()
             if x.startswith('FINAL_JSON=')]
    if code or len(final)!=1 or not final[0]['collection_complete']:
        print('FAILED_EXECUTION='+json.dumps(dict(matlab_exit=code,log=info(log),terminal=final)))
        return 2
    return audit(inputs,bound,{k:final[0][k] for k in ('path','sha256')},info(log),code)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--audit-only',metavar='EXECUTION_SHA256')
    mode.add_argument('--preflight',action='store_true')
    args = cli.parse_args()
    args.registration = args.registration.resolve(strict=True)
    if args.matlab:
        args.matlab = args.matlab.resolve(strict=True)
    raise SystemExit(run(args))
