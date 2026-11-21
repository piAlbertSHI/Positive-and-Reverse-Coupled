"""Trace the SMA routed-stock exchange through the shared pump volumes on admitted native ticks."""
import argparse
import json
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_HHEXStockReturn import endpoint_mass_terms
from Analyze_HeatDriveECC_HHEXWarmProgress import stage_mass
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE
from Review_HeatDriveECC_SMARoutedColdProbe import MASS_ATOL_KG, read_trace
from Run_HeatDriveECC_HHEXBundleContinuation import CYCLE, OP, RESULT, checked_native, checked_terminal, source_context
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle
from Run_HeatDriveECC_SMARoutedWarmHandoff import MODEL, arm_packets, info, record, verify_protected


PUMP = MODEL+'/SMA Pressure Source (TL)'
PUMP_STOCKS = {k: MODEL+f'/SMA_Pump{name}ConnectingPipeVolume' for k, name in
               (('pump_inlet', 'Inlet'), ('pump_outlet', 'Outlet'))}
EDGES = (0, .5, 1, 2, 3.5, 5, 5.5, 6, 7, 8.5, 10)
WINDOWS = {'hot_open_2s': (0, 2000), 'hot_half': (0, 5000), 'cold_open_2s': (5000, 7000),
           'cold_half': (5000, 10000), 'cycle': (0, 10000)}


def circuit(context, d):
    nets = wire_nets(d['tl'], **LIQUID_WIRE)
    root = MODEL+'/'
    inlet, outlet = PUMP_STOCKS.values()
    sensor = root+'FlowSensor_SMA_stage13_loop'
    v1, v2 = (root+n for n in ('SMA_V1_SHEX_to_pump', 'SMA_V2_HHEX_to_pump'))
    elements = ((inlet+':A', v1+':B', v2+':B'), (inlet+':B', PUMP+':A'), (PUMP+':B', sensor+':A'),
                (sensor+':B', outlet+':A'), (outlet+':B', root+'FlowSensor_SMA_stage1_route:A',
                                             root+'FlowSensor_SMA_stage3_route:A'))
    actual = []
    for labels in elements:
        hit, = (n for n in nets if set(labels) <= set(n))
        actual.append(hit)
    blocks = {b['block_path']: b['source_file'] for b in d['tl']['blocks']}
    if (blocks[sensor] != 'foundation.thermal_liquid.sensors.flow_sensor'
            or blocks[PUMP] != 'foundation.thermal_liquid.sources.pressure_source'
            or any(blocks[p] != 'ecc_inventory_endpoint.conservative_chamber' for p in PUMP_STOCKS.values())):
        raise ValueError('Unexpected pump-side block law')
    paths = PUMP_STOCKS | {r['tag']: r['block_path'] for r in context.x['design']['routes']}
    cv = d['contract']
    if len(paths) != 4 or set(paths.values()) != set(cv['endpoint_chamber_paths']) or cv['endpoint_buffer_paths']:
        raise ValueError('Expected exactly the four variable SMA stocks without a common buffer')
    domain, = {d['assignment'][p] for p in paths.values()}
    rows = {r['block_path']: r for r in cv['storage_blocks'] if d['assignment'].get(r['block_path']) == domain}
    pipes = [r for path, r in rows.items() if path not in paths.values()]
    if (len(pipes) != 23 or len(rows) != 27 or any(r['mask_type'] != 'Pipe (TL)'
            or r['model_modes']['dynamic_compressibility'] != 'false' for r in pipes)):
        raise ValueError('Incomplete fixed nominal-mass pipe inventory')
    geometry = {k: rows[p]['mask_parameters']['volume'] for k, p in PUMP_STOCKS.items()}
    if any(r['unit'] != 'm^3' or r['value'] <= 0 or r['expression'] != 'sma_pump_manifold_volume_m3' for r in geometry.values()):
        raise ValueError('Require two fixed compiled manifold volumes')
    return dict(paths=paths, common_pump_wire_nets=actual, fixed_mass_pipe_count=len(pipes),
                pump_manifold_volumes_m3={k: r['value'] for k, r in geometry.items()},
                fluid_settings_domain=domain)


def pressure_box_separation(density, temperatures, volumes, box):
    """Can an unchanged total pump mass fit both recorded half-cycle temperature endpoints?"""
    grid_t, grid_p = density.grid
    lo, hi = box
    if (temperatures.shape != (2, len(volumes)) or not np.isfinite(temperatures).all()
            or not np.isfinite(volumes).all() or np.any(volumes <= 0) or not grid_p[0] <= lo < hi <= grid_p[-1]
            or temperatures.min() < grid_t[0] or temperatures.max() > grid_t[-1]
            or np.any(np.diff(density.values, axis=1) <= 0)):
        raise ValueError('Cannot establish pressure-box bounds from this EOS or these states')
    low = density((temperatures, np.full_like(temperatures, lo)))@volumes
    high = density((temperatures, np.full_like(temperatures, hi)))@volumes
    return dict(temperature_rows_before_and_after_hot_K=temperatures.tolist(),
                independent_pressure_box_Pa=list(box), allowed_total_mass_min_kg=low.tolist(),
                allowed_total_mass_max_kg=high.tolist(),
                cold_minimum_minus_hot_maximum_kg=float(low[0]-high[1]),
                positive_gap_excludes_constant_mass_at_these_measured_temperatures=bool(low[0] > high[1]))


def measured(d, topology, box):
    t = d['time']
    rho = d['tables'][topology['fluid_settings_domain']]['rho']
    protected_volumes = topology['pump_manifold_volumes_m3']
    stock, mass, flux, temperatures, pressure = {}, {}, {}, {}, {}
    for name, path in topology['paths'].items():
        def read(k, unit):
            return read_trace(d['native'], path, k, unit, t)

        m, T, P = read('stored_mass', 'kg'), read('T_I', 'K'), read('p_I', 'Pa')
        a, b = (read('mdot_'+f, 'kg/s') for f in 'AB')
        if name in protected_volumes:
            v = np.full_like(t, protected_volumes[name])
            r = m/v  # Reconstruct density from the compiled constant volume, then check the EOS.
        else:
            v, r = read('volume', 'm^3'), read('rho_I', 'kg/m^3')
        eos_error = float(np.max(abs(rho((T, P))*v-m)))
        if eos_error > MASS_ATOL_KG:
            raise ValueError('The installed EOS does not reconstruct observed inventory')
        mass[name], flux[name], temperatures[name], pressure[name] = m, a+b, T, P
        parts = {}
        for label, (i, j) in WINDOWS.items():
            s = [i, j]
            parts[label] = dict(pressure_Pa=P[s].tolist(), temperature_K=T[s].tolist(),
                                **endpoint_mass_terms(m[s], v[s], r[s], T[s], P[s], rho))
        stock[name] = dict(max_EOS_mass_disagreement_kg=eos_error,
                           native_subwindow_ports=stage_mass(t, EDGES, m, a, b), windows=parts)

    mass_residual = float(np.max(abs(sum(mass.values())-sum(m[0] for m in mass.values()))))
    face_residual = float(np.max(abs(sum(flux.values()))))
    if mass_residual > MASS_ATOL_KG or face_residual > 1e-11:
        raise ValueError('Four-stock mass identity fails; do not assign a hidden donor')
    pairing = {}
    for label, tag, idle in (('hot_open_2s', 'shex', 'hhex_sma'), ('hot_half', 'shex', 'hhex_sma'),
                             ('cold_open_2s', 'hhex_sma', 'shex'), ('cold_half', 'hhex_sma', 'shex')):
        q = {k: v['windows'][label] for k, v in stock.items()}
        pumps = [q[k] for k in PUMP_STOCKS]
        total = sum(x['measured_cycle_delta_kg'] for x in pumps)
        pairing[label] = dict(active_routed_stock=tag, inactive_routed_stock=idle,
            active_stock_delta_kg=q[tag]['measured_cycle_delta_kg'], inactive_stock_delta_kg=q[idle]['measured_cycle_delta_kg'],
            common_pump_stock_delta_kg=total, common_pump_temperature_term_kg=sum(x['EOS_temperature_kg'] for x in pumps),
            common_pump_pressure_term_kg=sum(x['EOS_pressure_kg'] for x in pumps),
            assigned_remainder_if_shared_mass_exchange_is_removed_kg=q[tag]['measured_cycle_delta_kg']+total)
    cross = (pressure['hhex_sma']-pressure['shex'])[[0, -1]]
    T = np.column_stack([temperatures[k][[0, 5000]] for k in PUMP_STOCKS])
    v = np.array([protected_volumes[k] for k in PUMP_STOCKS])
    bounds = pressure_box_separation(rho, T, v, box)
    # A bookkeeping screen with frozen inactive-stock transfers, not a new plant trajectory.
    remaining_shex = (pairing['hot_half']['assigned_remainder_if_shared_mass_exchange_is_removed_kg']
                      + pairing['cold_half']['inactive_stock_delta_kg'])
    return dict(stock=stock, paired_window_mass=pairing, max_four_stock_mass_change_kg=mass_residual,
                max_four_stock_net_rate_kg_s=face_residual, HHEX_minus_SHEX_pressure_endpoints_Pa=cross.tolist(),
                pressure_only_frozen_temperature_screen=bounds,
                frozen_inactive_exchange_screen_remaining_cycle_shex_and_hhex_kg=[remaining_shex, -remaining_shex])


def main(a):
    c = source_context(info(a.registration, a.registration_sha256))
    result = info(c.root/RESULT, a.result_sha256)
    z = record(result)
    p, q = (record(z[k]) for k in ('cycle_readback', 'terminal_decision'))
    folder = c.root/CYCLE
    run = z['cycle_matlab']
    if z['cycle_index'] != c.n or not z['candidate_written'] or not checked_terminal(run, z, p, q, c.reg, folder/OP, c.n):
        raise ValueError('Require an accepted native point and its same-model predecessor')
    ex = run['execution']
    e = checked_native(c, ex, CYCLE, c.window)
    _, raw, _ = arm_packets(e, folder, *c.window, groups=NATIVE)
    now = local_cycle(c.x, common_rows(c.x, raw), c.window[0], c.window[0], c.shift)
    topology = circuit(c, now)
    box = c.x['design']['pressure_design']['original_pressure_box_Pa']
    a1, a2 = (measured(d, topology, box) for d in (c.previous, now))
    verify_protected(c.x['protected'])
    write(a.output, dict(schema='ecc_sma_shared_pump_inventory_shuttle_v1', source_result=result,
                         execution=ex, previous_execution=c.ex, topology=topology,
                         native_local_subwindow_edges_s=list(EDGES), previous=a1, current=a2,
                         pressure_screen_is_conditional_on_measured_thermal_stroke=True,
                         removal_bookkeeping_is_not_a_counterfactual_plant_solution=True,
                         new_simulation_calls=0, periodic_gate_evaluated=False, production_recovery_allowed=False,
                         Table4_eligible=False))
    print(json.dumps(info(a.output)))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    cli.add_argument('--result-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
