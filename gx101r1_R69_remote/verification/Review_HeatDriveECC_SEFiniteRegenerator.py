"""Independent compact-trace and thermal-routing review, without a further solve."""
import argparse
from pathlib import Path

import numpy as np

from Review_HeatDriveECC_SEColdHoldBridge import stages_from_samples
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SEFiniteRegenerator import ARMS, CYCLES, OBSERVATION_COLUMNS, fixed_comparison
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, verify_protected


def check_stock_trace(raw, cycle, profiles, stock_cap, energy_at_entry):
    t0 = 10.*(cycle['cycle']-1)
    clock = [t0+x for x in (0., 3.5, 5., 8.5, 10.)]
    view = dict(cycle=cycle['cycle'], stages=[], both_doses_delivered=True)
    last = energy_at_entry
    for i, s in enumerate(cycle['stages']):
        u = s['stock']
        if (s['stage'] != i+1 or s['start_s'] != clock[i] or s['stop_s'] != clock[i+1]
                or u['start_usable_J'] != last or abs(u['source_sink_residual_J']) > 1e-8):
            raise ValueError('Discontinuous stock or incorrect original 10 s window')
        last = u['final_usable_J']
        # The legacy meter's column 14 is unsigned transfer. Each active stage
        # here has only one allowed heat direction, so the stock change is equivalent.
        ledger = dict(s['cold_boundary_ledger'], bridge_absolute_transfer_J=abs(u['net_change_J']))
        view['stages'].append(dict(s, cold_boundary_ledger=ledger))
    stages_from_samples(raw[:, :15], view, profiles)
    slices = [raw[(raw[:, 1] == cycle['cycle']) & (raw[:, 2] == i)] for i in range(1, 5)]
    for i, (s, x) in enumerate(zip(cycle['stages'], slices, strict=True), 1):
        u = x[:, 15]
        direction = np.diff(u)
        if (u.min() < -1e-9 or u.max() > stock_cap+1e-9
                or not np.array_equal(u[[0, -1]], [s['stock']['start_usable_J'], s['stock']['final_usable_J']])
                or i in (2, 4) and (np.abs(direction) > 1e-10).any()
                or i == 1 and (direction < -1e-10).any()
                or i == 3 and (direction > 1e-10).any()):
            raise ValueError('Sample history contradicts storage bounds or contact direction')
    all_u = cycle['stock']
    if (all_u['start_usable_J'] != energy_at_entry or all_u['final_usable_J'] != last
            or abs(all_u['charged_J']-all_u['recovered_J']-all_u['net_change_J']) > 1e-8):
        raise ValueError('Sample-backed cycle energy did not close')
    return last, slices[2]


def recovery_diagnostics(cycle, samples, contract, threshold):
    s = cycle['stages'][2]
    x = np.asarray(s['endpoint_phase_state']['SE_node_phase'])
    temp = np.asarray(s['endpoint_phase_state']['SE_node_temperature_K'])
    mat = contract['materials']['SE']
    q = np.asarray(s['stock']['net_heat_into_SE_each_cell_J'])
    failed = x>threshold
    weak = int(x.argmax())
    recovery = cycle['stock']['recovered_J']
    if abs(q.sum()-recovery) > 1e-8 or np.any(q < -1e-10):
        raise ValueError('Per-cell passive release does not add up to the actual recovered heat')
    early = None
    if recovery>0.:
        i = np.flatnonzero(samples[:, 15] <= (samples[0, 15]-.90*recovery))[0]
        early = dict(sample_time_into_stage3_s=float(samples[i, 0]-samples[0, 0]),
                     SE_martensite_mean_at_sample=float(samples[i, 3]),
                     SE_martensite_max_at_sample=float(samples[i, 5]),
                     stock_remaining_at_sample_J=float(samples[i, 15]))
    surface = mat['T_As_K']+(mat['T_Ms_K']-mat['T_As_K'])*threshold
    return dict(hot_hold_residual=cycle['stages'][0]['worst_node_phase_residual_at_end'],
        cold_hold_residual=float(x[weak]), cold_hold_worst_node_zero_based=weak, its_temperature_K=float(temp[weak]),
        current_compatible_stress_Pa=s['endpoint_phase_state']['common_SE_stress_Pa'],
        cold_screen_stress_ceiling_at_frozen_temperature_Pa=float(mat['C_A_Pa_per_K']*(temp[weak]-surface)),
        nodes_still_above_cold_phase_screen=np.flatnonzero(failed).tolist(),
        heat_delivered_to_nodes_still_above_screen_at_end_J=float(q[failed].sum()),
        remaining_reverse_latent_conversion_J=float(contract['solid_mass_kg']['SE']*mat['Delta_h_J_per_kg']
                                                   *np.maximum(x-threshold, 0.).mean()),
        first_available_50ms_sample_after_90percent_actual_discharge=early)


def main(a):
    source = info(a.execution, a.execution_sha256)
    e = record(source)
    if (e['schema'] != 'ecc_SE_finite_regenerator_execution_v1' or not e['completed']
            or not e['no_native_pressure_or_pump_solved'] or e['operating_point_saved']
            or e['production_recovery_allowed'] or e['recovered_original_state'] or e['Table4_eligible']
            or e['observation_columns'] != list(OBSERVATION_COLUMNS)):
        raise ValueError('Not the isolated fixed-clock sealed-stock comparison')
    for src in e['sources']:
        check_producer(Path(src['path']).name, e['producer'], src['sha256'])
    spec = record(e['plan'])
    old = record(spec['bridge_execution'])
    pilot = record(record(old['plan'])['pilot_execution'])
    contract = record(record(pilot['plan'])['cold_graph'])
    threshold = pilot['held_phase_threshold']
    raw = e['bounded_observation']
    if Path(raw['path']).resolve() != a.execution.resolve().with_name('bounded_observations.npz'):
        raise ValueError('Require the unique same-root trace')
    verify_protected({raw['path']: raw['sha256']})
    cap = e['design']['usable_capacity_J']
    summaries = {}
    count = 0
    with np.load(raw['path'], allow_pickle=False) as f:
        if set(f.files) != {f'{arm}_{s}' for arm, steps in ARMS.items() for s in steps}:
            raise ValueError('Unexpected arm/sampling coverage')
        for arm, steps in ARMS.items():
            summaries[arm] = []
            runs = e['results'][arm]
            if [r['thermal_subdivisions'] for r in runs] != steps:
                raise ValueError('Missing fixed-clock refinement arm')
            for r in runs:
                sub = r['thermal_subdivisions']
                trace = f[f'{arm}_{sub}']
                if trace.ndim != 2 or trace.shape[1] != len(OBSERVATION_COLUMNS) or not np.isfinite(trace).all():
                    raise ValueError('Invalid bounded thermal/stock trace')
                last = 0.
                if [c['cycle'] for c in r['cycle_evidence']] != list(range(1, CYCLES+1)):
                    raise ValueError('Missing actual cycle')
                for c in r['cycle_evidence']:
                    last, cold = check_stock_trace(trace, c, e['source_profiles'], cap, last)
                    d = recovery_diagnostics(c, cold, contract, threshold)
                    d.update(cycle=c['cycle'], thermal_step_s=.001/sub, end_usable_energy_J=last,
                             charged_J=c['stock']['charged_J'], recovered_J=c['stock']['recovered_J'])
                    summaries[arm].append(d)
                    count += 1
    compare = fixed_comparison(e['results'], old)
    if compare != e['same_window_comparison']:
        raise ValueError('Recomputed fixed-window cold comparisons disagree')
    charge, recovered = [e['results'][name][-1]['cycle_evidence'][0]
                         for name in ('charge_only', 'charge_and_recover')]
    if charge['stages'][:2] != recovered['stages'][:2]:
        raise ValueError('The same hot route must have an exact C1 prefork before attributing the contrast')
    a0, a1 = (c['cold_boundary_ledger'] for c in (charge, recovered))
    result = dict(schema='ecc_SE_finite_regenerator_readback_v1', execution=source, unique_bounded_raw=raw,
        independently_reconciled_cycles=count, same_mass_dose_readback=True, no_stock_reset_or_preload=True,
        stage1_stage2_charge_only_and_recovery_C1_bit_exact=True,
        C1_return_heat_effect_J={key: a1[key]-a0[key] for key in (
            'external_reservoir_heat_into_machine_J', 'cold_blow_advective_enthalpy_gain_J')},
        cycle_diagnostics=summaries, matched_cycle_comparison=compare,
        frozen_stress_scope='Instantaneous driving-force comparison at the unchanged cold solid temperature '
                            'and the screen phase, not a trajectory or an identified material limit.',
        disposition='Reject native extension. Heat recovery is conservative and affected phase, but not joint '
                    'phase/dose readiness and preserved cold duty at the original clock. Do not tune store capacity '
                    'to replace a mechanically and thermally admissible loading and unloading trajectory.',
        qualified_for_outer_solve=False, production_restore_allowed=False, Table4_eligible=False)
    write(a.output, result)
    print('FINITE_REGENERATOR_READBACK_SHA256='+info(a.output)['sha256'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--execution', type=Path, required=True)
    cli.add_argument('--execution-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
