"""Separate warm inventory drift, true mass residual, and solver wall time without running MATLAB."""
import argparse
import json
from pathlib import Path

import numpy as np

from Review_HeatDriveECC_SMARoutedColdProbe import MASS_ATOL_KG, read_trace
from Run_HeatDriveECC_HHEXDownstreamC3 import ARM, NATIVE, WINDOW, checked_run
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows, cycle_view
from Run_HeatDriveECC_HHEXFiniteWarmC3 import checked_inputs
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import arm_packets, info, record, same_record


def stage_mass(t, edges_s, mass, a, b):
    """Use right endpoints for native backward Euler, including the stage-closing tick."""
    edges = np.asarray(edges_s)
    lookup = np.round(t*1000).astype(int)
    cuts = np.searchsorted(lookup, np.round(edges*1000).astype(int))
    if (cuts[0] != 0 or cuts[-1] != len(t)-1 or np.any(np.diff(cuts) <= 0)
            or not np.array_equal(lookup, np.arange(len(t))) or not np.allclose(t[cuts], edges, atol=1e-10, rtol=0)):
        raise ValueError('Expected the complete native 1 ms stage clock')
    out = []
    for lo, hi in zip(cuts[:-1], cuts[1:]):
        dt = np.diff(t[lo:hi+1])
        integrated = [float(v[lo+1:hi+1]@dt) for v in (a, b)]
        delta = float(mass[hi]-mass[lo])
        residual = delta-sum(integrated)
        if abs(residual) > MASS_ATOL_KG:
            raise ValueError('Signed faces do not close the observed inventory')
        out.append(dict(port_A_into_stock_kg=integrated[0], port_B_into_stock_kg=integrated[1],
                        measured_delta_kg=delta, measured_minus_port_integral_kg=residual))
    return out


def stock_drift(cycle, routes):
    t = cycle['time']
    ends = [float(v) for v in cycle['options']['schedule']['stage_end_s']]
    result = {}
    for route in routes:
        p = route['block_path']
        def get(name, unit):
            return read_trace(cycle['native'], p, name, unit, t)
        m, pressure = get('stored_mass', 'kg'), get('p_I', 'Pa')
        stages = stage_mass(t, [0, *ends], m, get('mdot_A', 'kg/s'), get('mdot_B', 'kg/s'))
        result[route['tag']] = dict(stages=stages, largest_abs_change_stage=1+int(np.argmax(
            [abs(s['measured_delta_kg']) for s in stages])),
            mass_endpoints_kg=m[[0, -1]].tolist(), pressure_endpoints_Pa=pressure[[0, -1]].tolist(),
            full_cycle_delta_kg=float(m[-1]-m[0]))
    return dict(local_stage_end_s=ends, individual_stocks=result,
                sum_of_only_these_stocks_delta_kg=sum(row['full_cycle_delta_kg'] for row in result.values()))


def solver_timing(observer, execution):
    rows = [json.loads(line) for line in Path(observer['path']).read_text(encoding='utf-8').splitlines()]
    begin, end = execution['window_s']
    samples = [r for r in rows if r['phase'] == 'solver_time_sample']
    t = np.array([r['simulation_time_s'] for r in samples])
    if (any(r['process_pid'] != execution['process_pid'] for r in rows) or len({r['run_id'] for r in rows}) != 1
            or not np.array_equal(t, np.arange(begin, end+1))
            or rows[-1]['phase'] != 'solver_terminated_not_yet_validated' or rows[-1]['simulation_time_s'] != end):
        raise ValueError('Solver time evidence must come from the completed, observed process')
    walls = np.diff([r['wall_elapsed_s'] for r in samples])
    if len(walls) != 10 or not np.isfinite(walls).all() or min(walls) <= 0:
        raise ValueError('Nonpositive solver wall interval')
    timing = execution['vendor_wall_s']
    return dict(wall_for_each_simulated_second_s=walls.tolist(), first_half_s=float(sum(walls[:5])),
                second_half_s=float(sum(walls[5:])), MATLAB_sim_call_s=execution['sim_wall_s'],
                MATLAB_execute_s=timing['execute'], execute_share_of_sim_call=timing['execute']/execution['sim_wall_s'])


def main(a):
    reg = info(a.registration, a.registration_sha256)
    r, ctx, c1, source, _, _ = checked_inputs(reg)
    root = Path(r['fresh_output_root']).resolve()
    result_ref = info(root/'finite_bundle_warm_C3_result.json', a.result_sha256)
    z = record(result_ref)
    readback = record(z['cycle_readback'])
    e3ref = z['cycle_matlab']['execution']
    if (not same_record(z['registration'], reg) or not z['C3_scope_pass'] or not z['cycle_matlab']['completed']
            or not z['candidate_written'] or not same_record(readback['source'], e3ref)):
        raise ValueError('This paired readback requires the independently accepted C2 and C3')
    e2ref = source['execution']
    p2, p3 = (Path(q['path']) for q in (e2ref, e3ref))
    e3 = checked_run(a, r, c1, source, e3ref, ARM, WINDOW)
    x = ctx.x
    _, template, *_ = mechanism_context(ctx.old, x)
    _, _, _, shift, c2 = cycle_view(x, c1, template, source['e'], p2)
    _, raw3, _ = arm_packets(e3, p3.parent, *WINDOW, groups=NATIVE)
    c3 = local_cycle(x, common_rows(x, raw3), WINDOW[0], WINDOW[0], shift)
    result = dict(schema='ecc_sma_warm_inventory_and_solver_trajectory_v1', registration=reg, C3_result=result_ref,
                  periodicity_evaluated=False, new_simulation_calls=0, production_recovery_allowed=False,
                  balance_convention='Both faces positive into each inventory; right endpoint integration on native ticks.')
    for name, d, e, p, ref in (('C2', c2, source['e'], p2, e2ref), ('C3', c3, e3, p3, e3ref)):
        observer = info(p.with_name('solver_time.jsonl'))
        result[name] = dict(execution=ref, solver_observer=observer, inventory=stock_drift(d, x['design']['routes']),
                            timing=solver_timing(observer, e))
    t = result['C3']['timing']['MATLAB_sim_call_s']
    result['constant_wall_projection_at_C3_rate_to_C20_h'] = 17*t/3600
    result['constant_wall_projection_is_not_a_convergence_prediction'] = True
    write(a.output, result)
    print(json.dumps(info(a.output)))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    cli.add_argument('--result-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
