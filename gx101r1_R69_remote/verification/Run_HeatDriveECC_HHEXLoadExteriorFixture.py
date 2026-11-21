"""Separate inlet enthalpy and the exterior wall on a matched native HHEX fixture."""
import argparse
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import numpy as np
from scipy.io import loadmat, savemat

from Analyze_HeatDriveECC_CoupledCVBalance import convert, native_value
from Analyze_HeatDriveECC_CoupledCVTrajectories import geometric_value
from Analyze_HeatDriveECC_HHEXStageSequencing import hhex_ports
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import peak, read_trace
from Run_HeatDriveECC_HHEXDownstreamC3 import (
    ARM, NATIVE, SEAM, WINDOW, checked_run, full_gate, reference_entry, registered_inputs,
)
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows, cycle_view
from Run_HeatDriveECC_HHEXOrderFixture import (
    LOAD_WALL, MODEL, RUNNER, STEPS, V2, actual_rows, arm_review, enthalpy_temperature, topology_checks,
)
from Run_HeatDriveECC_HHEXPipeWrapFixture import same_forcing
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    DT, REPO, arm_packets, info, matlab_string, record, same_record, verify_protected,
)


PHASE_TICKS = (0, 3500, 5000, 8500, 10000)
PERIODS = 3
FLOOR = .005
ARMS = [dict(name=name, cells=1, stock_upstream=False, load_case=load, ideal_exterior=direct)
        for name, load, direct in (('C3Wall', 'C3', False), ('C3Direct', 'C3', True),
                                   ('C2Wall', 'C2', False), ('C2Direct', 'C2', True))]
CHARGE = dict(cold_mass_kg=1e-10, cold_expanded_energy_J=1e-5, cold_active_stock_volume_m3=1e-12)


def program(t, q2, f2, q3, f3, bath, table, p, projection_limit):
    validate_grid(t, 0., 10., DT)
    if any(y.shape != t.shape or not np.isfinite(y).all() for y in (q2, f2, q3, f3, bath)):
        raise ValueError('Require finite inlet mass and energy and the C3 bath on both measured phases')
    forward = np.maximum(q3, 0.)
    valid = q3 >= FLOOR
    common = valid & (q2 >= FLOOR)
    if common.sum() < 2:
        raise ValueError('Missing shared directed mass/enthalpy support')
    source = f3[valid] / q3[valid]
    baseline = np.interp(t, t[valid], source)
    alternate = baseline.copy()
    alternate[common] = f2[common] / q2[common]
    loss = np.maximum(-q3, 0.) + np.where(valid, 0., forward)
    total = forward[1:].sum()
    if not 0 <= loss[1:].sum() <= projection_limit * total or total <= 0:
        raise ValueError('Unresolved or reversed samples exceed the registered mass projection')
    inlet_t = [enthalpy_temperature(table, h, np.full_like(h, p)) for h in (baseline, alternate)]
    stages = {}
    for stage, (a, b) in enumerate(zip(PHASE_TICKS, PHASE_TICKS[1:]), 1):
        sl = slice(a + 1, b + 1)
        mass = DT * forward[sl].sum()
        stages[str(stage)] = dict(command_mass_kg=float(mass),
            discarded_reverse_kg=float(DT * np.maximum(-q3[sl], 0.).sum()),
            below_enthalpy_floor_kg=float(DT * forward[sl][~valid[sl]].sum()),
            fraction_of_positive_mass_replaced=float(DT * forward[sl][common[sl]].sum() / mass) if mass else None,
            inlet_energy_reduction_on_imposed_flow_J=float(DT * (forward[sl] @ (baseline[sl] - alternate[sl]))))
    y = np.column_stack([forward, *inlet_t, bath])
    # Only the initial sample changes; every right-endpoint sample of each repetition is retained.
    y[0, :3] = (0., y[0, 1], y[0, 1])
    return dict(time_s=np.arange(PERIODS * PHASE_TICKS[-1] + 1) * DT,
                commands=np.vstack([y[:1], np.tile(y[1:], (PERIODS, 1))])), dict(
        stages=stages, pressure_Pa=p, native_C3_first_inlet_flow_kg_s=float(q3[0]),
        common_initial_flow_kg_s=0., common_initial_reservoir_temperature_K=float(y[0, 1]),
        projection_mass_fraction=float(loss[1:].sum() / total), enthalpy_floor_kg_s=FLOOR,
        command_columns=['C3_forward_flow_kg_s', 'C3_inlet_K', 'C2_on_C3_supported_inlet_K', 'C3_bath_K'],
        near_zero_enthalpy_rule='Interpolate C3 enthalpy over unsupported samples. Swap in C2 enthalpy only on shared support.',
        scope='Ideal flow source, same nominal reservoirs, one fixed finite V6 aperture, measured bath command; '
              'native C3 hydraulics and feedback are not imposed. The 0.5 ms step interpolates the same 1 ms commands.')


def load_sources(s, *, include_native=False):
    plan = dict(s['C3_registration'], path=str(REPO / s['C3_registration']['path']))
    a = SimpleNamespace(registration=Path(plan['path']), registration_sha256=plan['sha256'])
    c, x, c1, old, src = registered_inputs(a)
    run = record(s['C3_result'])
    r, q = (record(run[k]) for k in ('cycle_readback', 'terminal_decision'))
    ex = run['cycle_matlab']['execution']
    cause = record(s['C3_cause'])
    folder = Path(ex['path']).parent
    if (not same_record(run['registration'], plan) or not run['entry_pass'] or run['C3_scope_pass']
            or run['candidate_written'] or run['production_recovery_allowed'] or run['Table4_eligible']
            or run['cycle_matlab']['process_exit'] != 1 or not r['full_cycle_mechanism_evaluated']
            or r['C3_failed_cycle_checks'] != ['phase_swing_targets']
            or not full_gate(r['exact_warm_prefix'], r['exact_C2_terminal_entry'], True, True)
            or not same_record(r['source'], ex) or q['written'] or q['restart_eligible']
            or q['readback_sha256'] != run['cycle_readback']['sha256'] or list(folder.glob('QUARANTINE_*.mat'))
            or not same_record(cause['immutable_result'], s['C3_result'])
            or not same_record(cause['source_C3'], ex) or not same_record(cause['frozen_C2'], src['execution'])):
        raise ValueError('Require the sealed downstream C2 and the observed phase-rejected C3, never C3 state')
    e = checked_run(a, c, c1, src, ex, ARM, WINDOW)
    reference_entry(a, c, x, c1, src, e['entry_readback'])
    _, base, *_ = mechanism_context(old, x)
    _, _, _, template, d2 = cycle_view(x, c1, base, src['e'], Path(src['execution']['path']))
    _, full, _ = arm_packets(e, folder, *WINDOW, groups=NATIVE)
    d3 = local_cycle(x, common_rows(x, full), WINDOW[0], WINDOW[0], template)
    route, = (r for r in x['design']['routes'] if r['tag'] == 'hhex_sma')
    pipe = route['pipe_temperature_proxy_path']
    for z in (d2, d3):
        hhex_ports(z, route['block_path'], pipe, True)
    v = record(s['V6_readback'])
    b = record(s['V6_binding'])
    vreg, vex = record(v['registration']), record(v['execution'])
    if (not v['matched_fixture_physics_pass'] or vreg['schema'] != V2 or vreg['outlet_valve'] != s['outlet_valve']
            or not same_record(v['registration'], b['registration']) or not vex['collection_complete']
            or vex['binding_sha256'] != s['V6_binding']['sha256'] or vex['source_OP_loaded_or_saved']
            or b['source_pipe']['block_path'] != pipe or b['stock'] != route or not 0 < vex['V6_fixed_observed_opening'] <= 1):
        raise ValueError('Require the exact previously qualified HHEX/stock/finite-V6 hardware template')
    meta, = (m for m in d3['contract']['storage_blocks'] if m['block_path'] == pipe)
    if any(meta[k] != b['source_pipe'][k] for k in ('mask_parameters', 'model_modes')):
        raise ValueError('HHEX source geometry or thermal/hydraulic storage mode changed')
    keep = x['protected']
    keep.update({z['path']: z['sha256'] for z in (s['C3_result'], s['C3_cause'], run['cycle_readback'],
        run['terminal_decision'], run['cycle_diagnostics'], run['cycle_matlab']['logfile'], ex, *e['packets'].values(),
        s['V6_readback'], s['V6_binding'], v['execution'], b['registration'], *s['installed_laws'])})
    table = d3['tables'][d3['assignment'][pipe]]
    q2, f2, q3, f3 = (native_value(d, pipe, k, u) for d in (d2, d3) for k, u in (('mdot_A', 'kg/s'), ('Phi_A', 'W')))
    bath = native_value(d3, pipe.rsplit('/', 1)[0] + '/HotSinkMass', 'T', 'K')
    if not np.array_equal(d2['time'], d3['time']):
        raise ValueError('Unmatched native phases')
    raw, scope = program(d3['time'], q2, f2, q3, f3, bath, table, route['p0_Pa'], s['max_projection_mass_fraction'])
    native = cause['HHEX_for_each_cycle']
    target = cause['same_C2_return_cold_half_no_storage_credit']
    if target['target_return_specific_signed_energy_J_kg'] != native['C2']['3_and_4']['return_specific_signed_energy_J_kg']:
        raise ValueError('Wrong native cold-half comparison basis')
    data = dict(b, V6_template=s['V6_binding'], forcing_scope=scope, C3_evidence=s['C3_result'],
                C3_execution=ex, C2_execution=src['execution'])
    return (data, raw, keep, table, vex, x['design']['pressure_design']['original_pressure_box_Pa'],
            native, target, (d2, d3) if include_native else None)


def geometry(witness, meta, table):
    g = witness['C3Wall']
    if set(witness) != {z['name'] for z in ARMS} or any(z != g for z in witness.values()):
        raise ValueError('The fixtures do not share the exact native pipe and reference wall')
    for key, mask, unit in (('length_m', 'length', 'm'), ('bore_area_m2', 'area', 'm^2')):
        if g[key] != geometric_value(meta['mask_parameters'][mask], unit):
            raise ValueError('Wrong physically compiled HHEX geometry')
    mode = meta['model_modes']
    states = [float(convert(float(mode[k]), mode[k+'_unit'], unit)) for k, unit in (('T_nominal', 'K'), ('p_nominal', 'Pa'))]
    vol = g['length_m'] * g['bore_area_m2']
    mass = float(table['rho']([states])[0]) * vol
    G = g['outer_wall_area_m2'] * g['outer_wall_conductivity_W_mK'] / g['outer_wall_thickness_m']
    if not np.isfinite([mass, G]).all() or min(mass, G) <= 0:
        raise ValueError('Wrong pipe liquid mass or exterior law')
    return dict(g, pipe_liquid_volume_m3=vol, pipe_liquid_mass_kg=mass, native_exterior_conduction_W_K=G,
                native_wetted_area_m2=4 * g['bore_area_m2'] * g['length_m'] / g['hydraulic_diameter_m'])


def cold_budget(t, m, E, qi, qo, phi_i, phi_o, heat, start, stop, target):
    select = slice(start, stop + 1)
    mass = m[select]
    stored = E[select]
    z = t[select]
    fi, fo, ei, eo, w = (y[select] for y in (qi, qo, phi_i, phi_o, heat))
    close = ledger(z, mass, stored, fi + fo, ei + eo + w)
    integrate = lambda y: float(np.diff(z) @ y[1:])
    mi, mo = integrate(fi), -integrate(fo)
    ei, eo, reject = integrate(ei), -integrate(eo), -integrate(w)
    du = float(stored[-1] - stored[0])
    if min(mi, mo) <= 0:
        raise ValueError('Wrong signed cold-half liquid transport')
    return dict(window_s=[float(z[0]), float(z[-1])], mass_in_kg=mi, mass_return_kg=mo,
                net_inventory_mass_kg=float(mass[-1] - mass[0]), inlet_energy_J=ei, return_energy_J=eo,
                rejection_J=reject, pipe_plus_stock_net_energy_J=du, return_specific_signed_energy_J_kg=eo/mo,
                return_specific_no_net_energy_storage_credit_J_kg=(eo + du) / mo,
                excess_without_storage_credit_vs_observed_C2_J=eo + du - target * mo, closure=close)


def review_arm(arm, t, rows, b, g, table, box, cmd, target, *, imposed_bath=True):
    col = 1 if arm['load_case'] == 'C3' else 2
    r = arm_review(arm, t, rows, b['stock'], b['source_pipe'], table, box, cmd[:, [0, col, 3]], layout=[g])
    prefix = f"{MODEL}/{arm['name']}_"
    val = lambda n, k, unit: read_trace(rows, prefix+n, k, unit, t)
    pipe, stock = 'HHEX', 'Stock01'
    heat = val(pipe, 'Q_H', 'W')
    errors = {}
    if imposed_bath:
        errors.update(bath_command_K=peak(val('Bath', 'T', 'K') - cmd[:, 3]),
                      bath_to_pipe_conservation_W=peak(val('Bath', 'Q', 'W') + heat))
        r['checks'].update(bath_command_measured=errors['bath_command_K'] <= 1e-6,
                           bath_to_pipe_conservation=errors['bath_to_pipe_conservation_W'] <= 1e-8)
    if not arm['ideal_exterior']:
        drop = val('HeatLink', 'T', 'K')
        wall = val('HeatLink', 'Q', 'W')
        errors.update(wall_constitutive_W=peak(wall - drop * g['native_exterior_conduction_W_K']),
                      wall_to_pipe_conservation_W=peak(wall - heat))
        r['native_wall_max_abs_drop_K'] = peak(drop)
        r['checks']['original_wall_law_and_internal_heat_transfer'] = max(errors[k] for k in (
            'wall_constitutive_W', 'wall_to_pipe_conservation_W')) <= 1e-8
    r['thermal_boundary_errors'] = errors
    m = val(stock, 'stored_mass', 'kg') + g['pipe_liquid_mass_kg']
    E = val(stock, 'stored_energy', 'J') + g['pipe_liquid_mass_kg'] * val(pipe, 'u_I', 'J/kg')
    qin, qout = (val(p, 'mdot_A', 'kg/s') for p in (pipe, stock))
    hpin, hpout = (val(p, 'Phi_A', 'W') for p in (pipe, stock))
    d = round(10 / (t[1] - t[0]))
    for i, cycle in enumerate(r['cycles']):
        cycle['cold_half_budget'] = cold_budget(t, m, E, qin, qout, hpin, hpout, heat, i*d + d//2, (i+1)*d, target)
    r['checks']['cold_half_scoped_open_CV_closure'] = all(
        c['cold_half_budget']['closure'][k] for c in r['cycles'] for k in ('mass_closure_pass', 'energy_closure_pass'))
    return r


def comparison(history, native_gap):
    key = 'excess_without_storage_credit_vs_observed_C2_J'
    data = np.array([[[r['cold_half_budget'][key] for r in arm['cycles'][1:]] for arm in h['arms']] for h in history])
    if data.shape != (2, 4, 2) or not np.isfinite(data).all():
        raise ValueError('Require late periods 2 and 3 at each of the two numeric resolutions')
    delta = data[:, :1, :] - data[:, 1:, :]
    effects = {k: delta[:, i, :] for i, k in enumerate(('exterior_only', 'inlet_only', 'both'))}
    effects['interaction'] = effects['both'] - effects['inlet_only'] - effects['exterior_only']
    report = {}
    for k,y in effects.items():
        numerical = float(np.max(np.abs(y[0] - y[1])))
        report[k] = dict(improvement_J_by_step_and_late_period=y.tolist(), step_difference_scale_J=numerical,
                         favorable_in_both_steps_and_periods=bool(y.min() > numerical),
                         reaches_native_C3_gap_scale=bool(y.min() - numerical >= native_gap))
    resolution = np.max(np.abs(data[0] - data[1]), axis=1)
    return dict(arm_order=[z['name'] for z in ARMS], cold_half_excess_J_by_step_arm_and_late_period=data.tolist(),
                arm_excess_step_difference_scale_J=resolution.tolist(), contrasts=report,
                returns_at_or_below_C2_signed_specific_benchmark_without_net_energy_credit={
                    a['name']: bool(x.max() <= -r) for a,x,r in zip(ARMS, data.transpose(1,0,2), resolution, strict=True)},
                reference_native_C3_gap_scale_J=native_gap, native_gap_is_scale_not_closed_loop_prediction=True)


def audit(root, s, b, binding, e_ref, keep, table, old, box, native, target, log, code):
    e = record(e_ref)
    if (Path(e_ref['path']).resolve() != root/'fixture'/'execution.json' or not e['collection_complete']
            or e['simulation_calls'] != len(STEPS) or e['source_OP_loaded_or_saved'] or e['full_network_simulated']
            or e['production_recovery_allowed'] or e['Table4_eligible'] or e['binding_sha256'] != binding['sha256']
            or e['registration_sha256'] != b['registration']['sha256'] or e['arms'] != ARMS
            or not same_record(e['forcing'], b['forcing']) or e['V6_fixed_observed_opening'] != old['V6_fixed_observed_opening']
            or e['V6_source_command_sha256'] != b['source_valve_command_sha256']):
        raise ValueError('The native execution does not match the sealed four-arm contract')
    check_producer(RUNNER+'.m', e['execution_commit'], e['producer_sha256'])
    keep.update({j['path']: j['sha256'] for j in (binding, b['forcing'], e['fixture_model'], e['tl'], e['thermal'])})
    g = geometry(e['geometry'], b['source_pipe'], table)
    nets = topology_checks(e, s)
    raw = loadmat(b['forcing']['path'], simplify_cells=True, variable_names=['time_s', 'commands'])
    history = []
    for r, t, rows in actual_rows(e, stop_s=10 * PERIODS):
        cmd = np.column_stack([np.interp(t, raw['time_s'], p) for p in raw['commands'].T])
        h = target['target_return_specific_signed_energy_J_kg']
        arms = [review_arm(a, t, rows, b, g, table, box, cmd, h) for a in ARMS]
        spans = {k: max(a[k] for a in arms) - min(a[k] for a in arms) for k in CHARGE}
        history.append(dict(step_s=r['step_s'], sim_wall_s=r['sim_wall_s'], arms=arms,
                            initial_coordinate_spans=spans, equal_cold_charge_pass=all(spans[k] <= v for k,v in CHARGE.items())))
    passed = all(h['equal_cold_charge_pass'] and all(all(r['checks'].values()) for r in h['arms']) for h in history)
    reduced = comparison(history, target['additional_rejection_or_inlet_reduction_relative_to_actual_C3_J']) if passed else None
    verify_protected(keep)
    report = root/'independent_HHEX_load_exterior_readback.json'
    write(report, dict(schema='ecc_sma_hhex_load_exterior_readback_v1', binding=binding, execution=e_ref, log=log,
        matlab_exit=code, status='open_boundary_component_evidence' if passed else 'rejected_diagnostic',
        component_physics_pass=passed, geometry=g, topology=nets, forcing_scope=b['forcing_scope'],
        native_cold_half={k:v['3_and_4'] for k,v in native.items()}, benchmark=target, history=history, comparison=reduced,
        controlled_input_only='No source state imported. The direct case removes only the planar exterior link under the '
            'observed bath driver; native pipe, film, stock and finite V6 remain. The excess retains measured return mass '
            'and removes only net energy accumulation credit; it is not a prediction of SMA swing or periodic operation.',
        closed_loop_gate_evaluated=False, production_recovery_allowed=False, Table4_eligible=False))
    print('FINAL_JSON='+json.dumps(info(report) | dict(component_physics_pass=passed)))
    return 0 if passed else 2


def main(a):
    registration = info(a.registration, a.registration_sha256)
    s = record(registration)
    if ((s['schema'], s['period_s'], s['periods'], s['steps_s'], s['arms'], s['max_projection_mass_fraction']) !=
            (LOAD_WALL, 10, PERIODS, STEPS, ARMS, .001) or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Require the exact preregistered fixture scope')
    b, raw, keep, table, old, box, native, target, _ = load_sources(s)
    verify_protected(keep)
    if a.preflight:
        print(json.dumps(dict(forcing_scope=b['forcing_scope'], benchmark=target)))
        return 0
    root = Path(s['fresh_output_root']).resolve()
    if a.audit_only:
        binding = info(root/'binding.json')
        saved = record(binding)
        if not same_record(saved['registration'], registration) or any(saved[k] != v for k,v in b.items() if k not in ('forcing', 'registration')):
            raise ValueError('Existing run is not bound to these inputs')
        verify_protected({saved['forcing']['path']: saved['forcing']['sha256']})
        observed = loadmat(saved['forcing']['path'], simplify_cells=True, variable_names=['time_s', 'commands'])
        if not same_forcing(observed, raw):
            raise ValueError('Existing forcing is no longer byte-equivalent at the coordinate level')
        return audit(root, s, saved, binding, info(root/'fixture'/'execution.json', a.audit_only),
                     keep, table, old, box, native, target, info(root/'matlab_stdout.log'), 0)
    root.mkdir()
    forcing = root/'forcing.mat'
    with forcing.open('xb') as stream:
        savemat(stream, raw, do_compression=True)
    b.update(registration=registration, forcing=info(forcing))
    contract = root/'binding.json'
    write(contract, b)
    binding = info(contract)
    args = (REPO, a.registration, a.registration_sha256, binding['path'], binding['sha256'], root/'fixture')
    action = f"addpath({matlab_string(REPO/'verification')}); {RUNNER}({','.join(map(matlab_string,args))});"
    log = root/'matlab_stdout.log'
    with log.open('xb') as stream:
        code = subprocess.run([str(a.matlab), '-wait', '-batch', action], cwd=root, stdout=stream, stderr=subprocess.STDOUT).returncode
    terminal = [json.loads(q.split('=', 1)[1]) for q in log.read_text(encoding='utf-8', errors='replace').splitlines()
                if q.startswith('FINAL_JSON=')]
    if code or len(terminal) != 1 or not terminal[0]['collection_complete']:
        print('FAILED_EXECUTION='+json.dumps(dict(matlab_exit=code, log=info(log), terminal=terminal)))
        return 2
    ref = {k: terminal[0][k] for k in ('path', 'sha256')}
    return audit(root, s, b, binding, ref, keep, table, old, box, native, target, info(log), code)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration', type=Path, required=True)
    cli.add_argument('--registration-sha256', required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab', type=Path)
    mode.add_argument('--preflight', action='store_true')
    mode.add_argument('--audit-only', metavar='EXECUTION_SHA256')
    args = cli.parse_args()
    args.registration = args.registration.resolve(strict=True)
    if args.matlab:
        args.matlab = args.matlab.resolve(strict=True)
    raise SystemExit(main(args))
