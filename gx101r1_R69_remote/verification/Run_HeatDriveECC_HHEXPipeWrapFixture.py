"""Bracket HHEX inventory with equal halves of the same pipe under native C2 forcing."""
import argparse
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import numpy as np
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_CoupledCVBalance import native_value
from Analyze_HeatDriveECC_CoupledCVTrajectories import geometric_value
from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from Analyze_HeatDriveECC_HHEXStageSequencing import hhex_ports
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_HHEXOrderFixture import (
    RUNNER, STEPS, V2, WRAP, actual_rows, arm_review, enthalpy_temperature, topology_checks,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, matlab_string, record, same_record, sha256, verify_protected


DT = .001
FLOOR = .005
PERIODS = 3
PERIOD_TICKS = 10000
ARMS = [dict(name=name,cells=1,stock_upstream=False,pipe_wrap=wrap)
        for name,wrap in (('Downstream',False),('Wrap',True))]


def program(clock, mdot, phi, bath, tab, p0, max_projection):
    validate_grid(clock,10.,20.,DT)
    if any(x.shape!=clock.shape or not np.isfinite(x).all() for x in (mdot,phi,bath)):
        raise ValueError('Require one complete sealed native cycle of inlet forcing')
    supported=mdot>=FLOOR;forward=np.maximum(mdot,0.)
    if supported.sum()<2:
        raise ValueError('No resolved positive-flow inlet enthalpy')
    h=phi[supported]/mdot[supported]
    T=enthalpy_temperature(tab,h,np.full_like(h,p0))
    y=np.column_stack([forward,np.interp(clock,clock[supported],T),bath])
    total=DT*forward[1:].sum()
    loss=DT*(np.maximum(-mdot[1:],0.).sum()+forward[1:][~supported[1:]].sum())
    if not 0<=loss<=max_projection*total:
        raise ValueError('Excluded reversal and unresolved enthalpy cover too much of the native mass dose')
    t=np.arange(PERIODS*PERIOD_TICKS+1)*DT
    commands=np.vstack([y[:1],np.tile(y[1:],(PERIODS,1))])
    diagnostics={}
    for phase,(a,b) in enumerate(zip([0,3500,5000,8500],[3500,5000,8500,10000]),1):
        sl=slice(a+1,b+1)
        diagnostics[str(phase)]=dict(forward_command_mass_kg=float(DT*forward[sl].sum()),
            excluded_reverse_mass_kg=float(DT*np.maximum(-mdot[sl],0.).sum()),
            below_inversion_floor_forward_mass_kg=float(DT*forward[sl][~supported[sl]].sum()),
            observed_energy_on_supported_inlet_J=float(DT*phi[sl][supported[sl]].sum()))
    return dict(time_s=t,commands=commands),dict(native_clock_s=[10.,20.], native_inlet_enthalpy_floor_kg_s=FLOOR,
        stages=diagnostics, projection_mass_fraction=float(loss/total),fixed_reservoir_pressure_Pa=p0,
        effective_enthalpy_J_kg=[float(h.min()),float(h.max())], represented_inlet_temperature_K=[float(T.min()),float(T.max())],
        inlet_enthalpy_basis='Measured Phi/mdot at supported positive mass flow, inverted at fixture reservoir pressure. '
            'Near-zero-flow enthalpy is interpolated on neighboring supported rows. Command preserves the native '
            'right-endpoint input samples, not the observed native hydraulics or coupled heat-sink response.')


def matched_geometry(report, meta):
    base,wrap=report['Downstream'],report['Wrap']
    if len(wrap)!=2 or wrap[0]!=wrap[1]:
        raise ValueError('Require exact equal halves of the same original pipe and external conduction link')
    exact_half=('length_m','local_loss_length_m','outer_wall_area_m2')
    if any(base[k]!=(2 if k in exact_half else 1)*wrap[0][k] for k in base):
        raise ValueError('The wrapped pipe changed geometry or external passive thermal capacity')
    for k,mask,unit in (('length_m','length','m'),('bore_area_m2','area','m^2')):
        if base[k]!=geometric_value(meta['mask_parameters'][mask],unit):
            raise ValueError('Original pipe geometry does not match the bound native witness')
    positive=set(base)-{'local_loss_length_m'}
    if not all(np.isfinite(base[k]) and base[k]>0 for k in positive) or not 0<=base['local_loss_length_m']<np.inf:
        raise ValueError('Invalid compiled geometry')
    return dict(original=base,wrap_segments=wrap,pipe_liquid_volume_m3=base['length_m']*base['bore_area_m2'],
        total_internal_film_area_m2=4*base['bore_area_m2']*base['length_m']/base['hydraulic_diameter_m'],
        total_external_wall_conduction_W_K=base['outer_wall_area_m2']*base['outer_wall_conductivity_W_mK']/
                                          base['outer_wall_thickness_m'])


def comparison(steps):
    fields=dict(cold_half_cooling_K=lambda c:c['cold_half']['mean_exit_K'],
                tail_cooling_K=lambda c:c['tail']['mean_exit_K'],
                stock_abs_energy_return_improvement_J=lambda c:abs(c['stock_delta_J']),
                stock_abs_mass_return_improvement_kg=lambda c:abs(c['stock_delta_kg']),
                whole_CV_abs_energy_return_improvement_J=lambda c:abs(c['entire_pipe_plus_stock_delta_J']))
    contrasts=[{k:[float(f(b)-f(w)) for b,w in zip(*(a['cycles'][1:] for a in step['arms']),strict=True)]
                for k,f in fields.items()} for step in steps]
    if len(contrasts)!=2 or any(len(v)!=2 for r in contrasts for v in r.values()):
        raise ValueError('Require two refinements and the same two late wall-drive periods')
    margin={k:max(abs(a-b) for a,b in zip(*(r[k] for r in contrasts))) for k in fields}
    checks={k:all(v>margin[k] if k in ('cold_half_cooling_K','stock_abs_energy_return_improvement_J')
                  else v>=-margin[k] for c in contrasts for v in c[k]) for k in fields}
    return dict(positive_favors_wrapped_pipe=True,late_period_effects_by_step=contrasts,resolution_scale=margin,
                comparative_design_checks=checks,preferred_for_next_screen=all(checks.values()))


def bound_sources(a, s):
    old=record(s['V6_readback']); e=record(old['execution']); b=record(s['V6_binding'])
    reg=verified(Path(b['registration']['path']),b['registration']['sha256'])
    if (reg['schema']!=V2 or reg['outlet_valve']!=s['outlet_valve']
            or not old['matched_fixture_physics_pass'] or not same_record(old['registration'],b['registration'])
            or e['binding_sha256']!=s['V6_binding']['sha256'] or not e['collection_complete'] or e['source_OP_loaded_or_saved']
            or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Require the independently passed finite-V6 component template')
    plan=dict(s['phase_dose_plan'],path=str(REPO/s['phase_dose_plan']['path']))
    refs=record(plan)['evidence']; reg, post=(refs[k] for k in ('registration','post_exit'))
    args=SimpleNamespace(registration=REPO/reg['path'],registration_sha256=reg['sha256'],
                         post_exit=Path(post['path']),post_exit_sha256=post['sha256'])
    source,_,keep,d,_,cases=observed_cases(args)
    keep.update({j['path']:j['sha256'] for j in (plan,s['V6_readback'],s['V6_binding'],old['execution'],*s['installed_laws'])})
    case,clock=cases['downstream_C2']
    route,=(r for r in d['routes'] if r['tag']=='hhex_sma')
    source_pipe=b['source_pipe'];pipe=source_pipe['block_path'];stock=route['block_path']
    if route!=b['stock'] or pipe!=route['pipe_temperature_proxy_path']:
        raise ValueError('Native downstream forcing is not the matched C3/V6 hardware')
    hhex_ports(case,stock,pipe,True)
    meta,=(z for z in case['contract']['storage_blocks'] if z['block_path']==pipe)
    if any(meta[k]!=source_pipe[k] for k in ('mask_parameters','model_modes')):
        raise ValueError('Native C2 source pipe has different lengths, capacities or mode')
    domain=case['assignment'][pipe];table=case['tables'][domain]
    get=lambda path,name,unit:native_value(case,path,name,unit)
    raw,scope=program(clock,get(pipe,'mdot_A','kg/s'),get(pipe,'Phi_A','W'),
        get(pipe.rsplit('/',1)[0]+'/HotSinkMass','T','K'),table,route['p0_Pa'],s['max_projection_mass_fraction'])
    return b,e,source,keep,table,d['pressure_design']['original_pressure_box_Pa'],raw,scope


def audit(s,b,binding,e_record,old,table,box,root,keep):
    e=record(e_record);r=Path(e_record['path']).resolve()
    g=e['geometry']
    if (r!=root/'fixture'/'execution.json' or not e['collection_complete'] or e['simulation_calls']!=2
            or e['source_OP_loaded_or_saved'] or e['full_network_simulated'] or e['production_recovery_allowed']
            or e['registration_sha256']!=b['registration']['sha256'] or e['binding_sha256']!=binding['sha256']
            or e['V6_fixed_observed_opening']!=old['V6_fixed_observed_opening']
            or e['V6_source_command_sha256']!=b['source_valve_command_sha256']
            or e['arms']!=ARMS or not same_record(e['forcing'],b['forcing']) or set(g)!=set(x['name'] for x in ARMS)):
        raise ValueError('The completed native fixture does not match both registered arms')
    keep.update({x['path']:x['sha256'] for x in (binding,b['forcing'],e['fixture_model'])})
    verify_protected(keep)
    check_producer(RUNNER+'.m',e['execution_commit'],e['producer_sha256'])
    geometry=matched_geometry(g,b['source_pipe']);nets=topology_checks(e,s)
    raw=loadmat(b['forcing']['path'],simplify_cells=True,variable_names=['time_s','commands'])
    history=[]
    for run,t,trace in actual_rows(e,stop_s=PERIODS*10):
        commands=np.column_stack([np.interp(t,raw['time_s'],q) for q in raw['commands'].T])
        arms=[arm_review(arm,t,trace,b['stock'],b['source_pipe'],table,box,commands,
                         layout=g['Wrap'] if arm['pipe_wrap'] else [g['Downstream']]) for arm in ARMS]
        spans=[abs(arms[1][k]-arms[0][k]) for k in ('cold_mass_kg','cold_expanded_energy_J','cold_active_stock_volume_m3')]
        history.append(dict(step_s=run['step_s'],sim_wall_s=run['sim_wall_s'],arms=arms,
                            initial_span_mass_kg_energy_J_volume_m3=spans,
                            equal_cold_charge_pass=all(v<=limit for v,limit in zip(spans,(1e-10,1e-5,1e-12)))))
    valid=all(w['equal_cold_charge_pass'] and all(all(a['checks'].values()) for a in w['arms']) for w in history)
    contrast=comparison(history)
    candidate=valid and contrast['preferred_for_next_screen']
    result=root/'independent_pipe_wrap_readback.json'
    write(result,dict(schema='ecc_sma_hhex_pipe_wrap_readback_v1',binding=binding,execution=e_record,
        original_template_check=e['V6_source_command_sha256'],actual_geometry=geometry,actual_nets=nets,
        history=history,comparison=contrast,component_physics_pass=valid,component_candidate=candidate,
        status='candidate_for_screen' if candidate else 'rejected_diagnostic',
        explained_scope='One actual downstream SMA C2 forcing reference, repeated on equally charged open circuits, '
            'with no feedback from either fixture to the observed bath or inlet waveform. An inventory return is '
            'the measured signed change over that fixture drive, not steady-periodic coupled operation.',
        all_device_or_periodic_gates_evaluated=False,production_recovery_allowed=False,Table4_eligible=False))
    print('FINAL_JSON='+json.dumps(info(result)|dict(component_physics_pass=valid,component_candidate=candidate)))
    return 0 if valid else 2


def main(a):
    s=verified(a.registration,a.registration_sha256)
    if ((s['schema'],s['period_s'],s['periods'],s['steps_s'],s['arms'],s['max_projection_mass_fraction']) !=
            (WRAP,10,PERIODS,STEPS,ARMS,.001)):
        raise ValueError('Require the preregistered paired pipe comparison')
    b,old,source,keep,table,box,raw,scope=bound_sources(a,s)
    verify_protected(keep)
    root=Path(s['fresh_output_root']).resolve();contract=root/'binding.json'
    registration=info(a.registration,a.registration_sha256)
    if a.audit_only:
        binding=info(contract);value=record(binding)
        if (not same_record(value['registration'],registration) or value['V6_template']!=s['V6_binding']
                or any(value[k]!=b[k] for k in ('stock','source_pipe','reference_model','library','source_valve_command_sha256'))
                or value['source_forcing_predecessor']!=source or value['forcing_scope']!=scope):
            raise ValueError('The original run was not bound to the same physical inputs')
        verify_protected({value['forcing']['path']:value['forcing']['sha256']})
        witness=loadmat(value['forcing']['path'],simplify_cells=True,variable_names=['time_s','commands'])
        if not all(witness[k].dtype==v.dtype and np.array_equal(witness[k].view(np.uint64),v.view(np.uint64))
                   for k,v in raw.items()):
            raise ValueError('The saved forcing is not the same physical program')
        return audit(s,value,binding,info(root/'fixture'/'execution.json',a.audit_only),old,table,box,root,keep)
    root.mkdir()
    forcing=root/'forcing.mat'
    with forcing.open('xb') as stream:
        savemat(stream,raw,do_compression=True)
    b=dict(b,registration=registration,forcing=info(forcing),forcing_scope=scope,
           source_forcing_predecessor=source,V6_template=s['V6_binding'])
    write(contract,b);binding=info(contract)
    args=(REPO,a.registration,a.registration_sha256,binding['path'],binding['sha256'],root/'fixture')
    action=f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log=root/'matlab_stdout.log'
    with log.open('xb') as stream:
        code=subprocess.run([str(a.matlab),'-wait','-batch',action],cwd=root,stdout=stream,stderr=subprocess.STDOUT).returncode
    tail=[json.loads(q.split('=',1)[1]) for q in log.read_text(encoding='utf-8',errors='replace').splitlines()
          if q.startswith('FINAL_JSON=')]
    if code or len(tail)!=1 or not tail[0]['collection_complete']:
        print('FAILED_EXECUTION='+json.dumps(dict(matlab_exit=code,log=info(log),terminal=tail)))
        return 2
    return audit(s,b,binding,dict(path=tail[0]['path'],sha256=tail[0]['sha256']),old,table,box,root,keep)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--audit-only',metavar='EXECUTION_SHA256')
    args=cli.parse_args()
    args.registration=args.registration.resolve()
    if args.matlab:args.matlab=args.matlab.resolve(strict=True)
    raise SystemExit(main(args))
