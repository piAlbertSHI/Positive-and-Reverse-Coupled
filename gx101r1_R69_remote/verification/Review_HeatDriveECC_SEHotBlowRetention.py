"""Recut the hot-blow retention traces and distinguish shifted deficits from true duty."""
import argparse
from pathlib import Path

import numpy as np

from Review_HeatDriveECC_SEColdHoldBridge import stages_from_samples
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SEHotBlowRetention import ARMS, COLUMNS, NODES, SUBSTEPS, compare, solid_floor
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, verify_protected


def recut(raw, cycle, profiles):
    if raw.ndim!=2 or raw.shape[1]!=len(COLUMNS) or not np.isfinite(raw).all():
        raise ValueError('Expected the bounded two-boundary observations')
    view = dict(cycle=cycle['cycle'], stages=[], both_doses_delivered=True)
    check_columns = np.asarray(NODES)
    for stage in cycle['stages']:
        hot = stage['hot_boundary']
        changed = hot['avoided_wall_heat_at_the_changed_state_J']
        wall, old = (np.asarray(hot[k]) for k in ('actual_SE_hot_blow_wall_out_J','same_state_unmodified_wall_out_J'))
        if (len(wall)!=21 or len(old)!=21 or np.any(old-wall < -1e-9)
                or abs((old-wall).sum()-changed)>1e-8 or np.any(np.delete(old-wall,check_columns)>1e-9)
                or stage['stage']!=2 and abs(changed)>1e-9):
            raise ValueError('Retention leaked out of the admitted axial region or hot blow')
        ledger = dict(stage['cold_boundary'], bridge_absolute_transfer_J=changed)
        view['stages'].append(dict(stage,cold_boundary_ledger=ledger))
        field = raw[(raw[:,1]==cycle['cycle'])&(raw[:,2]==stage['stage'])]
        if len(field)<2 or abs(field[-1,16]-field[0,16]-hot['HHEX_SE_wall_rejection_J'])>1e-10:
            raise ValueError('HHEX wall energy has the wrong stage coverage')
        if abs(hot['HHEX_SE_advective_rejection_J']-hot['HHEX_SE_wall_rejection_J']
               -hot['HHEX_SE_fluid_inventory_delta_J'])>1e-8:
            raise ValueError('HHEX wall vs advective transfer does not close')
    stages_from_samples(raw[:,:15],view,profiles)


def locate(c, material, solid_mass, screen, baseline, cold_mass, cp):
    h1, s2, h3 = (c['stages'][0]['endpoint_phase_state'],c['stages'][1],c['stages'][2]['endpoint_phase_state'])
    h2 = s2['next_hold_thermal_reserve']
    p1,p2,p3 = (np.asarray(v) for v in (h1['SE_node_phase'],h2['after_hot_blow_SE_phase'],h3['SE_node_phase']))
    t1,t2,t3 = (np.asarray(v) for v in (
        h1['SE_node_temperature_K'],h2['after_hot_blow_solid_temperature_K'],h3['SE_node_temperature_K']))
    cp_solid = material['cp_J_per_kgK']
    C = solid_mass*cp_solid/len(p2)
    L = C*material['Delta_h_J_per_kg']/cp_solid
    pre = C*(t1-solid_floor(p1,material,screen))
    post = C*(t2-solid_floor(p2,material,screen))
    if not np.allclose(post,h2['sensible_reserve_minus_reverse_requirement_J'],atol=1e-10,rtol=0.):
        raise ValueError('The independent retained sensible and latent stocks disagree')
    nonlatent = C*(t3-t2)-L*(p3-p2)
    node = int(p3.argmax())
    q = c['cold_boundary']
    delta = {k:q[k]-baseline[k] for k in ('external_reservoir_heat_into_machine_J',
        'cold_blow_advective_enthalpy_gain_J','cold_glycol_inventory_delta_J',
        'cold_load_sensor_into_cold_bus_J','ambient_leak_into_cold_bus_J')}
    residual = (delta['external_reservoir_heat_into_machine_J']-delta['cold_blow_advective_enthalpy_gain_J']
        -delta['cold_glycol_inventory_delta_J']+delta['cold_load_sensor_into_cold_bus_J']
        +delta['ambient_leak_into_cold_bus_J'])
    if abs(residual)>1e-8:
        raise ValueError('The same-window CHEX loss cannot be decomposed from actual budgets')
    return dict(cycle=c['cycle'], worst_node_at_end_of_cold_hold_zero_based=node,
        hot_blow_entry_insufficient_nodes=np.flatnonzero(pre < -1e-8).tolist(),
        hot_blow_exit_insufficient_nodes=np.flatnonzero(post < -1e-8).tolist(),
        worst_node_was_inside_stage2_retention_zone=node in NODES,
        its_hot_blow_entry_reserve_J=float(pre[node]), its_hot_blow_exit_reserve_J=float(post[node]),
        its_stage2_wall_out_J=s2['hot_boundary']['actual_SE_hot_blow_wall_out_J'][node],
        its_net_stage3_nonlatent_energy_J=float(nonlatent[node]),
        stage3_nonlatent_includes_wall_axial_and_mechanical_work=True,
        stage3_end_worst_phase=float(p3[node]), duty_difference=delta,
        equivalent_cold_advective_gain_lost_J_kg=-delta['cold_blow_advective_enthalpy_gain_J']/cold_mass,
        equivalent_advective_gain_lost_K_at_nominal_cp=-delta['cold_blow_advective_enthalpy_gain_J']/(cold_mass*cp),
        HHEX_stage2_wall_rejection_J=s2['hot_boundary']['HHEX_SE_wall_rejection_J'])


def main(a):
    source=info(a.execution,a.execution_sha256)
    e=record(source)
    if (e['schema']!='ecc_SE_hot_blow_retention_execution_v1' or not e['complete']
            or e['production_recovery_allowed'] or e['true_pressure_pump_or_valves_solved']
            or e['observation_columns']!=list(COLUMNS) or e['new_checkpoints']):
        raise ValueError('Expected only the bounded hot-blow trial, not a native acceptance')
    check_producer(Path(e['source']['path']).name,e['producer'],e['source']['sha256'])
    plan=record(e['plan'])
    refs=plan['references']
    b=record(refs['baseline_four'])
    p=refs['phase_dose_plan']
    material=record(record(dict(p,path=str(REPO/p['path'])))['cold_graph'])['materials']['SE']
    original=b['results']['reference']
    if compare(e['arms'],original)!=e['matched']:
        raise ValueError('Actual two-resolution comparison is not the matched untreated case')
    if e['candidate_for_full_thermal_comparison_only'] or 'HHEX_reference_new_required_measurement_only' in e:
        raise ValueError('This rejection readback only applies to nonqualifying short trials')
    cold_mass=e['source_profiles']['4']['target_volume_m3']*e['source_profiles']['4']['reference_density_kg_m3']
    raw=e['bounded_observations']
    if Path(raw['path']).resolve()!=a.execution.resolve().with_name('bounded_observations.npz'):
        raise ValueError('Require unique same-folder raw observations')
    verify_protected({raw['path']:raw['sha256']})
    result={}
    count=0
    with np.load(raw['path'],allow_pickle=False) as f:
        if set(f.files)!={f'{arm}_{sub}' for arm in ARMS for sub in SUBSTEPS}:
            raise ValueError('Missing actual paired short trials or unintended baseline run')
        for name, arms in e['arms'].items():
            result[name]=[]
            for run, ref in zip(arms,original,strict=True):
                sub=run['thermal_subdivisions']
                for c, old in zip(run['cycles'],ref['cycle_evidence'],strict=True):
                    recut(f[f'{name}_{sub}'],c,e['source_profiles'])
                    r=locate(c,material,e['SE_solid_mass_kg'],e['phase_screen_limit'],
                             old['cold_boundary_ledger'],cold_mass,e['Eq10_cp_J_kgK'])
                    r['thermal_subdivisions']=sub
                    result[name].append(r)
                    count+=1
    write(a.output,dict(schema='ecc_SE_hot_blow_retention_readback_v1', source=source, unique_bounded_raw=raw,
        n_verified_cycle_windows=count, facts=result, no_baseline_rerun=True,
        HHEX_counterfactual_rejection_reference_missing=True,
        disposition='Neither the finite nor the optimistic local stage-2 insulation maintained measured-prescribed '
                    'cold duty or obtained the joint phase screen. Do not expand the fixed region or promote to a native run.',
        next_question='Compute the simultaneous force, thermal hold and cold-fluid enthalpy window instead of '
                      'changing wall area or attenuation one stage at a time.',
        no_new_physical_integrations=True, restore_or_Table4_allowed=False))
    print('SE_HOT_BLOW_RETENTION_READBACK_SHA256='+info(a.output)['sha256'])


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--execution',type=Path,required=True)
    cli.add_argument('--execution-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    main(cli.parse_args())
