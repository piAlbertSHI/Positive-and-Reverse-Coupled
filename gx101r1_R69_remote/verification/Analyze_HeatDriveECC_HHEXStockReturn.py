"""Localize per-route mass drift on the admitted packet clock, without another simulation."""
import argparse
import json
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_HHEXWarmProgress import solver_timing, stage_mass
from Review_HeatDriveECC_SMARoutedColdProbe import MASS_ATOL_KG, read_trace
from Run_HeatDriveECC_HHEXBundleContinuation import CYCLE, OP, RESULT, checked_native, checked_terminal, source_context
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle
from Run_HeatDriveECC_SMARoutedWarmHandoff import arm_packets, info, record, verify_protected


EDGES = (0, .5, 1, 2, 3, 3.5, 5, 5.5, 6, 7, 8, 8.5, 10)
ACTIVE = {'shex': (0, 2), 'hhex_sma': (5, 7)}


def endpoint_mass_terms(m, volume, density, temp, pressure, rho_table):
    t0, t1 = temp[[0, -1]]
    p0, p1 = pressure[[0, -1]]
    r0, rT, rP, r1 = (float(rho_table((T, p))) for T, p in ((t0, p0), (t1, p0), (t0, p1), (t1, p1)))
    avg_v = float(volume[[0, -1]].mean())
    terms = dict(compliant_volume_kg=float(density[[0, -1]].mean()*(volume[-1]-volume[0])),
                 EOS_temperature_kg=avg_v*((rT-r0)+(r1-rP))/2,
                 EOS_pressure_kg=avg_v*((rP-r0)+(r1-rT))/2)
    measured = float(m[-1]-m[0])
    residual = measured-sum(terms.values())
    if abs(residual) > MASS_ATOL_KG:
        raise ValueError('Mass, compliant volume and registered density did not close')
    return dict(measured_cycle_delta_kg=measured, **terms, residual_kg=residual)


def route_balance(c, cycle):
    t = cycle['time']
    out = {}
    for route in c.x['design']['routes']:
        path, key = route['block_path'], route['tag']

        def trace(name, unit):
            return read_trace(cycle['native'], path, name, unit, t)

        m, v, rho = trace('stored_mass', 'kg'), trace('volume', 'm^3'), trace('rho_I', 'kg/m^3')
        p, T = trace('p_I', 'Pa'), trace('T_I', 'K')
        balance = stage_mass(t, EDGES, m, trace('mdot_A', 'kg/s'), trace('mdot_B', 'kg/s'))
        a, b = ACTIVE[key]
        loc = tuple(round(x*1000) for x in (a, b))
        early = float(m[loc[1]]-m[loc[0]])
        out[key] = dict(temperature_endpoints_K=T[[0, -1]].tolist(), pressure_endpoints_Pa=p[[0, -1]].tolist(),
                        mass_endpoints_kg=m[[0, -1]].tolist(), active_begin_2s_delta_kg=early,
                        active_begin_2s_window_s=[a, b], subwindow_signed_face_balances=balance,
                        endpoint_mass_partition=endpoint_mass_terms(m, v, rho, T, p, c.x['table']['rho']))
    return dict(routes=out, HHEX_minus_SHEX_pressure_at_endpoints_Pa=(
        np.array(out['hhex_sma']['pressure_endpoints_Pa'])-out['shex']['pressure_endpoints_Pa']).tolist())


def main(a):
    c = source_context(info(a.registration, a.registration_sha256))
    result = info(c.root/RESULT, a.result_sha256)
    z = record(result)
    p, q = (record(z[k]) for k in ('cycle_readback', 'terminal_decision'))
    folder = c.root/CYCLE
    run = z['cycle_matlab']
    if z['cycle_index'] != c.n or not z['candidate_written'] or not checked_terminal(run, z, p, q, c.reg, folder/OP, c.n):
        raise ValueError('Use only the live-admitted previous and new cycle')
    ex = run['execution']
    e = checked_native(c, ex, CYCLE, c.window)
    _, raw, _ = arm_packets(e, folder, *c.window, groups=NATIVE)
    current = local_cycle(c.x, common_rows(c.x, raw), c.window[0], c.window[0], c.shift)
    o = info(folder/'solver_time.jsonl')
    data = dict(schema='ecc_sma_hhex_stock_return_and_timing_v1', source_result=result, previous_execution=c.ex,
                execution=ex, block_clock_convention='Right-endpoint integration, both connecting faces positive inward.',
                local_subwindow_edges_s=list(EDGES), previous=route_balance(c, c.previous), current=route_balance(c, current),
                solver_observer=o, solver_timing=solver_timing(o, e), new_simulation_calls=0,
                mass_partition_is_kinematic_not_a_causal_identification=True,
                pressure_difference_is_not_a_prescribed_through_flow_gradient=True, periodic_gate_evaluated=False,
                production_recovery_allowed=False, Table4_eligible=False)
    verify_protected(c.x['protected'])
    write(a.output, data)
    print(json.dumps(info(a.output)))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    cli.add_argument('--result-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
