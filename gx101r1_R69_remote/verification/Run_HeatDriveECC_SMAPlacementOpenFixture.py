"""Compare connector placement with native boundary forcing and emergent outlet flow."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Analyze_HeatDriveECC_HHEXStageSequencing import isolated_net
from Analyze_HeatDriveECC_SMAPumpInventoryShuttle import PUMP, PUMP_STOCKS, circuit
from Audit_HeatDriveECC_TLDomainInventory import literal_vector
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Probe_HeatDriveECC_SENativeSlowCycleMap import property_rows, scalar_mask, slx_parameters
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Run_HeatDriveECC_HHEXBundleContinuation import CYCLE, OP, RESULT, checked_native, checked_terminal, source_context
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle
from Run_HeatDriveECC_SMARoutedWarmHandoff import MODEL, REPO, arm_packets, info, record, same_record, sha256, verify_protected


SCHEMA = 'ecc_sma_placement_open_fixture'
SIDES = ('warm', 'cold')
FLOW_ORDER = (PUMP_STOCKS['pump_outlet'], PUMP_STOCKS['pump_inlet'])


def cuts(d, routes):
    """Resolve branch power from both real neighboring CVs, not from a valve label."""
    nets = wire_nets(d['tl'], **LIQUID_WIRE)
    root = MODEL+'/'
    b1, b3 = root+'SMA/HoldPipe_021', root+'SMA/HoldPipe_001'
    v1, v2 = root+'SMA_V1_SHEX_to_pump', root+'SMA_V2_HHEX_to_pump'
    v3, v4 = root+'SMA_V3_pump_to_heat_path', root+'SMA_V4_pump_to_cool_path'
    v5, v6 = root+'SMA_V5_SMA_to_SHEX', root+'SMA_V6_SMA_to_HHEX'
    sh, hh = routes['shex']['block_path'], routes['hhex_sma']['block_path']
    sp, hp = (routes[k]['pipe_temperature_proxy_path'] for k in ('shex', 'hhex_sma'))
    arms = ((b1, 'B', v3, v6, hh, 'A', v1, sh, 'B'),
            (b3, 'A', v4, v5, sp, 'B', v2, hp, 'A'))
    t = d['time']

    def face(path, port):
        return np.column_stack([native_value(d, path, key+'_'+port, unit) for key, unit in (('mdot','kg/s'),('Phi','W'))])

    feed, returns, bindings = [], [], []
    for idx, (bed, face_bed, valve, other, cv, face_cv, ret_v, ret_cv, ret_f) in enumerate(arms):
        sensor = root+f'FlowSensor_SMA_stage{1+2*idx}_route'
        a = isolated_net(nets, sensor+':B', valve+':A')
        b = isolated_net(nets, bed+':'+face_bed, valve+':B')
        if other+':A' not in b:
            raise ValueError('Opposite discharge branch is not wired to the measured bed face')
        c = isolated_net(nets, other+':B', cv+':'+face_cv)
        r = isolated_net(nets, ret_v+':A', ret_cv+':'+ret_f)
        feed.append(-face(bed, face_bed)-face(cv, face_cv))
        returns.append(face(ret_cv, ret_f))
        if np.max(abs(feed[-1][:, 0]+signal(d, f'mass_flow_sma_stage{1+2*idx}_route_kgps')[:, 0])) > 1e-11:
            raise ValueError('Resolved signed branch flow disagrees with the independent route meter')
        bindings.append(dict(route=SIDES[idx], feed_sensor_to_valve=a, bed_wire=b, opposite_valve_to_exchanger=c, return_wire=r))

    upstream, downstream = FLOW_ORDER
    exact_in, exact_out = face(upstream, 'B'), -face(downstream, 'A')
    joint_in, joint_out = -face(upstream, 'A'), face(downstream, 'B')
    source = np.column_stack((read_trace(d['sources'], PUMP, 'mdot_B', 'kg/s', t),
                              read_trace(d['sources'], PUMP, 'Phi_B', 'W', t)))
    errors = {k: np.max(abs(a-b), axis=0).tolist() for k, a, b in (
        ('feed_branches', sum(feed), exact_in), ('return_branches', sum(returns), exact_out),
        ('pump_B', source, joint_in), ('pump_A', joint_in, joint_out))}
    heat = max(np.max(abs(native_value(d, p, 'Q_H', 'W'))) for p in FLOW_ORDER)
    pump_power = np.max(abs(read_trace(d['sources'], PUMP, 'power', 'W', t)))
    p = np.column_stack([native_value(d, b, 'p_I', 'Pa') for b in FLOW_ORDER])
    p_src = np.column_stack([1e6*signal(d, f'pump_pressure_sma_port_{f}_MPa')[:, 0] for f in 'ba'])
    if (any(q > 1e-11 or f > 1e-8 for q, f in errors.values()) or heat > 1e-10 or pump_power > 1e-10
            or np.max(abs(p-p_src)) > 1e-5 or np.dot(source[1:, 0], np.diff(t)) <= 0):
        raise ValueError('Require the independently closed actual B-to-A unpowered pump and four cuts')
    th = np.column_stack([native_value(d, b, 'T_I', 'K') for b in FLOW_ORDER])
    m = np.column_stack([native_value(d, b, 'stored_mass', 'kg') for b in FLOW_ORDER])
    ext_t = np.column_stack((native_value(d, sh, 'T_I', 'K'), signal(d, 'cv_hhex_sma_a_T_K')[:, 0]))
    ext_p = np.column_stack((native_value(d, sh, 'p_I', 'Pa'), signal(d, 'cv_hhex_sma_a_P_Pa')[:, 0]))
    return dict(p=p, feed=np.stack(feed, axis=1), returns=np.stack(returns, axis=1), temperature=th, mass=m,
                exit_temp=ext_t, exit_pressure=ext_p), dict(branches=bindings, maximum_cut_residual_kg_s_and_W=errors,
                max_pressure_alias_error_Pa=float(np.max(abs(p-p_src))), physical_pump_direction='B to A',
                geometric_aliases_in_actual_order=list(FLOW_ORDER))


def cell_step(temp_grid, density, internal, pressure, volume, previous, feed, return_props, dt, G):
    """One rigid-stock backward Euler step; downstream mass and power are outputs."""
    m0, E0 = previous
    q_in, F_in = feed
    u_rev, h_rev = return_props

    def terms(T):
        rho = np.interp(T, temp_grid, density)
        u = np.interp(T, temp_grid, internal)
        m = volume*rho
        q = q_in-(m-m0)/dt
        h = u+pressure/rho if q >= 0 else h_rev
        power = q*h+G*(u-u_rev)
        return m, m*u, q, power

    def residual(T):
        _, E, _, power = terms(T)
        return E-E0-dt*(F_in-power)

    T = brentq(residual, temp_grid[0], temp_grid[-1], xtol=1e-12, rtol=1e-14)
    m, E, q, power = terms(T)
    return T, m, E, q, power


def stateful(b, table, volumes, initial, dt, G):
    factor = int(round(.001/dt))
    if factor not in (1, 2) or factor*dt != .001:
        raise ValueError('The same 1 ms signed command is held over one or two right-end steps')
    pick = np.r_[0, np.repeat(np.arange(1, len(b['p'])), factor)]
    p, feed, native_return = (b[k][pick] for k in ('p', 'feed', 'returns'))
    grid = table['u'].grid[0]
    u, rho = (property_rows(table[k], p.ravel()).reshape(len(p), 2, len(grid)) for k in ('u', 'rho'))
    exit_t, exit_p = b['exit_temp'][pick], b['exit_pressure'][pick]
    u_exit = table['u']((exit_t, exit_p))
    h_exit = u_exit + exit_p/table['rho']((exit_t, exit_p))
    positive = np.maximum(native_return[..., 0], 0)
    weights = np.empty_like(positive)
    guess = np.array([.5, .5])
    unresolved = np.zeros(len(weights), dtype=bool)
    for i, row in enumerate(positive):
        if row.sum() > 0:
            guess = row/row.sum()
        else:
            unresolved[i] = True
        weights[i] = guess

    # The optional private tubes are absent in the shared arm, never zero-volume states.
    side = (0, 0, 0, 1, 1, 1)
    T, m, E = [np.zeros((len(p), 6)) for _ in range(3)]
    to_route = np.zeros((len(p), 2, 2))
    for j, s in enumerate(side):
        T[0, j] = initial[s]
        m[0, j] = volumes[j]*np.interp(T[0, j], grid, rho[0, s])
        E[0, j] = m[0, j]*np.interp(T[0, j], grid, u[0, s])
    to_route[0] = native_return[0]  # Chart reference only; first sample is not integrated.
    max_energy_step = 0.
    max_mass_step = 0.
    for i in range(1, len(p)):
        def reverse(j):
            s = side[j]
            v = np.interp(T[i-1, j], grid, u[i, s])
            return np.array([v, v+p[i, s]/np.interp(T[i-1, j], grid, rho[i, s])])

        def advance(j, f, neighbor):
            nonlocal max_energy_step, max_mass_step
            if volumes[j] == 0:
                return f
            s = side[j]
            T[i, j], m[i, j], E[i, j], q, power = cell_step(grid, rho[i, s], u[i, s], p[i, s],
                volumes[j], (m[i-1, j], E[i-1, j]), f, neighbor, dt, G)
            max_energy_step = max(max_energy_step, abs(E[i, j]-E[i-1, j]-dt*(f[1]-power)))
            max_mass_step = max(max_mass_step, abs(m[i, j]-m[i-1, j]-dt*(f[0]-q)))
            return np.array([q, power])

        ext = np.column_stack((u_exit[i], h_exit[i]))
        mixed_private = advance(0, feed[i, 0], reverse(2))+advance(1, feed[i, 1], reverse(2))
        # The retained pressure source has no stored mass or supplied fluid power.
        after_pump = advance(2, mixed_private, reverse(3))
        receivers = np.stack((reverse(4), reverse(5))) if volumes[4] > 0 else ext
        supply = advance(3, after_pump, weights[i]@receivers)
        for j in range(2):
            to_route[i, j] = advance(4+j, weights[i, j]*supply, ext[j])

    flux = feed-to_route
    integrated = np.vstack((np.zeros(2), np.cumsum(dt*np.sum(flux[1:], axis=1), axis=0)))
    error = np.column_stack((m.sum(axis=1)-m[0].sum(), E.sum(axis=1)-E[0].sum()))-integrated
    return dict(T=T, m=m, E=E, to_routes=to_route, time=np.arange(len(p))*dt, feed=feed, dt=dt,
                numeric=dict(max_cell_energy_step_residual_J=max_energy_step, max_cell_mass_step_residual_kg=max_mass_step,
                    max_network_cumulative_mass_residual_kg=float(np.max(abs(error[:, 0]))),
                    max_network_cumulative_energy_residual_J=float(np.max(abs(error[:, 1]))),
                    pressure_range_Pa=[float(p.min()), float(p.max())],
                    unobserved_positive_return_share_transport_kg=float(dt*np.sum(abs(to_route[unresolved, :, 0])))))


def opening_result(replay, first, last):
    dt = replay['dt']
    i, j = int(round(first/dt)), int(round(last/dt))
    flows = replay['to_routes'][i+1:j+1]
    feed = replay['feed'][i+1:j+1]
    offsets = dt*np.sum(flows-feed, axis=0)
    return dict(window_s=[first, last], mass_kg_out_of_fixture_minus_in=offsets[:, 0].tolist(),
                enthalpy_J_out_of_fixture_minus_in=offsets[:, 1].tolist(),
                reverse_exit_mass_kg=(dt*np.maximum(-flows[:, :, 0], 0).sum(axis=0)).tolist(),
                positive_exit_mass_kg=(dt*np.maximum(flows[:, :, 0], 0).sum(axis=0)).tolist())


def drive_bound(c, z, source_model, reg):
    law = reg['installed_law_files']
    for p in law:
        if sha256(Path(p['path'])) != p['sha256']:
            raise ValueError('Changed installed chamber/pressure/convection source')
    materials = c.x['protected']
    materials.update({p['path']: p['sha256'] for p in law})
    s = slx_parameters(Path(source_model))
    x = s[z['fluid_settings_domain'].rsplit('/', 1)[-1]]
    tab = c.previous['tables'][z['fluid_settings_domain']]
    ts = tab['u'].grid[0]
    if x['table_dimensions'] != '1' or x['T_TLU_unit'] != 'K' or x['k_TLU_2_unit'] != 'mW/m/K' or not np.array_equal(ts,literal_vector(x['T_TLU'])):
        raise ValueError('Conductivity inputs differ from the compiled thermal liquid table')
    k = 1e-3*np.interp(293.15, ts, literal_vector(x['k_TLU_2']))
    cp = float(tab['cp']([[293.15, scalar_mask(x,'p_atm','Pa')]])[0])
    geom = reg['diameter_m']
    G = k/cp*np.pi*geom/4
    return tab, float(G)


def main(a):
    reg = info(a.registration, a.registration_sha256)
    s = record(reg)
    design = s['parent_design']
    d = record(info(REPO/design['repo_path'], design['sha256']))
    if (s['schema'] != SCHEMA+'_registration_v1' or s['step_s'] != [.001, .0005] or s['shared_fraction'] != .5
            or s['diameter_m'] != d['same_contract']['modeled_connector_inner_diameter_m']
            or s['production_recovery_allowed'] or s['Table4_eligible']):
        raise ValueError('Require the registered bounded open placement comparison')
    r = s['C5_registration']
    c = source_context(info(REPO/r['repo_path'], r['sha256']))
    rr = d['accepted_anchor']; z = record(rr)
    if c.n != 5 or not same_record(rr, info(c.root/RESULT, rr['sha256'])) or not same_record(c.reg, z['registration']):
        raise ValueError('Require the exact accepted C5 and C4 forcing')
    run = z['cycle_matlab']
    folder = c.root/CYCLE
    p, q = (record(z[k]) for k in ('cycle_readback','terminal_decision'))
    if not z['candidate_written'] or not checked_terminal(run, z, p, q, c.reg, folder/OP, c.n):
        raise ValueError('Rejected or unmatched trajectory cannot supply the forcing')
    ex = run['execution']; e = checked_native(c, ex, CYCLE, c.window)
    _, raw, _ = arm_packets(e, folder, *c.window, groups=NATIVE)
    new = local_cycle(c.x, common_rows(c.x, raw), c.window[0], c.window[0], c.shift)
    geometry = circuit(c, new)
    tab, G = drive_bound(c, geometry, e['model_path'], s)
    ref_volume, = set(geometry['pump_manifold_volumes_m3'].values())
    if 2*ref_volume != d['same_contract']['modeled_total_connector_volume_m3']:
        raise ValueError('Total volume changed from the sealed real pair')
    vols = dict(shared=ref_volume*np.array([0, 0, 1, 1, 0, 0]),
                split=ref_volume*np.array([.25, .25, .5, .5, .25, .25]))
    routes = {r['tag']: r for r in c.x['design']['routes']}
    b4, cuts4 = cuts(c.previous, routes)
    b5, cuts5 = cuts(new, routes)
    if any(not np.array_equal(b4[k][-1], b5[k][0]) for k in b4):
        raise ValueError('The two driving records do not join at their independently observed 40 s endpoint')
    b = {k: np.concatenate((b4[k], b5[k][1:]), axis=0) for k in b4}
    cap = s['reference_acceptance']
    box = d['same_contract']['nominal_branch_pressure_bounds_Pa']
    for b0 in (b4,b5):
        if b0['p'].min() < box[0] or b0['p'].max() > box[1]:
            raise ValueError('Inherited pressure reference outside the original box')
    protected = c.x['protected']
    refs = (reg, rr, info(REPO/design['repo_path'], design['sha256']),
            d['native_replay_evidence'] | dict(path=str(REPO/d['native_replay_evidence']['repo_path'])),
            ex, z['cycle_readback'], z['terminal_decision'], *e['packets'].values())
    protected.update({r['path']: r['sha256'] for r in refs})
    verify_protected(protected)
    root = Path(s['fresh_output_root']).resolve()
    root.mkdir(exist_ok=False)
    ref = stateful(b5, tab, vols['shared'], b5['temperature'][0], .001, 0.)
    ref_windows = []
    for i,j in ((0,5000),(5000,10000)):
        dm = (ref['m'][j, 2:4]-ref['m'][i, 2:4])-(b5['mass'][j]-b5['mass'][i])
        ref_windows.append(dict(absolute_native_s=[40+i/1000,40+j/1000], mass_swing_error_kg=dm.tolist()))
    exact_net=.001*np.sum(b5['returns'][1:]-b5['feed'][1:],axis=0)
    replay_net=np.array(opening_result(ref, 0, 10)['mass_kg_out_of_fixture_minus_in'])
    temp_err=float(np.max(abs(ref['T'][:,2:4]-b5['temperature'])))
    ref_ok = bool(temp_err <= cap['max_temperature_error_K']
        and np.max(abs(replay_net-exact_net[:, 0])) <= cap['max_branch_net_mass_error_kg']
        and all(max(abs(x) for x in w['mass_swing_error_kg']) <= cap['max_each_half_each_chamber_mass_error_kg'] for w in ref_windows)
        and ref['numeric']['max_network_cumulative_mass_residual_kg'] <= 1e-14
        and ref['numeric']['max_network_cumulative_energy_residual_J'] <= 1e-7)
    summary=dict(schema=SCHEMA+'_result_v1', registration=reg, execution_commit=commit(), source_C5=rr,
        verified_cuts=dict(C4=cuts4,C5=cuts5), reference_pass=ref_ok, baseline_C5_temperature_max_error_K=temp_err,
        baseline_C5_half_mass_swing_error=ref_windows, baseline_C5_native_exit_minus_feed_by_route_kg=exact_net[:,0].tolist(),
        baseline_C5_reconstructed_exit_minus_feed_by_route_kg=replay_net.tolist(), baseline_numeric=ref['numeric'],
        arms={}, directional_effect_resolved=False, production_recovery_allowed=False, Table4_eligible=False,
        native_hydraulics_of_new_geometry_validated=False, shared_B_to_A_pressure_source_has_zero_fluid_power=True)
    if ref_ok:
        # Independent local cold start, per-side temperature from the original cold coordinates only.
        cold=np.array([read_trace(c.c1['data'], x, 'T_I','K', c.c1['data'][x,'T_I']['time_s'])[0] for x in FLOW_ORDER])
        raw_out={}
        for name, vol in vols.items():
            for tag, dt, g in (('1ms',.001,0.), ('0p5ms',.0005,0.), ('1ms_conduction',.001,G)):
                k=f'{name}_{tag}'
                y=stateful(b, tab, vol, cold, dt, g)
                summary['arms'][k]=dict(initial_temperature_K=cold.tolist(), common_branch_volumes_m3=vol.tolist(),
                    initial_mass_kg=float(y['m'][0].sum()), initial_energy_J=float(y['E'][0].sum()),
                    forcing_right_endpoint_step_s=dt, effective_outgoing_thermal_conductance_kg_s=g,
                    **opening_result(y,10,20), numeric=y['numeric'])
                for key in ('time','m','E','T','to_routes'):
                    raw_out[f'{k}_{key}']=y[key]
        rows=summary['arms']
        a0=rows['shared_1ms']
        matched=all(abs(v['initial_mass_kg']-a0['initial_mass_kg'])<=1e-15
                    and abs(v['initial_energy_J']-a0['initial_energy_J'])<=1e-10 for v in rows.values())
        metric=lambda k: np.abs(rows[k]['mass_kg_out_of_fixture_minus_in'])
        effect=metric('shared_1ms')-metric('split_1ms')
        resolution=sum(abs(metric(f'{arm}_1ms')-metric(f'{arm}_{mode}')) for arm in vols for mode in ('0p5ms','1ms_conduction'))
        resolution+=cap['max_branch_net_mass_error_kg']
        ledgers=all(v['numeric']['max_network_cumulative_mass_residual_kg']<=1e-14
                    and v['numeric']['max_network_cumulative_energy_residual_J']<=1e-7 for v in rows.values())
        throughput = np.array(a0['positive_exit_mass_kg'])
        transport = all(np.all(np.array(v['reverse_exit_mass_kg']) <= cap['max_reverse_exit_mass_per_route_kg'])
                        and np.all(abs(np.array(v['positive_exit_mass_kg'])/throughput-1.) <= 0.005)
                        for v in rows.values())
        summary.update(directional_effect_resolved=bool(matched and ledgers and transport and np.all(effect>resolution)),
                       matched_extensive_cold_charges=matched, conservative_fixture_ledgers_closed=ledgers,
                       inherited_boundary_trajectory_transport_check=transport,
                       absolute_route_mass_offset_reduction_kg=effect.tolist(),
                       numerical_and_convection_comparator_envelope_kg=resolution.tolist(),
                       effective_conductance_sensitivity_bound_kg_s=G)
        traces=root/'open_fixture_trace.npz'
        with traces.open('xb') as f:
            np.savez_compressed(f,**raw_out)
        summary['trace']=info(traces)
    verify_protected(protected)
    out=root/'open_fixture_result.json'
    write(out,summary)
    print('FINAL_JSON='+json.dumps(info(out)|{k:summary[k] for k in ('reference_pass','directional_effect_resolved')}))
    return 0 if summary['directional_effect_resolved'] else 2


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    raise SystemExit(main(cli.parse_args()))
