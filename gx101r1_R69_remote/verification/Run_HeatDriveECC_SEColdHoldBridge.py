"""Counterpose a passive SE heat bridge and an unchanged equal-dose cold start."""
import argparse
import copy
import math
from pathlib import Path
from types import SimpleNamespace
import time
import traceback

import numpy as np

from HeatDriveECC_ProgrammedReservoir import CompiledCaloric
from Reference_HeatDriveECC_CompensatedBS3 import compensated_add
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_PhaseDoseReference import DT, Evolution, boundary, comparable, qualify
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, verify_protected


PAIRS = tuple((i, 20-i) for i in range(6))
RESOLUTIONS = {'clocked_control': [1, 2], 'clocked_bridge': [1, 2], 'live_bridge': [2, 4]}
METRICS = ('outlet_lift_K_s', 'nominal_cp_stream_J', 'advective_enthalpy_J', 'cold_bus_to_glycol_J',
           'bridge_absolute_transfer_J', 'bridge_entropy_J_K')
WEIGHTS = np.array([2./9., 1./3., 4./9.])
TRACE_COLUMNS = ('time_s', 'cycle', 'stage', 'SE_xM_mean', 'SE_xM_min', 'SE_xM_max',
                 'chamber_A_mass_change_kg', 'chamber_B_mass_change_kg', 'flow_kg_s', 'dose_m3',
                 'last_six_SE_min_K', 'last_six_SE_max_xM', 'cold_reservoir_cumulative_J',
                 'cold_glycol_enthalpy_J', 'bridge_cumulative_transfer_J')


class PassiveBridge:
    def __init__(self, size, pairs, capacity, retention, hold_s):
        indices = np.asarray(pairs)
        if (indices.ndim != 2 or indices.shape[1] != 2 or indices.dtype.kind not in 'iu'
                or indices.min() < 0 or indices.max() >= size or len(np.unique(indices)) != indices.size
                or not capacity > 0. or not 0. < retention < 1. or not hold_s > 0.):
            raise ValueError('Require disjoint passive heat links and a finite positive design time')
        self.ends = indices.T
        self.capacity = capacity
        # Two equal capacities with no other flux obey deltaT/deltaT0 = exp(-2 G t/C).
        self.G = -capacity * math.log(retention) / (2 * hold_s)

    def exchange(self, solid_energy, solid_rate):
        a, b = self.ends
        ta, tb = 303.15+solid_energy[self.ends]/self.capacity
        q = self.G*(ta-tb)
        solid_rate[a] -= q
        solid_rate[b] += q
        return float(abs(q).sum()), float(np.dot(q, 1./tb-1./ta))


def cold_ledger(q, reaction, cold_inventory, sensor, leak):
    wall_enthalpy_error = q[3]-q[2]-cold_inventory
    source_wall_error = q[3]-reaction-sensor-leak
    if max(abs(wall_enthalpy_error), abs(source_wall_error)) > 1e-8:
        raise ValueError('Independent signed CHEX enthalpy and reservoir balances did not close')
    return dict(external_reservoir_heat_into_machine_J=reaction, cold_glycol_inventory_delta_J=cold_inventory,
                cold_load_sensor_into_cold_bus_J=sensor, ambient_leak_into_cold_bus_J=leak,
                cold_bus_to_glycol_J=float(q[3]), cold_blow_advective_enthalpy_gain_J=float(q[2]),
                wall_minus_advective_minus_inventory_J=float(wall_enthalpy_error),
                wall_minus_reservoir_sensor_leak_J=float(source_wall_error))


class MeteredKernel:
    """Use the qualified physical RHS and meter the same three stages of each RK step."""
    def __init__(self, base, model, subdivisions, cp, bridge):
        self.base, self.params = base, base.params
        self.bridge, self.cp = bridge, cp
        self.fluid = model.fluids['SE']
        h, c, r = (model.slices[k] for k in ('hhex_r', 'chex', 'bed_r'))
        self.solid = model.slices['solid_r']
        self.enthalpy_indices = [h.start, c.start, r.stop-1]
        self.masses = np.array([model.masses[k] for k in ('hhex_r', 'chex', 'bed_r')])
        self.tc = model.c['cold_reservoir_K']
        self.cold_UA = model.components['chex']['UA_W_K']
        self.rates = np.empty((subdivisions, 3, len(METRICS)))
        self.count = 0

    def evaluate(self, y, stage, rate):
        d = self.base.evaluate(y, stage, rate)
        transfer, entropy = 0., 0.
        if stage == 3 and self.bridge is not None:
            transfer, entropy = self.bridge.exchange(y[self.solid], d[self.solid])
        h = y[self.enthalpy_indices]/self.masses
        hot, cold, bed = self.fluid.temperature(h)
        mass = self.params.flow[1] if stage == 4 else 0.
        self.rates[self.count//3, self.count%3] = (hot-cold, mass*self.cp*(cold-bed), mass*(h[1]-h[2]),
            self.cold_UA*(self.tc-cold), transfer, entropy)
        self.count += 1
        return d


class MeteredEvolution(Evolution):
    def __init__(self, model, k, subdivisions, threshold, protocol):
        super().__init__(model, k, subdivisions, threshold, protocol)
        self.q = np.zeros(len(METRICS))
        self.q_remainder = np.zeros_like(self.q)
        self.cold_scalar = model.slices['cold_reservoir_heat'].start
        self.cold_energy = model.slices['chex'].start
        self.sensor = model.slices['ledgers'].start+7
        c = model.c
        self.leak_W = c['chex_leak_UA_W_K']*(c['ambient_K']-c['cold_reservoir_K'])
        self.mass_SE_g = c['solid_mass_kg']['SE']*1000.

    def advance(self, stage, flow):
        self.kernel.count = 0
        super().advance(stage, flow)
        if self.kernel.count != 3*self.subdivisions:
            raise ValueError('Unexpected RHS tableau for the passive caloric meter')
        increment = (DT/self.subdivisions)*np.einsum('sir,i->r', self.kernel.rates, WEIGHTS)
        self.q, self.q_remainder = compensated_add(self.q, increment, self.q_remainder)

    def observe(self, stage, rate, dose, edge=False):
        before = len(self.observations)
        super().observe(stage, rate, dose, edge)
        if len(self.observations) != before:
            self.observations[-1].extend([303.15+self.y[self.s['solid_r']][-6:].min()/self.model.capacities['SE'],
                self.y[self.s['phase_r']][-6:].max(), self.y[self.cold_scalar], self.y[self.cold_energy], self.q[4]])

    def snapshot(self):
        return self.tick, self.y[[self.cold_scalar, self.cold_energy, self.sensor]], self.q.copy()

    def ledger_since(self, old):
        start, energy, q = old
        duration = (self.tick-start)*DT
        transfer = self.q-q
        if duration <= 0. or min(transfer[4:]) < -1e-12:
            raise ValueError('Require elapsed time and a nonnegative passive bridge transfer/entropy')
        result = cold_ledger(transfer, *(self.y[[self.cold_scalar, self.cold_energy, self.sensor]]-energy),
                             self.leak_W*duration)
        result.update(duration_s=duration, Eq9_outlet_lift_K=float(transfer[0]/duration),
                      Eq10_nominal_cp_stream_J=float(transfer[1]),
                      Eq10_full_window_mean_W=float(transfer[1]/duration),
                      Eq10_SCP_W_per_g=float(transfer[1]/(duration*self.mass_SE_g)),
                      bridge_absolute_transfer_J=float(transfer[4]), bridge_entropy_J_K=float(transfer[5]))
        return result


def run_case(model, evaluator, sub, cp, threshold, protocol, profiles, arm, bridge):
    live = arm == 'live_bridge'
    e = MeteredEvolution(model, MeteredKernel(evaluator, model, sub, cp, bridge), sub, threshold, protocol)
    cycles = []
    for n in range(1, (1 if live else 2)+1):
        e.cycle = n
        first = e.snapshot()
        stages = []
        for stage in (1, 2, 3, 4):
            entry = e.snapshot()
            values = e.stage_run(stage, profiles.get(stage), live)
            values['cold_boundary_ledger'] = e.ledger_since(entry)
            if ((stage != 3 or bridge is None) and values['cold_boundary_ledger']['bridge_absolute_transfer_J'] != 0.
                    or stage != 4 and abs(values['cold_boundary_ledger']['cold_blow_advective_enthalpy_gain_J']) > 1e-12):
                raise ValueError('A heat bridge or a CHEX throughflow leaked outside its physical stage')
            stages.append(values)
            if values.get('allows_blow') is False or values.get('dose_complete') is False:
                break
        dose = len(stages) == 4 and all(x['dose_complete'] for x in stages[1::2])
        ready = dose and all(x['phase_ready'] for x in stages[::2])
        cycles.append(dict(cycle=n, start_s=first[0]*DT, stop_s=e.tick*DT, stages=stages,
                           both_doses_delivered=dose, phase_before_both_blows=ready,
                           cold_boundary_ledger=e.ledger_since(first)))
        if not dose:
            break
    return dict(thermal_subdivisions=sub, cycle_evidence=cycles, numerical=e.maxima), np.asarray(e.observations)


def fixed_coverage(arms, pilot):
    b, s = (arms[a]['runs'] for a in ('clocked_control', 'clocked_bridge'))
    for j, (control, active) in enumerate(zip(b, s, strict=True)):
        c1, r1 = (v['cycle_evidence'][0]['stages'] for v in (control, active))
        reference = pilot['results']['native_contact_clocked']['measurements'][j]['cycle_evidence'][0]['stages']
        if (any(x['endpoint_phase_state'] != reference[i]['endpoint_phase_state']
                for i, x in enumerate(c1) if i in (0, 2))
                or c1[0] != r1[0] or c1[1] != r1[1]):
            raise ValueError('Metered zero-link control or unmodified first hot half differs from the exact pilot')
        if any(len(a['cycle_evidence']) != 2 or any(not c['both_doses_delivered']
               for c in a['cycle_evidence']) for a in (control, active)):
            raise ValueError('No equal-dose, two-cycle fixed-clock comparison')


def comparison(arms):
    base, act = (arms[a]['runs'] for a in ('clocked_control', 'clocked_bridge'))
    metrics = ('external_reservoir_heat_into_machine_J', 'cold_blow_advective_enthalpy_gain_J',
               'Eq10_full_window_mean_W')
    rows = []
    for j in range(2):
        line = {}
        for key in metrics:
            c0, c1 = [r['cycle_evidence'][j]['cold_boundary_ledger'][key] for r in base]
            a0, a1 = [r['cycle_evidence'][j]['cold_boundary_ledger'][key] for r in act]
            line[key] = dict(control_fine=c1, bridge_fine=a1, fine_difference=a1-c1,
                sum_absolute_refinement_change=abs(c1-c0)+abs(a1-a0))
        line['cold_hold_residual_max'] = {name: x[1]['cycle_evidence'][j]['stages'][2][
            'worst_node_phase_residual_at_end'] for name, x in (('control', base), ('bridge', act))}
        rows.append(line)
    return rows


def main(args):
    plan_input = info(args.plan, args.plan_sha256)
    plan = record(plan_input)
    if (plan['schema'] != 'ecc_SE_cold_hold_bridge_v1' or plan['pairs_zero_based'] != [list(x) for x in PAIRS]
            or plan['subdivisions'] != RESOLUTIONS or plan['isolated_pair_difference_retention'] != .1
            or plan['fixed_clock_cycles'] != 2 or plan['live_cycles'] != 1
            or plan['active_stage'] != 3 or plan['production_recovery_allowed']):
        raise ValueError('Require the bounded preregistered thermal-path comparison')
    prior = dict(plan['pilot_plan'], path=str(REPO/plan['pilot_plan']['path']))
    authenticated = SimpleNamespace(plan=Path(prior['path']), plan_sha256=prior['sha256'])
    protocol, _, dll, keep, base, profiles, phase_limit, contacts = boundary(authenticated)
    pilot = record(plan['pilot_execution'])
    readback = dict(plan['pilot_readback'], path=str(REPO/plan['pilot_readback']['path']))
    rejection = record(readback)
    if (rejection['source']['sha256'] != plan['pilot_execution']['sha256'] or rejection['pilot_qualified']
            or pilot['plan']['sha256'] != prior['sha256'] or pilot['all_dispositions_and_release_clocks_resolved']):
        raise ValueError('The pilot is a rejected observation witness only')
    phase = pilot['results']['native_contact_clocked']['measurements'][1]['cycle_evidence'][0]['stages'][2][
        'endpoint_phase_state']['SE_node_phase']
    if np.flatnonzero(np.asarray(phase) > phase_limit).tolist() != sorted(b for _, b in PAIRS):
        raise ValueError('The new bridge must target the measured original fixed-clock cold tail')
    c20 = record(protocol['fixed_C20_execution'])
    cp = c20['metric_cp_J_kgK']
    keep.update({r['path']: r['sha256'] for r in (plan_input, plan['pilot_execution'], readback)})
    closed = copy.deepcopy(base)
    closed['active_thermal_gate_G_W_K']['SMA'] = contacts['native_contact']
    model = reconstruct(closed)
    bridge = PassiveBridge(model.n, PAIRS, model.capacities['SE'],
                           plan['isolated_pair_difference_retention'], base['stage_durations_s'][2])
    evaluator = CompiledCaloric(model, dll['path'])
    rhs_identity = qualify(model, evaluator, profiles)
    producer = commit()
    paths = [Path(__file__), Path(__file__).with_name('Run_HeatDriveECC_PhaseDoseReference.py')]
    sources = [info(p) for p in paths]
    for r in [*sources, *pilot['producer_sources']]:
        check_producer(Path(r['path']).name, producer, r['sha256'])
    args.output.mkdir()
    t0 = time.perf_counter()
    result = dict(schema='ecc_SE_cold_hold_bridge_execution_v1', execution_commit=producer, sources=sources,
        plan=plan_input, pilot_rejected_observation=plan['pilot_execution'], pilot_readback=readback,
        fixed_boundary_K=base['cold_reservoir_K'], cp_reference_J_kgK=cp, SE_solid_mass_kg=base['solid_mass_kg']['SE'],
        bridge_conductance_W_K_per_link=bridge.G, local_cell_capacity_J_K=bridge.capacity,
        original_axial_solid_G_W_K=base['materials']['SE']['k_W_per_mK']*base['geometry']['S_r_m2']*21
                                          /base['geometry']['L_r_m'],
        source_profiles={str(k): v[1] for k, v in profiles.items()}, rhs_identity=rhs_identity,
        arms={}, collection_complete=False, no_native_pressure_or_pump_solved=True, restored_state=False,
        mainline_recovery_allowed=False, Table4_eligible=False)
    samples = {}
    try:
        for arm, steps in RESOLUTIONS.items():
            runs = []
            for sub in steps:
                m, trace = run_case(model, evaluator, sub, cp, phase_limit, protocol, profiles, arm,
                                    None if arm == 'clocked_control' else bridge)
                runs.append(m)
                samples[f'{arm}_{sub}'] = trace
            result['arms'][arm] = dict(runs=runs, event_resolution=comparable(*runs))
        fixed_coverage(result['arms'], pilot)
        result['fixed_10s_equal_dose_comparison'] = comparison(result['arms'])
        path = args.output/'bounded_observations.npz'
        with path.open('xb') as raw:
            np.savez_compressed(raw, **samples)
        result.update(collection_complete=True, bounded_raw=info(path), observation_columns=TRACE_COLUMNS,
            run_seconds=time.perf_counter()-t0, operating_point_saved=False,
            full_step_history_retained=False, fixed_controls_rebuilt_exact_pilot_phase_points=True,
            separate_clocks_no_equal_window_performance_claim_for_live=True)
        verify_protected(keep)
        unresolved = [a for a, v in result['arms'].items() if not v['event_resolution']['passes']]
        result['unresolved_event_arms'] = unresolved
        path = args.output/'cold_hold_bridge_execution.json'
        write(path, result)
        if unresolved:
            write(args.output/'REJECTED_DO_NOT_RESUME.json', dict(execution=info(path), unresolved=unresolved,
                  reason='The unchanged 1 ms event resolution was not demonstrated', recovery_allowed=False))
        print('COLD_HOLD_BRIDGE_EXECUTION_SHA256='+info(path)['sha256'])
        return int(bool(unresolved))
    except Exception:
        result['failure'] = traceback.format_exc()
        write(args.output/'FAILED_DO_NOT_RESUME.json', result)
        raise


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, required=True)
    cli.add_argument('--plan-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    raise SystemExit(main(cli.parse_args()))
