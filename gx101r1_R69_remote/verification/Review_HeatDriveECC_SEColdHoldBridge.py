"""Audit actual sample boundaries, signed CHEX terms and heat-routing direction."""
import argparse
from pathlib import Path

import numpy as np

from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_PhaseDoseReference import comparable
from Run_HeatDriveECC_SEColdHoldBridge import RESOLUTIONS, TRACE_COLUMNS
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, verify_protected


def stages_from_samples(raw, cycle, profiles):
    if (raw.ndim != 2 or raw.shape[1] != len(TRACE_COLUMNS) or not np.isfinite(raw).all()
            or (np.diff(raw[:, 0]) < 0.).any()):
        raise ValueError('Inconsistent compact trace layout')
    number = cycle['cycle']
    rows = [raw[(raw[:, 1] == number) & (raw[:, 2] == k)] for k in range(1, 5)]
    if len(cycle['stages']) != 4 or not cycle['both_doses_delivered'] or any(len(x) < 2 for x in rows):
        raise ValueError('The archived witness does not contain two complete blows')
    for stage, trace in zip(cycle['stages'], rows, strict=True):
        k = stage['stage']
        start, end = trace[0], trace[-1]
        ledger = stage['cold_boundary_ledger']
        if (start[0] != stage['start_s'] or end[0] != stage['stop_s']
                or not np.allclose(end[12:15]-start[12:15], [
                    ledger['external_reservoir_heat_into_machine_J'], ledger['cold_glycol_inventory_delta_J'],
                    ledger['bridge_absolute_transfer_J']], rtol=0., atol=1e-10)):
            raise ValueError('Observed stage endpoints do not match the thermal inventory ledger')
        if k in (1, 3):
            if (not np.array_equal(trace[:, 6:8], np.broadcast_to(start[6:8], trace[:, 6:8].shape))
                    or np.any(trace[:, 8:10]) or not stage['no_SE_throughflow_during_hold']):
                raise ValueError('SE holds must not supply a pre-dose')
            field = np.asarray(stage['endpoint_phase_state']['SE_node_phase'])
            expect = [field.mean(), field.min(), field.max()]
            if not np.array_equal(end[3:6], expect):
                raise ValueError('Sampled phase endpoints disagree with the 21-node evidence')
        else:
            p = profiles[str(k)]
            mass, rho = end[6:8]-start[6:8], p['reference_density_kg_m3']
            want = p['target_volume_m3']
            dose = mass[0]/rho*(1. if k == 2 else -1.)
            if (abs(mass.sum()) > 1e-15 or abs(dose-want) > 1e-15
                    or abs(end[9]-want) > 1e-15 or not stage['dose_complete']):
                raise ValueError('Chamber transfer does not close on the two registered useful doses')
    return rows


def phase_heat_directions(first, cold, contract, limit):
    """Solid-only conditional sensible/latent terms, not a heat-exchanger sizing or trajectory."""
    a, b = (x['endpoint_phase_state'] for x in (first, cold))
    se = contract['materials']['SE']
    m = contract['solid_mass_kg']['SE']/contract['nodes']
    sx, tx = (np.asarray(a[k]) for k in ('SE_node_phase', 'SE_node_temperature_K'))
    want = np.maximum(sx, 1.-limit)
    sr = compatibility(np.asarray(a['SMA_node_phase']), want, contract['geometry'], contract['materials'])['sigma_r_Pa']
    hot_surface = se['T_As_K']+(se['T_Ms_K']-se['T_As_K'])*want
    hot_upper = hot_surface+sr/se['C_M_Pa_per_K']
    c, tc = (np.asarray(b[k]) for k in ('SE_node_phase', 'SE_node_temperature_K'))
    worst = int(c.argmax())
    cold_target = se['T_As_K']+(se['T_Ms_K']-se['T_As_K'])*limit
    return dict(worst_cold_SE_node_zero_based=worst, its_temperature_K=float(tc[worst]),
        cold_1percent_stress_ceiling_at_observed_temperature_Pa=float(se['C_A_Pa_per_K']*(tc[worst]-cold_target)),
        cold_zero_stress_screen_temperature_K=cold_target,
        hot_sensible_rejection_at_frozen_SMA_and_target_phase_J=float(
            m*se['cp_J_per_kgK']*np.maximum(tx[sx < want]-hot_upper[sx < want], 0.).sum()),
        hot_extra_forward_latent_J=float(m*se['Delta_h_J_per_kg']*(want-sx).sum()),
        cold_sensible_input_at_zero_stress_J=float(m*se['cp_J_per_kgK']*np.maximum(cold_target-tc[c > limit], 0.).sum()),
        cold_extra_reverse_latent_J=float(m*se['Delta_h_J_per_kg']*np.maximum(c-limit, 0.).sum()),
        scope='Independent solid terms at the observed snapshots and conditional crossing fields; '
              'exclude fluid heat, work, finite-time and switch dynamics. Do not use their sum as exchanger sizing.')


def main(a):
    source = info(a.execution, a.execution_sha256)
    e = record(source)
    if (e['schema'] != 'ecc_SE_cold_hold_bridge_execution_v1' or not e['collection_complete']
            or e['restored_state'] or e['operating_point_saved'] or not e['no_native_pressure_or_pump_solved']
            or e['mainline_recovery_allowed'] or e['Table4_eligible']):
        raise ValueError('Unexpected source or scope')
    for s in e['sources']:
        check_producer(Path(s['path']).name, e['execution_commit'], s['sha256'])
    plan = record(e['plan'])
    pilot = record(plan['pilot_execution'])
    previous = record(pilot['plan'])
    contract = record(previous['cold_graph'])
    threshold = pilot['held_phase_threshold']
    raw = e['bounded_raw']
    if Path(raw['path']).resolve() != a.execution.resolve().with_name('bounded_observations.npz'):
        raise ValueError('Unexpected bounded raw path')
    verify_protected({raw['path']: raw['sha256']})
    summaries = {}
    with np.load(raw['path'], allow_pickle=False) as f:
        if set(f.files) != {f'{arm}_{s}' for arm, steps in RESOLUTIONS.items() for s in steps}:
            raise ValueError('Unexpected bounded observation segments')
        for arm, steps in RESOLUTIONS.items():
            a0 = e['arms'][arm]
            runs = a0['runs']
            if [x['thermal_subdivisions'] for x in runs] != steps or comparable(*runs) != a0['event_resolution']:
                raise ValueError('Changed numerical window or disposition')
            summaries[arm] = []
            for run in runs:
                sub = run['thermal_subdivisions']
                for cycle in run['cycle_evidence']:
                    s1, _, s3, s4 = cycle['stages']
                    stages_from_samples(f[f'{arm}_{sub}'], cycle, e['source_profiles'])
                    cold = s4['cold_boundary_ledger']
                    signed = cold['external_reservoir_heat_into_machine_J']
                    thermo = sum(cold[key] for key in ('cold_blow_advective_enthalpy_gain_J', 'cold_glycol_inventory_delta_J'))
                    thermo -= sum(cold[key] for key in ('cold_load_sensor_into_cold_bus_J', 'ambient_leak_into_cold_bus_J'))
                    if abs(signed-thermo) > 1e-8:
                        raise ValueError('Signed stage-4 cold balance disagrees')
                    summaries[arm].append(dict(cycle=cycle['cycle'], step_s=.001/sub, start_s=cycle['start_s'], length_s=cycle['stop_s']-cycle['start_s'],
                        phase_before_both_blows=cycle['phase_before_both_blows'], phase_limit=threshold,
                        phase_route=phase_heat_directions(s1, s3, contract, threshold),
                        stage4_external_J=signed, stage4_stock_J=cold['cold_glycol_inventory_delta_J'],
                        stage4_advective_J=cold['cold_blow_advective_enthalpy_gain_J']))
    result = dict(schema='ecc_SE_cold_hold_bridge_readback_v1', execution=source, unique_bounded_observations=raw,
        observation_bytes=Path(raw['path']).stat().st_size, execution_bytes=a.execution.stat().st_size,
        review_only_no_new_integration=True, same_blow_volume_and_no_hold_flow_read_back=True, windows=summaries,
        fixed_comparison=e['fixed_10s_equal_dose_comparison'],
        live_phase_and_doses_verified=all(v['phase_before_both_blows'] for v in summaries['live_bridge']),
        decision='Reject the simple cold-hold bridge for native extension and performance. Its phase result '
                 'is admissible as a bounded thermal mechanism witness only; both matched fixed cycles lose '
                 'cold duty and the longer live arm has negative advective cold duty.',
        engineering_or_periodic_qualification=False, production_restore_allowed=False, strict_Table4=False)
    write(a.output, result)
    print('COLD_HOLD_BRIDGE_READBACK_SHA256='+info(a.output)['sha256'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--execution', type=Path, required=True)
    cli.add_argument('--execution-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
