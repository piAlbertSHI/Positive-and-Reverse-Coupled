"""Compare a short native prefix or disk handoff directly with frozen C2 ticks."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import check_producer, load_cycle
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


GROUPS = {'drive': 56, 'workspace': 36, 'sources': 52, 'storage': 585}
MEMORY_WIDTHS = {'ECC_Constitutive21_StateDelay': 210, 'ECC_Constitutive21_SE_TempDelay': 21,
                 'ECC_Constitutive21_SMA_TempDelay': 21, 'SMAPressurePI_Integrator': 1}
DT = .001
REPO = Path(__file__).resolve().parents[1]


def checked_slice(clock, start, stop):
    expected = np.arange(start, stop+1, dtype=np.float64)*DT
    tolerance = 16*np.spacing(max(1.0, abs(expected[-1])))
    if (clock.shape != expected.shape or not np.isfinite(clock).all() or
            not np.all(np.diff(clock) > 0) or np.any(np.abs(clock-expected) > tolerance)):
        raise ValueError(f'Missing, duplicate, or shifted sample on absolute ticks {start}:{stop}')


def compare_packet(reference, actual, start, stop, event_ticks=(), *, reference_origin=0):
    if reference.keys() != actual.keys():
        raise ValueError('Native trace identities changed')
    if len(set(event_ticks)) != len(event_ticks) or any(not start < t < stop for t in event_ticks):
        raise ValueError('Each event needs observed samples on both sides')
    if start < reference_origin:
        raise ValueError('Requested window begins before the reference')
    indices = slice(start-reference_origin,stop+1-reference_origin)
    nvalues = 0
    matches = 0
    bit_matches = 0
    key_changes = []
    bit_changes = []
    maxima = {}
    event_matches = {t: 0 for t in event_ticks}
    for key, old in reference.items():
        new = actual[key]
        original_clock = old['time_s'][indices]
        checked_slice(original_clock, start, stop)
        checked_slice(new['time_s'], start, stop)
        a, b = old['values'][indices], new['values']
        if old['unit'] != new['unit'] or a.shape != b.shape:
            raise ValueError(f'Unit or channel dimensions changed: {key}')
        nvalues += a.size
        eq = a == b
        matches += int(eq.all())
        abits, bbits = a.view(np.uint64), b.view(np.uint64)
        bit_eq = abits == bbits
        bit_matches += int(bit_eq.all())
        for tick in event_ticks:
            j = tick-start
            event_matches[tick] += int(bit_eq[j-1:j+2].all())
        magnitude = float(np.max(np.abs(b-a)))
        if a.shape[1] == 1:
            maxima[old['unit']] = max(maxima.get(old['unit'], 0.0), magnitude)
        if not eq.all():
            row, col = np.argwhere(~eq)[0]
            key_changes.append(dict(block_path=key[0], state_name=key[1], unit=old['unit'],
                first_difference_tick=int(start+row), component_index_zero_based=int(col),
                reference_at_first_difference=float(a[row,col]), observed_at_first_difference=float(b[row,col]),
                max_abs_difference_raw_units=magnitude, changed_samples=int(np.count_nonzero(~eq.all(axis=1)))))
        if not bit_eq.all():
            row, col = np.argwhere(~bit_eq)[0]
            bit_changes.append(dict(block_path=key[0], state_name=key[1], unit=old['unit'],
                first_difference_tick=int(start+row), component_index_zero_based=int(col),
                reference_ieee754_bits=f'{int(abits[row,col]):016X}', observed_ieee754_bits=f'{int(bbits[row,col]):016X}'))
    key_changes.sort(key=lambda x: (x['first_difference_tick'], x['block_path'], x['state_name']))
    bit_changes.sort(key=lambda x: (x['first_difference_tick'], x['block_path'], x['state_name']))
    return dict(trace_keys=len(reference), matching_trace_keys=matches, bitwise_matching_trace_keys=bit_matches,
                scalar_values=int(nvalues), window_samples=stop-start+1, scalar_max_abs_by_unit=maxima,
                first_divergent_traces=key_changes[:12], first_bitwise_divergent_traces=bit_changes[:12],
                event_three_tick_bitwise_matching_trace_keys={str(k): v for k,v in event_matches.items()})


def _registration(file, digest):
    r = verified(file, digest)
    if (r['schema'] != 'ecc_se_moving_restore_probe_v1' or r['observation_step_s'] != DT or
            (r['snapshot_tick'], r['stop_tick']) != (3560,3700) or r['production_recovery_allowed']):
        raise ValueError('Require a bounded moving-SE restore registration')
    return r


def _candidate(record, execution, snapshot, name='QUARANTINE_native_prefix_operating_point.mat', *, require_nonzero_pi=True):
    c = record['candidate']
    p = Path(c['path'])
    if (p.resolve().parent != execution.resolve().parent or p.name != name
            or sha256(p) != c['sha256'] or c['production_recovery_allowed'] or c['snapshot_s'] != snapshot
            or c['public_state_group_count'] != 73 or
            {k: v['width'] for k,v in c['named_memory'].items()} != MEMORY_WIDTHS or
            (require_nonzero_pi and c['named_memory']['SMAPressurePI_Integrator']['max'] == 0)):
        raise ValueError('Unregistered, lost, or changed moving prefix state')
    return c['sha256']


def load_native_reference(s, *, full=False):
    reference_file = REPO/s['reference_execution_relative_path']
    data = load_cycle(reference_file, s['reference_execution_sha256'],
                      REPO/s['reference_contract_relative_path'], two_cycle=True)
    prior = verified(REPO/s['reference_review_relative_path'], s['reference_review_sha256'])
    if (prior['execution_sha256'] != s['reference_execution_sha256'] or prior['restart_eligible'] or
            not prior['both_observed_scope_pass'] or not prior['both_registered_design_envelopes_pass']):
        raise ValueError('Require the accepted C2 observation reference, not a restart authorization')
    return data if full else data[:2]


def check_execution(e, s, ref, d, registration_sha, start, stop, schema, restored, *, command_horizons=None):
    if command_horizons is None:
        command_horizons = ref['two_cycle_program']['existing_input_horizons_s']
    if (e['schema'] != schema or e['registration_sha256'] != registration_sha or
            e['reference_execution_sha256'] != s['reference_execution_sha256'] or e['model_sha256'] != ref['model_sha256'] or
            Path(e['model_path']).resolve() != Path(ref['model_path']).resolve() or
            e['window_s'] != [start*DT,stop*DT] or e['absolute_command_horizons_s'] != command_horizons or
            not e['collection_complete'] or not e['physical_simulation_completed'] or e['stop_event'] != 'ReachedStopTime' or
            e['capture_errors'] or e['checksum_policy'] != 'error/error' or e['used_complete_operating_point'] != restored or
            e['used_C200_or_C2_terminal_state'] or e['source_state_modified'] or e['production_recovery_allowed']):
        raise ValueError('The recorded probe changed its registered state, configuration, or scope')
    check_producer('Run_HeatDriveECC_SEPrechargedRestoreProbe.m', e['execution_commit'], e['producer_sha256'])
    check_producer('Capture_HeatDriveECC_SECyclePackets.m', e['execution_commit'], e['collector_sha256'])
    boundary = e['boundary']
    if verified(Path(boundary['path']), boundary['sha256']) != d['boundary']:
        raise ValueError('The probe boundary registry changed')


def compare_execution_packets(e, d, start, stop, events=()):
    if set(e['packets']) != set(GROUPS):
        raise ValueError('A required probe packet is missing')
    results = {}
    for name, count in GROUPS.items():
        p = e['packets'][name]
        if p['columns'] != count or sha256(Path(p['path'])) != p['sha256']:
            raise ValueError(f'Changed {name} probe packet')
        ref_packet = d['native' if name == 'storage' else name]
        if len(ref_packet) != count:
            raise ValueError(f'Unexpected {name} reference coverage')
        results[name] = compare_packet(ref_packet, load(Path(p['path'])), start, stop, events)
    return results


def review(registration, registration_sha, execution, execution_sha, output):
    s = _registration(registration, registration_sha)
    ref,d = load_native_reference(s)
    e = verified(execution, execution_sha)
    arm = e['arm']
    if arm not in ('prefix','restore'):
        raise ValueError('Unknown probe arm')
    restored = arm == 'restore'
    start = s['snapshot_tick'] if restored else 0
    stop = s['stop_tick'] if restored else s['snapshot_tick']
    check_execution(e,s,ref,d,registration_sha,start,stop,'ecc_se_moving_restore_execution_v1',restored)
    snapshot = s['snapshot_tick']*DT
    separate_pid = False
    if restored:
        p = e['prefix']
        r = verified(Path(p['prefix_review_path']), p['prefix_review_sha256'])
        pe_file = Path(r['execution_path'])
        pe = verified(pe_file, p['prefix_execution_sha256'])
        candidate_sha = _candidate(pe, pe_file, snapshot)
        separate_pid = e['process_pid'] != pe['process_pid']
        if (r['schema'] != 'ecc_se_moving_restore_readback_v1' or r['arm'] != 'prefix' or not r['all_named_values_exact'] or
                not r['short_probe_input_only'] or r['production_recovery_allowed'] or r['registration_sha256'] != registration_sha or
                r['execution_sha256'] != p['prefix_execution_sha256'] or not separate_pid or
                p['prefix_process_pid'] != pe['process_pid'] or p['snapshot_s'] != snapshot or
                p['operating_point_path'] != pe['candidate']['path'] or p['operating_point_sha256'] != candidate_sha or
                candidate_sha != r['candidate_sha256']):
            raise ValueError('The restore did not load the checked prefix in a separate process')
    else:
        candidate_sha = _candidate(e, execution, snapshot)
    results = compare_execution_packets(e,d,start,stop)
    exact = all(r['trace_keys'] == r['matching_trace_keys'] for r in results.values())
    result = dict(schema='ecc_se_moving_restore_readback_v1', arm=arm, registration_sha256=registration_sha,
        execution_path=str(execution.resolve()), execution_sha256=execution_sha, review_sha256=sha256(Path(__file__)),
        reference_execution_sha256=s['reference_execution_sha256'], candidate_sha256=candidate_sha,
        absolute_ticks=[start,stop], no_interpolation=True, clock_roundoff_bound_in_ulps=16,
        separate_MATLAB_process=separate_pid, travelled_named_values=sum(r['scalar_values'] for r in results.values()),
        packet_comparisons=results, all_named_values_exact=exact,
        short_probe_input_only=not restored and exact, moving_stage2_disk_handoff_verified=restored and exact,
        warm_cycle_or_commutation_qualified=False, production_recovery_allowed=False, periodic_or_Table4_qualified=False)
    write(output, result)
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','execution','output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--registration-sha256', required=True)
    p.add_argument('--execution-sha256', required=True)
    a = p.parse_args()
    result = review(a.registration, a.registration_sha256, a.execution, a.execution_sha256, a.output)
    print({k: result[k] for k in ('arm','absolute_ticks','travelled_named_values','all_named_values_exact',
                                  'separate_MATLAB_process','moving_stage2_disk_handoff_verified')})
    if not result['all_named_values_exact']:
        raise SystemExit(2)
