"""Run causal phase release and matched actual-transport doses on the coupled caloric reference."""
import argparse
import copy
import hashlib
from pathlib import Path
import time
import traceback

import numpy as np

from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from HeatDriveECC_PhaseDoseControl import PhaseRelease, matched_dose_profile
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric
from Reference_HeatDriveECC_CompensatedBS3 import compensated_add
from Review_HeatDriveECC_SECompliantCycle import PISTON, check_producer, scalar
from Run_HeatDriveECC_CaloricSpatialStudy import manufactured_state, require_budgets, rhs_errors
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, sha256, verify_protected


RHS_BUDGET={'rhs_energy_W':1e-8,'rhs_phase_per_s':1e-10,'rhs_mass_kg_s':1e-15}
PHYSICAL_BUDGET={'net_energy_residual_J':1e-8,'SE_mass_residual_kg':1e-15,
                 'mechanical_exchange_residual_J':1e-8}
DT=.001
DOSE_MASS_ATOL=1e-12
ARMS=('native_contact_clocked','native_contact_live','normalized_contact_clocked','normalized_contact_live')
PROFILE_TICKS=1500


def boundary(a):
    reg=info(a.plan,a.plan_sha256);s=record(reg)
    if (s['schema']!='ecc_phase_before_blow_dose_reference_v1' or s['tick_s']!=DT
            or s['minimum_hold_ticks']!=3500 or s['maximum_hold_ticks']!=8000
            or s['confirmation_ticks']!=50 or s['live_max_cycles']!=2
            or s['blow_ticks']!=PROFILE_TICKS or s['mass_cap_kg_s']!=.005
            or s['thermal_subdivisions']!=[1,2] or tuple(s['arms'])!=ARMS
            or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Require the registered two-half-cycle causal dose experiment')
    site=s['evidence']
    a.registration=REPO/site['registration']['path']
    a.registration_sha256=site['registration']['sha256']
    a.post_exit=Path(site['post_exit']['path'])
    a.post_exit_sha256=site['post_exit']['sha256']
    source,_,keep,_,_,cases=observed_cases(a)
    prior=dict(site['thermal_screen'],path=str(REPO/site['thermal_screen']['path']))
    seq=dict(site['stage_sequencing'],path=str(REPO/site['stage_sequencing']['path']))
    screen,timing=record(prior),record(seq)
    if (screen['source']['sha256']!=source['sha256'] or timing['source']['sha256']!=source['sha256']
            or screen['sequencing']['sha256']!=seq['sha256'] or screen['production_recovery_allowed']):
        raise ValueError('Local wall and dose evidence do not derive from the same native trajectory')
    base=record(s['cold_graph'])
    historical=record(s['fixed_C20_execution'])
    if (historical['contract_sha256']!=s['cold_graph']['sha256'] or historical['network_contract']!=base
            or not historical['collection_complete'] or historical['requested_cycles']!=20
            or historical['complete_state_imported'] or base['cold_reservoir_K']!=276.95
            or base['nodes']!=21 or base['advection_order']!=1 or base['stage_durations_s']!=[3.5,1.5,3.5,1.5]):
        raise ValueError('Require the same cold graph and fixed source, not the archived trajectory')
    build=record(s['native_code_build'])
    own_source=REPO/'verification/HeatDriveECC_CaloricKernel.cpp'
    code=info(own_source)
    if (build['schema']!='heatdrive_ecc_caloric_msvc_build_v1' or build['source_sha256']!=code['sha256']
            or build['host_arch']!='x64'):
        raise ValueError('Safe evaluator must match the current compiled physical RHS')
    dll=info(Path(build['dll']),build['dll_sha256'])
    hashes=(reg,prior,seq,source,s['cold_graph'],s['fixed_C20_execution'],s['native_code_build'],dll,code)
    keep.update({r['path']:r['sha256'] for r in hashes})
    verify_protected(keep)

    d,t=cases['downstream_C2']
    clock=t[[3500,5000,8500,10000]]
    if list(clock)!=[13.5,15.,18.5,20.]:
        raise ValueError('Unexpected source full-blow boundaries')
    old=timing['cases']['downstream_C2']['SE_blow_phase_timing']
    residue=old['4']['phase_residual_screen_limit']
    if residue!=old['2']['phase_residual_screen_limit'] or residue!=1.-d['options']['validation']['min_se_phase_swing']:
        raise ValueError('Do not redefine the earlier phase residual comparison')
    rho=base['fluid_caloric_contracts']['SE']['fixed_density_kg_m3']
    profiles={}
    for stage,start,stop,side in ((2,3500,5000,'A'),(4,8500,10000,'B')):
        span=slice(start+1,stop+1)
        q=-scalar(d,PISTON,'mdot_'+side,'kg/s')[span]
        p=scalar(d,PISTON,'face_rho_'+side,'kg/m^3')[span]
        prior_case=old[str(stage)]
        dose=prior_case['registered_face_dose_m3']
        if prior_case['existing_full_blow_ceiling_kg_s']!=s['mass_cap_kg_s'] or q.max()>s['mass_cap_kg_s']:
            raise ValueError('Do not change the original capacity')
        q,m=matched_dose_profile(q,p,rho,dose,DT,s['mass_cap_kg_s'])
        if abs(m['source_signed_volume_m3']-prior_case['measured_full_face_dose_m3'])>1e-12:
            raise ValueError('Profile does not match the earlier native useful-face witness')
        profiles[stage]=(q,dict(m,observed_source_span_s=t[[start,stop]].tolist(),observed_piston_face=side,
            supplied_profile_sha256=hashlib.sha256(q.astype('<f8').tobytes()).hexdigest().upper()))
    native_contact=screen['readback_scope']['native_contact_G_W_per_K'][1]
    recorded_command=screen['readback_scope']['saved_gate_command_conductivity_W_per_mK'][1]
    if (not 0<native_contact<recorded_command or
            recorded_command!=base['active_thermal_gate_G_W_K']['SMA'] or
            screen['readback_scope']['directional_wall_rel_L2_error']>1e-3):
        raise ValueError('Require the observed finite contact and identical unnormalized reference')
    return (s,reg,dll,keep,base,profiles,residue,dict(native_contact=native_contact,normalized_contact=recorded_command))


def qualify(model,kernel,profiles):
    peak=dict.fromkeys(RHS_BUDGET,0.)
    old=model.c['mass_flow_kg_s']['SE']
    try:
        for y in (model.initial_state(),manufactured_state(model)):
            for stage in (1,2,3,4):
                high=float(profiles[stage][0].max()) if stage in profiles else None
                for flow in (0.,high/2.,high) if high is not None else (0.,):
                    if flow==0. and high is not None:
                        # At a fixed state the upwind enthalpy transport is affine in mass flow.
                        # This evaluates its zero limit without dividing a zero port power by zero flow.
                        model.c['mass_flow_kg_s']['SE']=high/2.
                        half=model.evaluate(y,stage)[0]
                        model.c['mass_flow_kg_s']['SE']=high
                        ref=2.*half-model.evaluate(y,stage)[0]
                    else:
                        model.c['mass_flow_kg_s']['SE']=flow
                        ref=model.evaluate(y,stage)[0]
                    kernel.params.flow[1]=flow
                    errors=rhs_errors(model,ref,kernel.evaluate(y,stage,0.))
                    require_budgets(errors,RHS_BUDGET)
                    peak={k:max(peak[k],errors[k]) for k in peak}
    finally:
        model.c['mass_flow_kg_s']['SE']=old
        kernel.params.flow[1]=old
    require_budgets(peak,RHS_BUDGET)
    return peak


class Evolution:
    def __init__(self,model,kernel,subdivisions,threshold,registration):
        self.model,self.kernel=model,kernel
        self.initial=model.initial_state()
        self.y=self.initial.copy()
        self.remainder=np.zeros_like(self.y)
        self.s=model.slices
        self.mass=self.s['buffer_mass_change']
        self.threshold=threshold
        self.registration=registration
        self.tick=0
        self.cycle=1
        self.subdivisions=subdivisions
        self.maxima=dict.fromkeys(PHYSICAL_BUDGET,0.)
        self.observations=[]

    def observe(self,stage,rate,dose,edge=False):
        if self.tick%50 and not edge:
            return
        xs=self.y[self.s['phase_r']]
        self.observations.append([self.tick*DT,self.cycle,stage,float(xs.mean()),float(xs.min()),float(xs.max()),
            float(self.y[self.mass.start]),float(self.y[self.mass.stop-1]),rate,dose])

    def advance(self,stage,flow):
        self.kernel.params.flow[1]=flow
        dh=DT/self.subdivisions
        for _ in range(self.subdivisions):
            y=self.y
            f=lambda z:self.kernel.evaluate(z,stage,0.)
            a=f(y);b=f(y+.5*dh*a);c=f(y+.75*dh*b)
            self.y,self.remainder=compensated_add(y,dh*((2./9.)*a+b/3.+(4./9.)*c),self.remainder)
            for k,v in self.model.balance(self.y,self.initial).items():
                self.maxima[k]=max(self.maxima[k],abs(float(v)))
            p=self.y[self.s['phase_a'].start:self.s['phase_r'].stop]
            if p.min()<-1e-10 or p.max()>1.+1e-10 or not np.isfinite(self.y).all():
                raise ValueError('Cannot continue an out-of-bounds event state')
            require_budgets(self.maxima,PHYSICAL_BUDGET)
        self.tick+=1

    def stage_run(self,stage,profile,live):
        begin=self.tick
        mass0=self.y[self.mass].copy()
        self.observe(stage,0.,0.,True)
        if stage in (1,3):
            a=self.registration
            limit=a['maximum_hold_ticks'] if live else a['minimum_hold_ticks']
            controller=PhaseRelease(stage+1,self.threshold,a['minimum_hold_ticks'],a['confirmation_ticks'],limit)
            for i in range(limit+1):
                decision=controller.sample(i,self.y[self.s['phase_r']])
                if decision!='wait':
                    break
                self.advance(stage,0.)
                self.observe(stage,0.,0.)
            q=controller.residual(self.y[self.s['phase_r']])
            silent=np.array_equal(mass0,self.y[self.mass])
            if not silent:
                raise ValueError('SE delivery occurred before phase release')
            self.observe(stage,0.,0.,True)
            point=self.model.unpack(self.y)
            mechanical=self.model.evaluate(self.y,stage)[2]
            final=dict(SMA_node_temperature_K=point['Ta'].tolist(),SE_node_temperature_K=point['Tr'].tolist(),
                SMA_node_phase=point['xa'].tolist(),SE_node_phase=point['xr'].tolist(),
                common_SE_stress_Pa=float(mechanical['sigma_r_Pa']))
            reason=decision if live else ('clock_release_also_phase_ready' if decision=='release' else 'clock_release_before_phase_ready')
            return dict(stage=stage,start_s=begin*DT,stop_s=self.tick*DT,disposition=reason,
                mean_phase_residual_at_end=float(q.mean()),worst_node_phase_residual_at_end=float(q.max()),
                no_SE_throughflow_during_hold=bool(silent),endpoint_phase_state=final,
                allows_blow=not live or decision=='release',phase_ready=decision=='release',
                first_qualifying_sample_s=None if controller.good_since_tick is None else (begin+controller.good_since_tick)*DT)

        flow,witness=profile
        direction=1. if stage==2 else -1.
        maximum_residue=0.
        actual=0.
        cap=self.registration['mass_cap_kg_s']
        for f in flow:
            if not 0.<=f<=cap:
                raise ValueError('Actual prescribed profile left the fixed cap')
            phase=self.y[self.s['phase_r']]
            residue=(1.-phase).max() if stage==2 else phase.max()
            maximum_residue=max(maximum_residue,float(residue))
            if live and residue>self.threshold:
                self.observe(stage,0.,actual,True)
                return dict(stage=stage,start_s=begin*DT,stop_s=self.tick*DT,
                    disposition='live_phase_reversal_during_blow',dose_complete=False,
                    delivered_volume_m3=actual,prescribed_peak_flow_kg_s=witness['applied_peak_mass_flow_kg_s'])
            self.advance(stage,float(f))
            x=self.y[self.mass]-mass0
            if abs(x.sum())>PHYSICAL_BUDGET['SE_mass_residual_kg']:
                raise ValueError('The receiving and donating stocks do not share the transport face')
            actual=float(direction*x[0]/witness['reference_density_kg_m3'])
            self.observe(stage,float(f),actual)
        phase=self.y[self.s['phase_r']]
        maximum_residue=max(maximum_residue,float((1.-phase).max() if stage==2 else phase.max()))
        if live and maximum_residue>self.threshold:
            self.observe(stage,0.,actual,True)
            return dict(stage=stage,start_s=begin*DT,stop_s=self.tick*DT,
                disposition='live_phase_reversal_at_dose_endpoint',dose_complete=False,delivered_volume_m3=actual)
        if abs(actual-witness['target_volume_m3'])*witness['reference_density_kg_m3']>DOSE_MASS_ATOL:
            raise ValueError('Measured reduced stock transfer did not deliver the registered volume')
        self.observe(stage,0.,actual,True)
        return dict(stage=stage,start_s=begin*DT,stop_s=self.tick*DT,disposition='observed_dose_delivered',
            dose_complete=True,delivered_volume_m3=actual,maximum_phase_residual_during_blow=maximum_residue,
            prescribed_peak_flow_kg_s=witness['applied_peak_mass_flow_kg_s'])


def run_arm(model,kernel,subdivisions,threshold,registration,profiles,live):
    evo=Evolution(model,kernel,subdivisions,threshold,registration)
    cycles=[]
    for n in range(1,(registration['live_max_cycles'] if live else 1)+1):
        evo.cycle=n
        row=dict(cycle=n,start_s=evo.tick*DT,stages=[],two_blows_delivered=False,phase_before_both_blows=False)
        for stage in (1,2,3,4):
            r=evo.stage_run(stage,profiles.get(stage),live)
            row['stages'].append(r)
            if r.get('allows_blow') is False or r.get('dose_complete') is False:
                break
        row['two_blows_delivered']=len(row['stages'])==4 and all(r.get('dose_complete') for r in row['stages'][1::2])
        row['phase_before_both_blows']=row['two_blows_delivered'] and all(r.get('phase_ready') for r in row['stages'][::2])
        row['stop_s']=evo.tick*DT
        cycles.append(row)
        if not row['two_blows_delivered']:
            break
    return dict(thermal_subdivisions=subdivisions,cycle_evidence=cycles,completed_dose_cycles=sum(
        r['two_blows_delivered'] for r in cycles),completed_phase_and_dose_cycles=sum(
        r['phase_before_both_blows'] for r in cycles),stop_s=evo.tick*DT,
        numerical=evo.maxima,actual_hydraulic_gates_pass=False,
        reference_only_prescribed_flow=True),np.asarray(evo.observations)


def comparable(a,b):
    if len(a['cycle_evidence'])!=len(b['cycle_evidence']):
        return dict(same_dispositions=False,maximum_phase_event_clock_difference_s=None,passes=False)
    pair=[]
    for x,y in zip(a['cycle_evidence'],b['cycle_evidence']):
        if [(r['stage'],r['disposition']) for r in x['stages']]!=[(r['stage'],r['disposition']) for r in y['stages']]:
            return dict(same_dispositions=False,maximum_phase_event_clock_difference_s=None,passes=False)
        pair.extend(abs(r['stop_s']-s['stop_s']) for r,s in zip(x['stages'],y['stages']))
    error=max(pair)
    return dict(same_dispositions=True,maximum_phase_event_clock_difference_s=error,passes=bool(error<=DT+1e-12))


def main(a):
    s,reg,dll,keep,base,profiles,threshold,contacts=boundary(a)
    a.output.mkdir()
    started=time.perf_counter()
    head=commit()
    src=Path(__file__).parent
    files=(Path(__file__),src/'HeatDriveECC_PhaseDoseControl.py',src/'Reference_HeatDriveECC_CompensatedBS3.py',
           src/'HeatDriveECC_ProgrammedReservoir.py',src/'Reference_HeatDriveECC_CurrentCaloric.py',
           src/'Reference_HeatDriveECC_CaloricCoupling.py',src/'Reference_HeatDriveECC_FixedColdCaloric.py')
    provenance=[info(x) for x in files]
    for r in provenance:
        check_producer(Path(r['path']).name,head,r['sha256'])
    record_out=dict(schema='ecc_phase_dose_reference_execution_v1',plan=reg,execution_commit=head,
        producer_sources=provenance,dll=dll,fixed_cold_reservoir_K=base['cold_reservoir_K'],
        held_phase_threshold=threshold,contact_diagnostics_W_per_node_K=contacts,
        matched_profiles={str(k):r[1] for k,r in profiles.items()},results={},collection_complete=False,
        archived_states_imported=False,operating_point_saved=False,model_reconfigured=False,
        mainline_acceptance=False,pressure_or_real_valves_solved=False,production_recovery_allowed=False,
        Table4_eligible=False)
    bounded={f'prescribed_mass_flow_stage_{stage}':v[0] for stage,v in profiles.items()}
    try:
        for name in ARMS:
            which='native_contact' if name.startswith('native_contact') else 'normalized_contact'
            contract=copy.deepcopy(base)
            contract['active_thermal_gate_G_W_K']['SMA']=contacts[which]
            m=reconstruct(contract);k=CompiledCaloric(m,dll['path'])
            check=qualify(m,k,profiles)
            rows=[]
            for resolution in s['thermal_subdivisions']:
                result,data=run_arm(m,k,resolution,threshold,s,profiles,name.endswith('_live'))
                rows.append(result)
                bounded[f'{name}_{resolution}']=data
            record_out['results'][name]=dict(compiled_RHS_identity=check,measurements=rows,resolution=comparable(*rows))
            write(a.output/(name+'_decision.json'),record_out['results'][name])
        with (a.output/'bounded_observations.npz').open('xb') as stream:
            np.savez_compressed(stream,**bounded)
        record_out.update(collection_complete=True,wall_time_s=time.perf_counter()-started,
            observation_file=info(a.output/'bounded_observations.npz'),
            observation_columns=['time_s','cycle','stage','SE_phase_mean','SE_phase_min','SE_phase_max',
                                 'SE_massA_change_kg','SE_massB_change_kg','prescribed_mass_flow_kg_s','observed_dose_m3'],
            all_dispositions_and_release_clocks_resolved=all(x['resolution']['passes'] for x in record_out['results'].values()))
        verify_protected(keep)
        out=a.output/'phase_dose_reference_execution.json'
        write(out,record_out)
        print('PHASE_DOSE_REFERENCE_SHA256='+sha256(out))
        return int(not record_out['all_dispositions_and_release_clocks_resolved'])
    except Exception:
        record_out['failure']=traceback.format_exc()
        write(a.output/'REJECTED_DO_NOT_RESUME.json',record_out)
        raise


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan',type=Path,required=True)
    cli.add_argument('--plan-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    raise SystemExit(main(cli.parse_args()))
