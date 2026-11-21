"""Quantify the load, storage and SMA phase contributions in the rejected warm C3."""
import argparse
from pathlib import Path

from Analyze_HeatDriveECC_SMARoutedC3PhaseMargin import phase_margin
from Run_HeatDriveECC_HHEXDownstreamC3 import (
    ARM, NATIVE, WINDOW, checked_run, full_gate, reference_entry, registered_inputs,
)
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows, cycle_view
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import arm_packets, info, record, same_record, sha256, verify_protected


def budget(stage):
    ports=stage['external_liquid_boundaries'];pipe=stage['pipe'];stock=stage['stock']
    inlet=ports['V2']['signed_flow_energy_J'];outlet=-ports['V6']['signed_flow_energy_J']
    rejection=-(pipe['wall_heat_into_fluid_J']+stock['wall_heat_into_fluid_J'])
    m_in=ports['V2']['signed_mass_kg'];m_out=-ports['V6']['signed_mass_kg']
    d_u=stage['combined_stock_and_pipe']['delta_stored_energy_J']
    r=inlet-outlet-rejection-d_u
    bal=stage['combined_stock_and_pipe']['balance']
    if not (min(m_in,m_out)>0 and bal['energy_closure_pass'] and bal['mass_closure_pass']
            and abs(r)<=bal['energy_limit_J']):
        raise ValueError('Require the supported direction and the original combined ledger')
    return dict(signed_inlet_energy_J=inlet,signed_return_energy_J=outlet,signed_inlet_mass_kg=m_in,
                signed_return_mass_kg=m_out,rejection_J=rejection,inventory_energy_change_J=d_u,
                inventory_mass_change_kg=stage['combined_stock_and_pipe']['delta_mass_kg'],
                stock_energy_change_J=stock['delta_stored_energy_J'],pipe_energy_change_J=pipe['delta_stored_energy_J'],
                inlet_specific_signed_energy_J_kg=inlet/m_in,return_specific_signed_energy_J_kg=outlet/m_out,
                energy_residual_J=r)


def contrast(previous,current):
    delta={key:current[key]-previous[key] for key in current}
    in_j=delta['signed_inlet_energy_J'];reject=-delta['rejection_J'];stock=-delta['inventory_energy_change_J']
    observed=delta['signed_return_energy_J']
    return dict(C3_minus_C2=delta,return_change_explained_J=dict(inlet=in_j,wall=reject,storage=stock),
                additive_reconstruction_residual_J=observed-in_j-reject-stock)


def zero_stock_budget(previous,current):
    target=previous['return_specific_signed_energy_J_kg']*current['signed_return_mass_kg']
    need=current['signed_inlet_energy_J']-target
    return dict(required_rejection_with_zero_cold_half_net_energy_storage_J=need,
                additional_rejection_or_inlet_reduction_relative_to_actual_C3_J=need-current['rejection_J'],
                observed_C3_inlet_energy_fixed_J=current['signed_inlet_energy_J'],
                target_return_specific_signed_energy_J_kg=previous['return_specific_signed_energy_J_kg'],
                retains_recorded_C3_net_mass_changes=True,not_a_periodicity_or_heat_exchanger_prediction=True)


def analyze(a):
    c,x,c1,old,source=registered_inputs(a)
    r=info(a.result,a.result_sha256);run=record(r);parent=Path(c['fresh_output_root']).resolve()
    p=record(run['cycle_readback']);q=record(run['terminal_decision']);diag=record(run['cycle_diagnostics'])
    ex=run['cycle_matlab']['execution'];folder=Path(ex['path']).parent
    if (Path(r['path']).resolve()!=parent/'warm_C3_result.json' or folder.resolve()!=parent/ARM
            or not same_record(run['registration'],info(a.registration,a.registration_sha256))
            or not run['entry_pass'] or run['C3_scope_pass'] or run['candidate_written'] or run['production_recovery_allowed']
            or run['Table4_eligible'] or run['entry_matlab']['process_exit']!=0 or run['cycle_matlab']['process_exit']!=1
            or not p['full_cycle_mechanism_evaluated'] or p['C3_failed_cycle_checks']!=['phase_swing_targets']
            or not full_gate(p['exact_warm_prefix'],p['exact_C2_terminal_entry'],True,True)
            or not same_record(p['source'],ex) or not same_record(diag['readback'],run['cycle_readback'])
            or q['written'] or q['scope_pass'] or q['readback_exit']!=2 or q['restart_eligible']
            or q['readback_sha256']!=run['cycle_readback']['sha256'] or q['execution_sha256']!=ex['sha256']
            or list(folder.glob('QUARANTINE_*.mat'))):
        raise ValueError('Require the completed downstream C3 rejected only by the original phase-swing check')
    e=checked_run(a,c,c1,source,ex,ARM,WINDOW)
    reference_entry(a,c,x,c1,source,e['entry_readback'])
    _,base,*_=mechanism_context(old,x)
    e2=source['e'];t2,_,_,template,d2=cycle_view(x,c1,base,e2,Path(source['execution']['path']))
    t3,full,_=arm_packets(e,folder,*WINDOW,groups=NATIVE)
    d3=local_cycle(x,common_rows(x,full),WINDOW[0],WINDOW[0],template)
    phase={k:phase_margin(d,t) for k,d,t in (('C2',d2,t2),('C3',d3,t3))}
    g=record(p['cycle_review']);mechanism=g['cycle_review'];hardware=mechanism['matched_precharge_and_phase_program']
    if phase['C3']['observed_SMA_mean_full_window_swing']!=mechanism['phase']['mean_bed_swings'][0]:
        raise ValueError('The phase margin is not based on the observed gate trajectory')
    scopes={k:{tag:budget(rec['HHEX_transport']['stages'][tag]) for tag in ('3','4','3_and_4')}
            for k,rec in diag['cycles'].items()}
    effects={tag:contrast(scopes['C2'][tag],scopes['C3'][tag]) for tag in scopes['C2']}
    keep=(r,ex,run['cycle_readback'],run['terminal_decision'],run['cycle_diagnostics'],p['cycle_review'],*e['packets'].values())
    verify_protected(x['protected']|{j['path']:j['sha256'] for j in keep})
    output=folder/'C3_phase_and_HHEX_load_readback.json'
    write(output,dict(schema='ecc_sma_hhex_downstream_C3_cause_readback_v1',immutable_result=r,source_C3=ex,
        frozen_C2=source['execution'],original_review=run['cycle_readback'],analyzer=info(Path(__file__)),
        phase_analyzer=info(Path(phase_margin.__code__.co_filename)),phase=phase,HHEX_for_each_cycle=scopes,
        HHEX_C3_minus_C2=effects,same_C2_return_cold_half_no_storage_credit=zero_stock_budget(
            scopes['C2']['3_and_4'],scopes['C3']['3_and_4']),
        actual_hardware_conditions={k:hardware[k] for k in ('actual_motion_inside_physical_stroke',
            'in_pressure_design_corridor','both_dose_goals_met','diagnostic_5_g_s_full_blow_ceiling_met')},
        no_new_gate=True,new_simulations=0,checkpoints_written=0,production_recovery_allowed=False,Table4_eligible=False))
    print('C3_CAUSE_SHA256='+sha256(output))
    return 0


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--result',type=Path,required=True)
    cli.add_argument('--result-sha256',required=True)
    a=cli.parse_args();a.registration=a.registration.resolve(strict=True)
    raise SystemExit(analyze(a))
