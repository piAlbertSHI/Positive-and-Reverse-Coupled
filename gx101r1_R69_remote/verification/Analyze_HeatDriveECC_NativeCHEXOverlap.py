"""Separate CHEX transport, storage and SE phase readiness on sealed native cycles."""
import argparse
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import engineering_pumps, exchanger_metrics, native_value, signal, storage
from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from Analyze_HeatDriveECC_HHEXStageSequencing import (
    MOTION_TOL_M_S, SE_FULL_BLOW_CAP_KG_S, isolated_net, sustained_index,
)
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import DRIVE, PISTON, check_producer, scalar
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import Chain, REPO
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, sha256, verify_protected


def at_port(table, mdot, temperature, pressure, u_inside):
    """Bound mdot*u_upwind + mdot*p/rho(T_mix,p), excluding thermal smoothing."""
    u, rho = (table[k] for k in ('u', 'rho'))
    t = u.grid[0]
    if np.any(np.diff(u.values, axis=0) <= 0) or np.any(np.diff(rho.values, axis=0) > 0):
        raise ValueError('Require monotone internal energy and nonincreasing density in temperature')
    u_port = u((temperature, pressure))
    columns = u((t[:, None], pressure[None, :]))
    if np.any((u_inside < columns[0]) | (u_inside > columns[-1]) | (pressure <= 0)):
        raise ValueError('Native pipe enthalpy bracket is outside the observed pressure/property domain')
    j = np.arange(mdot.size)
    i = np.clip(np.sum(u_inside >= columns, axis=0) - 1, 0, t.size-2)
    f = (u_inside-columns[i,j])/(columns[i+1,j]-columns[i,j])
    inside_equivalent = t[i] + f * (t[i+1]-t[i])
    # The installed port law mixes two internal energies before looking up density.
    w = np.stack([pressure/rho((x, pressure)) for x in
                  (np.minimum(temperature, inside_equivalent), np.maximum(temperature, inside_equivalent))])
    h = np.where(mdot >= 0, u_port, u_inside) + w
    return h, np.sort(mdot*h, axis=0)


def integrate(dt, values, mask=True):
    return float(dt @ np.where(mask, values, 0.))


def interval(dt, bounds, mask=True):
    return [integrate(dt, x, mask) for x in bounds]


def phase_overlap(clock, residual, limit, mdot, ideal, qualifying_inlet):
    """Time-coincident delivery; neither parcel provenance nor a changed-cycle prediction."""
    dt = np.diff(clock)
    k = sustained_index(residual[:-1], limit)
    ready = np.zeros_like(dt, dtype=bool) if k is None else np.arange(dt.size) >= k
    useful = ideal > 0
    mass = integrate(dt, mdot)
    if mass <= 0:
        raise ValueError('Need a positive measured forward dose for the chronology comparison')
    latest = clock[-1]-mass/SE_FULL_BLOW_CAP_KG_S
    return dict(sustained_readiness_absolute_s=None if k is None else float(clock[k]),
                signed_chronology_margin_s=None if k is None else float(latest-clock[k]),
                latest_possible_readiness_to_deliver_observed_forward_mass_s=float(latest),
                before_sustained_forward_mass_kg=integrate(dt, mdot, ~ready),
                after_sustained_forward_mass_kg=integrate(dt, mdot, ready),
                after_sustained_forward_mass_fraction=integrate(dt, mdot, ready)/mass,
                after_sustained_and_reference_inlet_mass_kg=integrate(dt, mdot, ready & qualifying_inlet),
                concurrent_ready_left_sample_forward_mass_kg=integrate(dt, mdot, residual[:-1] <= limit),
                remaining_mass_ceiling_kg=integrate(dt, SE_FULL_BLOW_CAP_KG_S, ready),
                after_sustained_forward_ideal_positive_thermal_headroom_J=integrate(dt, mdot*ideal, ready & useful),
                remaining_ideal_positive_J_at_registered_flow_ceiling_and_frozen_inlet=integrate(
                    dt, SE_FULL_BLOW_CAP_KG_S*ideal, ready & useful & (mdot > 0)))


def analyze(d, absolute, route, reference):
    t = d['time']; dt = np.diff(t)
    a, b = 8500, 10000
    validate_grid(t, 0, 10, .001)
    validate_grid(absolute, absolute[0], absolute[0]+10, .001)
    options = d['options']
    if not np.array_equal(options['schedule']['stage_end_s'], [3.5, 5, 8.5, 10]):
        raise ValueError('Require original native stage chronology')
    tag, = (row for row in d['contract']['hex_channel_records'] if row['tag'] == 'chex')
    path = tag['block_path']; parent = path.rsplit('/', 1)[0]
    fi, fo = (route[f'intended_{k}_face'] for k in ('inlet', 'outlet'))
    if route['pipe'] != path or {fi, fo} != {'A', 'B'}:
        raise ValueError('Retain the independently reviewed geometric CHEX face orientation')
    therm = wire_nets(d['thermal'])
    bath, link, heat_probe, fixed = (parent+'/'+s for s in (
        'ColdSinkMass', 'ColdSinkFluidLink', 'ColdSinkMassToPipeHeatFlowSensor', 'CHEXFixedReservoirTemperatureSource'))
    nets = [isolated_net(therm, *p) for p in ((bath+':M', fixed+':A'), (bath+':M', heat_probe+':A'),
            (heat_probe+':B', link+':A'), (link+':B', path+':H'))]
    if nets[0] != nets[1] or len({tuple(n) for n in nets}) != 3:
        raise ValueError('Lost the cold bath, sensor or pipe wall boundary')
    stock, = (r for r in storage(d) if r['path'] == path and r['kind'] == 'Pipe (TL)')
    v = lambda name, unit: native_value(d, path, name, unit)
    workspace = lambda name: signal(d, name)[:,0]
    table = d['tables'][d['assignment'][path]]
    m, phi, p, h, adv = {}, {}, {}, {}, {}
    for face in 'AB':
        m[face], phi[face] = (v(n+'_'+face, u) for n,u in (('mdot','kg/s'), ('Phi','W')))
        stem = 'cv_chex_'+face.lower()
        p[face] = workspace(stem+'_P_Pa')
        h[face], adv[face] = at_port(table, m[face], workspace(stem+'_T_K'), p[face], v('u_I','J/kg'))
    net = -phi['A']-phi['B']; no_smoothing = -(adv['A']+adv['B'])[::-1]
    wall = v('Q_H','W'); tc = native_value(d,bath,'T','K')
    probe = workspace('Qdot_cold_sink_mass_to_hx_pipe_W')
    if np.max(abs(m['A']+m['B'])) > 1e-11 or np.max(abs(tc-reference['fixed_cold_reservoir_K'])) > 1e-8:
        raise ValueError('Require balanced native pipe faces and the unchanged fixed cold bath')

    def cv(start, stop):
        rows, j = slice(start+1,stop+1), slice(start,stop)
        calc = lambda x: integrate(dt[j], x[rows])
        balance = ledger(t[start:stop+1],stock['M'][start:stop+1],stock['U'][start:stop+1],
                         stock['mdot'][start:stop+1],stock['power'][start:stop+1])
        if not balance['mass_closure_pass'] or not balance['energy_closure_pass']:
            raise ValueError('Measured CHEX native control volume did not close')
        bounds = interval(dt[j], no_smoothing[:,rows])
        combined = calc(net)
        return dict(absolute_s=absolute[[start,stop]].tolist(), native_closure=balance,
                    fixed_pipe_inventory_kg=float(stock['M'][start]),
                    flow_energy_and_smoothing_gain_J=combined, true_advective_gain_bounds_J=bounds,
                    smoothing_contribution_bounds_J=[combined-x for x in bounds[::-1]],
                    pipe_sensible_change_J=float(stock['U'][stop]-stock['U'][start]),
                    wall_heat_into_pipe_J=calc(wall), CHEX_wall_probe_J=calc(probe),
                    wall_vs_probe_max_abs_W=float(abs(wall[rows]-probe[rows]).max()),
                    hydraulic_work=engineering_pumps(d,float(t[start]),float(t[stop]),expected_count=1))

    s, ds = slice(a+1,b+1), dt[a:b]
    positive = np.maximum(m[fi][s], 0.)
    mass = integrate(ds, positive)
    settled = (t >= t[a]+route['settled_guard_s']) & (t < t[b])
    if mass <= 0 or not settled.any() or np.any(m[fi][settled] <= 0):
        raise ValueError('Require the independently observed settled direction and a forward dose')
    incoming = h[fi][:,s]; pin, pout = p[fi][s], p[fo][s]
    u, rho = (table[k] for k in ('u','rho'))
    lookup = lambda T, p: u((np.broadcast_to(T, p.shape),p)) + p/rho((np.broadcast_to(T,p.shape),p))
    h_bath = lookup(tc[s],pout)
    cap = reference['baseline_warm_cases']['4']['zero_force']
    h_limit = lookup(cap['CHEX_inlet_equivalent_upper_K'],pin)
    ideal = h_bath-incoming[::-1]
    phase = signal(d,'ECC_constitutive21_output')
    if phase.shape != (len(t),252) or not np.isfinite(phase).all():
        raise ValueError('Require complete 21+21 node constitutive trace')
    x = phase[:,63:84]; se = phase[:,105:126]; sma = phase[:,84:105]
    if x.min() < -1e-9 or x.max() > 1+1e-9:
        raise ValueError('Unbounded measured SE phase')
    limit = 1.-options['validation']['min_se_phase_swing']
    if limit != reference['phase_line']:
        raise ValueError('A different SE residual convention is not the registered screen')
    g = options['geometry']; force = se.mean(1)*g['S_r_m2']
    common_force_error = sma.mean(1)*g['S_a_m2']-force
    masses = np.array([float(convert(r['mask_parameters']['mass']['value'],r['mask_parameters']['mass']['unit'],'kg'))
        for r in sorted(d['contract']['storage_blocks'],key=lambda r:r['block_path'])
        if '/SE/Subsystem2/NodeMass_' in r['block_path']])
    if masses.shape != (21,) or not np.isclose(masses.sum(),options['equilibrium']['m_r_kg'],rtol=1e-12,atol=1e-15):
        raise ValueError('Use the 21 actual active solid masses, not a thermal-liquid mass proxy')
    piston = scalar(d,PISTON,'v','m/s'); speed = scalar(d,DRIVE,'v','m/s')
    if np.max(abs(speed-piston)) > MOTION_TOL_M_S:
        raise ValueError('Native shaft and piston velocities disagree')
    shaft = -scalar(d,DRIVE,'f','N')*speed
    motor = lambda step, power: dict(signed_J=integrate(step,power), positive_J=integrate(step,np.maximum(power,0)))
    wmean = lambda r: integrate(ds,positive*r)/mass
    ideal_duty = interval(ds,positive*ideal)
    ready = {k:phase_overlap(absolute[a:b+1],r,limit,positive,ideal[1],incoming[1]<=h_limit)
             for k,r in (('mean',x[a:b+1].mean(1)),('worst_node',x[a:b+1].max(1)))}
    return dict(CHEX_pipe=path, cold_thermal_nets=nets, inlet=fi, outlet=fo,
        cycle=cv(0,b), cold_blow=cv(a,b), SE_shaft_cycle=motor(dt,shaft[1:]),
        SE_shaft_cold_blow=motor(ds,shaft[s]),
        cold_blow_inlet_thermodynamics=dict(forward_mass_kg=mass,reverse_mass_kg=integrate(ds,np.maximum(-m[fi][s],0)),
            observed_peak_forward_mass_rate_kg_s=float(positive.max()),
            dose_over_fixed_pipe_inventory=mass/float(stock['M'][a]),
            mass_weighted_actual_inlet_pressure_Pa=wmean(pin),
            mass_weighted_actual_inlet_temperature_K=wmean(workspace('cv_chex_'+fi.lower()+'_T_K')[s]),
            mass_weighted_upwind_inlet_enthalpy_bounds_J_kg=[wmean(z) for z in incoming],
            forward_mass_meeting_reduced_reference_inlet_enthalpy_ceiling_kg=integrate(ds,positive,incoming[1]<=h_limit),
            ideal_at_fixed_bath_temperature_same_forward_mass_and_pressures_J=ideal_duty,
            positive_only_ideal_at_fixed_bath_temperature_J=interval(ds,positive*np.maximum(ideal,0))),
        force_and_phase=dict(mass_weighted_SE_common_stress_Pa=wmean(force[s]/g['S_r_m2']),
            common_force_balance_max_abs_N=float(abs(common_force_error[a:b+1]).max()),
            mass_weighted_SE_worst_node_residual=wmean(x[s].max(1)),
            forward_mass_with_negative_signed_SE_stress_kg=integrate(ds,positive,force[s]<0),
            SE_latent_heat_of_reverse_conversion_net_J=float((masses@(x[a]-x[b]))*options['material']['SE']['Delta_h_J_per_kg']),
            worst_node_phase_at_blow_start_and_last_preboundary=x[[a,b-1]].max(1).tolist(),
            phase_residual_reporting_line=limit,concurrent_delivery=ready))


def relative(row):
    return dict(row, path=str(REPO/row['path']))


def main(a):
    spec = verified(a.registration,a.registration_sha256)
    if spec['schema'] != 'ecc_native_chex_transport_overlap_inputs_v1':
        raise ValueError('Require the sealed native transport-overlap record')
    head = commit(); producer = info(Path(__file__))
    check_producer(Path(__file__).name,head,producer['sha256'])
    reference = record(relative(spec['conditional_reference']))
    e = record(relative(spec['phase_dose_registration']))['evidence']
    sources = {k:relative(e[k]) for k in ('registration','post_exit')}
    args = SimpleNamespace(**{k+s:(Path(v[j]) if j=='path' else v[j]) for k,v in sources.items()
                             for s,j in (('','path'),('_sha256','sha256'))})
    origin,_,protected,_,_,cases = observed_cases(args)
    protected = dict(protected)
    adm = record(relative(spec['C27_admission']))
    slow = record(adm['slow_inventory_review'])
    progress = record(slow['sealed_progress'])
    if (not adm['public_thermal_pass'] or not adm['native_mechanism_scope_pass'] or adm['table4_eligible']
            or adm['production_recovery_allowed'] or adm['complete_native_internal_periodicity_verified']
            or progress['latest_mechanism_passed_cycle'] != 27):
        raise ValueError('C27 must be the same sealed warmed transient, not a production point')
    base, ext = (relative(spec[k]) for k in ('C27_base','C27_extension'))
    chain = Chain(Path(base['path']),base['sha256'])
    chain.allow_extension(Path(ext['path']),ext['sha256'])
    r27 = slow['cycle_readback'][-1]
    if r27['cycle'] != 27 or r27['absolute_window_s'] != [260,270] or r27['review'] != progress['completed_reviews'][-1]:
        raise ValueError('C27 packet is not the admitted same-run terminal audit')
    review, execution, _, d = chain.read_passed(r27['review'],27)
    replay = exchanger_metrics(d,0.,10.,expected_routes=chain.routes)
    for key, saved in (('Eq9_fixed_downstream_port_lift_K','Eq9_K'),('Eq10_measured_pipe_flow_declared_cp_W','Eq10_W')):
        if not np.isclose(replay[key],r27[saved],rtol=0.,atol=1e-10):
            raise ValueError('C27 native sample replay differs from the sealed transient metric: '+key)
    verify_protected({**protected,**chain.protected})
    cases['native_C27'] = (d, np.arange(260000,270001)*.001)
    output = {name:analyze(data,clock,chain.routes['chex'],reference) for name,(data,clock) in cases.items()}
    sources = {k:relative(spec[k]) for k in ('conditional_reference','phase_dose_registration','C27_admission',
                                             'C27_base','C27_extension','frozen_C200_contract')}
    lib = spec['installed_TL_laws']
    verified_specs = [*sources.values(), *lib.values()]
    verify_protected({p['path']:p['sha256'] for p in verified_specs})
    write(a.output,dict(schema='ecc_native_chex_same_window_overlap_v1', producer=producer, analyzer_commit=head,
        registration=info(a.registration,a.registration_sha256), original_source=origin, sources=sources,
        C27_cycle_review=r27['review'], C27_execution=info(Path(review['execution_path']),review['execution_sha256']),
        C27_observation_packets=execution['packets'], installed_TL_laws=lib,
        C27_archived_transient_Eq9_K=r27['Eq9_K'], C27_archived_transient_Eq10_W=r27['Eq10_W'],
        C27_archived_native_inventory_rate_W=adm['observed_net_inventory_rate_W'], cycles=output,
        forward_ideal_scope='Algebraic ceiling at frozen inlet, face pressures and mass with ideal outlet at the bath. '
            'No finite UA, storage credit or outflow overshoot; not a bound after changing the state or plumbing.',
        chronology_scope='Readiness is from the last excursion on the pre-boundary rows; BE flow interval starts at a '
            'ready left endpoint. Simultaneous phase and transport does not establish parcel origin or predict delayed blowing.',
        chronology_delivery_ceiling_kg_s=SE_FULL_BLOW_CAP_KG_S,
        chronology_ceiling_scope='Optimistically apply the registered SE blow ceiling to the CHEX face without '
            'ramps or transit. Ideal positive energy uses only intervals with a measured forward inlet.',
        reference_scope='Reduced C4 inlet criterion is a comparison only, not the native mass, performance target, or gate.',
        new_physical_simulation_calls=0, current_scientific_gates_changed=False, periodic_gate_evaluated=False,
        production_recovery_allowed=False, Table4_eligible=False))
    print('NATIVE_CHEX_OVERLAP_SHA256='+sha256(a.output))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    main(cli.parse_args())
