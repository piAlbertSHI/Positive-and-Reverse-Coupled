"""Audit two continuous native cycles without treating a cold transient as periodic."""
import argparse
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SECompliantCycle import (
    PISTON, evaluate_cycle, load_cycle, scalar, write_cycle_signals,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


STEP = .001
SAMPLES = 10000
GROUPS = ('drive', 'workspace', 'sources', 'native')


def split_cycles(data):
    raw = data['time']
    time = np.arange(2*SAMPLES+1)*STEP
    if raw.shape != time.shape or not np.all(abs(raw-time) <= 16*np.spacing(20.)):
        raise ValueError('Missing or shifted native clock samples')
    local = time[:SAMPLES+1]
    cycles = []
    for cycle in range(2):
        idx = slice(cycle*SAMPLES, (cycle+1)*SAMPLES+1)
        d = dict(data, time=local)
        for group in GROUPS:
            rows = {}
            for key, trace in data[group].items():
                if not np.array_equal(trace['time_s'], raw):
                    raise ValueError(f'{group} {key} is not on the native common clock')
                rows[key] = dict(trace, time_s=local, values=trace['values'][idx])
            d[group] = rows
        cycles.append(d)
    return cycles


def distribution(delta, labels, local_time):
    delta = abs(np.asarray(delta))
    vmax = np.unravel_index(delta.argmax(), delta.shape)
    i = int(np.ceil(.99*delta.size))-1
    return dict(maximum=float(delta[vmax]), p99=float(np.partition(delta.ravel(), i)[i]),
                rms=float(np.sqrt(np.mean(delta**2))), peak_channel=labels[vmax[1]],
                peak_local_time_s=float(local_time[vmax[0]]))


def temperatures(data, *, expected_storages=95):
    """Return the native storage temperatures and the legacy bed/sink subset."""
    labels = sorted((path, name) for (path, name) in data['native'] if name in ('T', 'T_I'))
    full = [native_value(data, path, name, 'K') for path, name in labels]
    sinks = [(path, name) for path, name in labels if name == 'T' and
             path.rsplit('/', 1)[-1] in ('HotSinkMass', 'ColdSinkMass')]
    if len(full) != expected_storages or len(sinks) != 3 or not any(path.endswith('/SHEX/HotSinkMass') for path, _ in sinks):
        raise ValueError('Incomplete storage and sink temperature coverage')
    full.extend(scalar(data, PISTON, n, 'K') for n in ('T_A', 'T_B'))
    names = [path for path, _ in labels]+[PISTON+':A', PISTON+':B']
    beds = [signal(data, name) for name in ('SMA_Tx21_internal', 'SE_Tx21_internal')]
    if any(bed.shape != (len(data['time']), 21) for bed in beds):
        raise ValueError('Require 21 temperature coordinates for each observed bed')
    sink_cols = [native_value(data, path, name, 'K') for path, name in sinks]
    legacy = np.column_stack([*beds, *sink_cols])
    legacy_names = [f'{bed}:{i+1}' for bed in ('SMA', 'SE') for i in range(21)]+[path for path, _ in sinks]
    return np.column_stack(full), names, legacy, legacy_names


def observed_drift(first, second, *, endpoint_seconds=(10,20), expected_storages=95):
    t = first['time']; v = first['options']['validation']
    a, labels, old_a, old_names = temperatures(first,expected_storages=expected_storages)
    b, labels_b, old_b, old_names_b = temperatures(second,expected_storages=expected_storages)
    if labels != labels_b or old_names != old_names_b:
        raise ValueError('Changed temperature coordinate identity')
    xa = signal(first, 'ECC_constitutive21_output')[:, 42:84]
    xb = signal(second, 'ECC_constitutive21_output')[:, 42:84]
    phase_names = [f'{bed}:xM:{i+1}' for bed in ('SMA', 'SE') for i in range(21)]
    # The existing same-phase test samples 401 positions. Each is a native tick here.
    grid = slice(None, None, 25)
    legacy_t = distribution((old_b-old_a)[grid], old_names, t[grid])
    phase = distribution((xb-xa)[grid], phase_names, t[grid])
    bed_sink_end = lambda z: np.r_[z[-2, :21].mean(), z[-2, 21:42].mean(), z[-2, 42:]]
    mean_excursions = lambda z: np.array([(y.min(), y.max()) for y in
        (z[:-1, :21].mean(1), z[:-1, 21:].mean(1))])
    stats = dict(temperature_endpoint=float(abs(bed_sink_end(old_b)-bed_sink_end(old_a)).max()),
                 temperature_p99=legacy_t['p99'], temperature_rms=legacy_t['rms'],
                 phase_mean_extrema=float(abs(mean_excursions(xb)-mean_excursions(xa)).max()),
                 phase_p99=phase['p99'], phase_rms=phase['rms'])
    limits = dict(temperature_endpoint=('max_periodic_endpoint_drift_K', .05),
                  temperature_p99=('max_periodic_same_phase_temperature_p99_drift_K', .05),
                  temperature_rms=('max_periodic_same_phase_temperature_rms_drift_K', .01),
                  phase_mean_extrema=('max_periodic_phase_drift', 1.e-4),
                  phase_p99=('max_periodic_same_phase_phase_p99_drift', .002),
                  phase_rms=('max_periodic_same_phase_phase_rms_drift', .0004))
    original = {k: dict(value=stats[k], limit=float(v.get(key, default)),
                         within_limit=bool(stats[k] <= v.get(key, default))) for k, (key, default) in limits.items()}
    extra = []
    for name, unit in (('p_A', 'Pa'), ('p_B', 'Pa'), ('wall_offset_A', 'm^3'),
                       ('wall_offset_B', 'm^3'), ('stored_mass_A', 'kg'), ('stored_mass_B', 'kg'), ('x', 'm')):
        before, after = (scalar(d, PISTON, name, unit) for d in (first, second))
        extra.append(dict(channel=name, unit=unit, endpoint_difference=float(after[-1]-before[-1]),
                          same_phase_maximum=float(abs(after-before).max())))
    pi = signal(second, 'cv_PI_sma_state')-signal(first, 'cv_PI_sma_state')
    endpoint_label='t%d_t%d'%endpoint_seconds
    n=expected_storages+2
    return dict(compare_only_one_pair=True, no_interpolation=True,
        legacy_formula_on_observed_beds_and_sink_stocks=original,
        legacy_endpoints_and_extrema_exclude_next_cycle_boundary=True, legacy_same_phase_samples=401,
        legacy_maxima_are_diagnostic_not_p99_limits=dict(temperature_K=legacy_t['maximum'], phase=phase['maximum']),
        all_42_phase_same_phase=distribution(xb-xa, phase_names, t),
        additional_piston_state_drift=extra, observed_SMA_PI_same_phase_maximum=float(abs(pi).max()),
        minimum_cycles_for_production_check=10, native_periodic_steady_state_qualified=False, **{
            f'all_{n}_temperature_same_phase_K':distribution(b-a, labels, t),
            f'all_{n}_temperature_endpoints_exact_{endpoint_label}_K':distribution((b-a)[-1:], labels, t[-1:]),
            f'all_42_phase_endpoints_exact_{endpoint_label}':distribution((xb-xa)[-1:], phase_names, t[-1:])})


def compare_prefix(reference, measured):
    stats = {}
    for group in GROUPS:
        left, right = reference[group], measured[group]
        if left.keys() != right.keys():
            raise ValueError('Changed observation coverage relative to C1')
        by_unit = {}
        equal = 0
        for key, then in left.items():
            now = right[key]
            if (then['unit'] != now['unit'] or then['values'].shape != now['values'].shape
                    or not np.array_equal(then['time_s'], now['time_s'])):
                raise ValueError(f'Mismatched observed C1 prefix at {group} {key}')
            delta = abs(now['values']-then['values'])
            equal += int(np.array_equal(now['values'], then['values']))
            if then['values'].shape[1] == 1:
                unit = then['unit']
                row = by_unit.setdefault(unit, dict(maximum=0., maximum_before_terminal=0.))
                row['maximum'] = max(row['maximum'], float(delta.max()))
                row['maximum_before_terminal'] = max(row['maximum_before_terminal'], float(delta[:-1].max()))
        stats[group] = dict(trace_keys=len(left), equal_trace_keys=equal,
                            scalar_difference_by_native_unit=by_unit)
    return stats


def examine(execution, digest, contract_file, output):
    e, data, plan, init, design, liquid = load_cycle(execution, digest, contract_file, two_cycle=True)
    spec = verified(contract_file, e['contract_sha256'])
    _, reference, *_ = load_cycle(Path(spec['admitted_C1_execution_path']), spec['admitted_C1_execution_sha256'],
                                 Path(spec['admitted_C1_contract_path']))
    first, second = split_cycles(data)
    prefix = compare_prefix(reference, first)
    drift = observed_drift(first, second)
    output.mkdir(parents=True)
    windows = []
    for k, cycle in enumerate((first, second), 1):
        record, signals = evaluate_cycle(e, cycle, plan, init, design, liquid, cold_start=(k==1))
        plot = output/f'cycle_{k:02d}_signals.csv'
        write_cycle_signals(plot, cycle, signals)
        record.update(window_s=[(k-1)*10, k*10], figure_source_csv_sha256=sha256(plot))
        path = output/f'cycle_{k:02d}_review.json'
        write(path, record)
        windows.append(dict(cycle=k, review_path=str(path.resolve()), review_sha256=sha256(path),
            failed_observed_gates=record['failed_checks'], observed_scope_pass=record['observed_scope_pass'],
            engineering_design_conditions_met=record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met']))
    record = dict(schema='ecc_se_precharged_continuous_c2_independent_readback_v1', execution_sha256=digest,
        contract_sha256=e['contract_sha256'], audit_sha256=sha256(Path(__file__)),
        common_audit_sha256=sha256(Path(__file__).with_name('Review_HeatDriveECC_SECompliantCycle.py')),
        completed_cycles=2, checked_cycle_windows=windows, same_phase_readback=drift,
        matched_cold_C1_observed_prefix=prefix, prefix_reference_sha256=spec['admitted_C1_execution_sha256'],
        both_observed_scope_pass=all(r['observed_scope_pass'] for r in windows),
        both_registered_design_envelopes_pass=all(r['engineering_design_conditions_met'] for r in windows),
        restart_eligible=False, full_device_mechanism_gate_released=False, periodic_steady_state=False,
        snapshot_is_quarantined=e['quarantine_snapshot']['written'], snapshot_restore_equivalence_evaluated=False,
        Table4_eligible=False, long_engineering_chain_released=False)
    write(output/'continuous_C2_review.json', record)
    return record


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('execution', 'contract', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--sha256', required=True)
    a = p.parse_args()
    result = examine(a.execution, a.sha256, a.contract, a.output)
    print({k: result[k] for k in ('both_observed_scope_pass', 'both_registered_design_envelopes_pass',
                                 'checked_cycle_windows', 'periodic_steady_state', 'restart_eligible')})
