"""Read back the rejected phase-dose pilot without integrating or restoring a state."""
import argparse
import hashlib
import math
from pathlib import Path

import numpy as np

from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Reference_HeatDriveECC_TensileCaloric import mechanical_state
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import commit, read, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, verify_protected


def frozen_unload_bound(xa, xr, tr, contract, limit, mode):
    """An optimistic crossing bound with the two frozen solid fields and no SE reloading."""
    xa, xr, tr = (np.asarray(v, dtype=float) for v in (xa, xr, tr))
    if (any(v.shape != (contract['nodes'],) for v in (xa, xr, tr))
            or not np.isfinite([xa, xr, tr]).all() or not 0. < limit < 1.
            or min(xa.min(), xr.min()) < -1e-10 or max(xa.max(), xr.max()) > 1. + 1e-10):
        raise ValueError('Require the frozen per-node solid evidence and original phase domain')
    geometry, materials = contract['geometry'], contract['materials']
    se = materials['SE']
    slope = se['T_As_K'] - se['T_Ms_K']
    if slope <= 0. or se['C_A_Pa_per_K'] <= 0.:
        raise ValueError('The bound uses the positive unload-surface and stress slopes')
    surface = se['T_As_K'] - slope * limit
    blocked = []
    for j in np.flatnonzero(xr > limit):
        candidate = xr.copy()
        candidate[j] = limit
        # Other nodes keeping their endpoint xM minimizes compatible stress at this crossing.
        sr = mechanical_state(xa, candidate, geometry, materials, mode)['sigma_r_Pa']
        threshold = surface + sr / se['C_A_Pa_per_K']
        if tr[j] <= threshold:
            blocked.append(dict(node_zero_based=int(j), xM=float(xr[j]), temperature_K=float(tr[j]),
                                optimistic_crossing_stress_Pa=sr, minimum_conditional_T_K=threshold,
                                minimum_conditional_warming_K=float(threshold-tr[j])))
    return dict(node_count=len(blocked), nodes=blocked,
                worst=max(blocked, key=lambda row: row['minimum_conditional_warming_K'], default=None))


def inspect_arm(name, arm, raw, contract, plan, limit):
    rows = []
    live = name.endswith('_live')
    for expected, m in zip(plan['thermal_subdivisions'], arm['measurements'], strict=True):
        cycle, = m['cycle_evidence']
        stages = cycle['stages']
        wanted = (1, 2, 3) if live else (1, 2, 3, 4)
        if (m['thermal_subdivisions'] != expected or tuple(r['stage'] for r in stages) != wanted
                or m['completed_phase_and_dose_cycles'] or m['completed_dose_cycles'] != int(not live)):
            raise ValueError('Unexpected pilot cycle disposition; do not extrapolate')
        cold = stages[2]
        data = raw[f'{name}_{expected}']
        if (data.ndim != 2 or data.shape[1] != 10 or not np.isfinite(data).all()
                or np.min(np.diff(data[:, 0])) < 0.):
            raise ValueError('Invalid bounded observation trace')
        hold = data[data[:, 2] == 3]
        e = cold['endpoint_phase_state']
        xr = np.asarray(e['SE_node_phase'])
        xa = np.asarray(e['SMA_node_phase'])
        tr = np.asarray(e['SE_node_temperature_K'])
        stress = compatibility(xa, xr, contract['geometry'], contract['materials'])['sigma_r_Pa']
        if (not np.array_equal(hold[0, 6:8], hold[-1, 6:8])
                or not np.array_equal(hold[:, 6:8], np.broadcast_to(hold[0, 6:8], hold[:, 6:8].shape))
                or np.any(hold[:, 8:]) or not cold['no_SE_throughflow_during_hold']
                or not np.array_equal(hold[-1, [0, 3, 4, 5]], [cold['stop_s'], xr.mean(), xr.min(), xr.max()])
                or not math.isclose(stress, e['common_SE_stress_Pa'], abs_tol=1e-6, rel_tol=0.)):
            raise ValueError('Stage 3 trace, saved endpoint, or original compatibility disagree')
        if live and (cold['disposition'] != 'hold_budget_exhausted' or cold['phase_ready']
                     or not math.isclose(cold['stop_s']-cold['start_s'],
                                         plan['maximum_hold_ticks']*plan['tick_s'], abs_tol=1e-12, rel_tol=0.)):
            raise ValueError('Live arm must show an actual timeout without cold release')
        end = hold[-1]
        tail = hold[np.argmin(np.abs(hold[:, 0]-(end[0]-1.)))]
        row = dict(thermal_subdivisions=expected, stage_dispositions=[s['disposition'] for s in stages],
                   absolute_stage_end_s=[s['stop_s'] for s in stages],
                   delivered_dose_m3=[s['delivered_volume_m3'] for s in stages[1::2]],
                   stage3_start_s=cold['start_s'], stage3_end_s=cold['stop_s'],
                   cold_end_mean_xM=float(xr.mean()), cold_end_max_xM=float(xr.max()),
                   cold_end_SMA_mean_xM=float(xa.mean()), cold_end_SE_temperature_range_K=[float(tr.min()), float(tr.max())],
                   cold_end_signed_stress_Pa=stress, tail_window_duration_s=float(end[0]-tail[0]),
                   tail_window_decrease_max_xM=float(tail[5]-end[5]), numerical=m['numerical'])
        if live:
            row['frozen_crossing_bounds'] = {mode: frozen_unload_bound(xa, xr, tr, contract, limit, mode)
                                             for mode in ('bilateral_signed', 'unilateral_tension')}
        rows.append(row)
    coarse, fine = rows
    clocks = [abs(x-y) for x, y in zip(coarse['absolute_stage_end_s'], fine['absolute_stage_end_s'], strict=True)]
    same = coarse['stage_dispositions'] == fine['stage_dispositions']
    resolved = same and max(clocks) <= plan['tick_s'] + 1e-12
    if arm['resolution'] != dict(same_dispositions=same, maximum_phase_event_clock_difference_s=max(clocks),
                                 passes=resolved):
        raise ValueError('Recomputed resolution disposition differs from the original')
    return dict(clock_resolved=resolved, absolute_stage_end_defects_s=clocks, rows=rows)


def main(a):
    source = info(a.execution, a.execution_sha256)
    e = record(source)
    if (e['schema'] != 'ecc_phase_dose_reference_execution_v1' or not e['collection_complete']
            or any(e[k] for k in ('all_dispositions_and_release_clocks_resolved', 'archived_states_imported',
                                  'operating_point_saved', 'production_recovery_allowed', 'Table4_eligible'))):
        raise ValueError('This review is restricted to the completed but numerically rejected pilot')
    plan = record(e['plan'])
    contract = record(plan['cold_graph'])
    raw_path = e['observation_file']
    if Path(raw_path['path']).resolve() != a.execution.resolve().with_name('bounded_observations.npz'):
        raise ValueError('Expected the unique nearby raw observation archive')
    verify_protected({raw_path['path']: raw_path['sha256']})
    for x in e['producer_sources']:
        check_producer(Path(x['path']).name, e['execution_commit'], x['sha256'])
    d = {}
    with np.load(raw_path['path'], allow_pickle=False) as raw:
        for stage, p in e['matched_profiles'].items():
            q = raw[f'prescribed_mass_flow_stage_{stage}']
            digest = hashlib.sha256(q.astype('<f8').tobytes()).hexdigest().upper()
            dose = math.fsum(q) * plan['tick_s'] / p['reference_density_kg_m3']
            if (digest != p['supplied_profile_sha256'] or q.shape != (plan['blow_ticks'],)
                    or not 0. <= q.min() <= q.max() <= plan['mass_cap_kg_s']
                    or not math.isclose(dose, p['target_volume_m3'], abs_tol=1e-15, rel_tol=0.)):
                raise ValueError('Observed dose program does not match the original face volume and cap')
        if list(e['results']) != plan['arms']:
            raise ValueError('Missing registered comparison arms')
        for name, arm in e['results'].items():
            side = a.execution.with_name(name+'_decision.json')
            if read(side) != arm:
                raise ValueError('Standalone arm decision disagrees with the execution')
            d[name] = dict(decision_input=info(side),
                           **inspect_arm(name, arm, raw, contract, plan, e['held_phase_threshold']))
    result = dict(schema='ecc_phase_dose_frozen_readback_v1', review_commit=commit(), source=source, source_raw=raw_path,
        cold_graph=plan['cold_graph'], plan=e['plan'], results=d, phase_screen_limit=e['held_phase_threshold'],
        physical_integrations_this_review=0, clock_gate_unchanged=True, pilot_qualified=False,
        bound_scope='Frozen SE temperatures and SMA phase, no SE reloading; minimum stress at an individual '
                    'crossing keeps all other SE nodes at the endpoint phase. A nonpositive driving force '
                    'cannot reach the screen at these fields. This is not an infinite-time bound for evolving '
                    'temperatures, or a dynamic unilateral-tension arm.',
        mainline_recovery_allowed=False, engineering_cycle_qualified=False, Table4_eligible=False)
    write(a.output, result)
    print('PHASE_DOSE_FROZEN_REVIEW_SHA256='+info(a.output)['sha256'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--execution', type=Path, required=True)
    cli.add_argument('--execution-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
