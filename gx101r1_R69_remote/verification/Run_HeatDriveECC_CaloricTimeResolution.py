"""Declared numerical forks from intact C92; no parameter/state-history reset.

Keep the frozen solver/RHS files unchanged. A verification driver captures the
actual accepted RK stage arguments to integrate metrics with the same weights.
An ordinary simulate() arm first proves this observation path is passive.
"""
import argparse
from collections import deque
import copy
import hashlib
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import read_checkpoint, execution_provenance, validate_state, STATE_KEYS
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift, CubicPhaseCycles
from HeatDriveECC_CurrentCaloricMetrics import metrics
from Reference_HeatDriveECC_CompensatedBS3 import CompensatedBS3, compensated_add
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write


STEPS = (.005, .0025, .00125)
QUADRATURES = tuple(np.polynomial.legendre.leggauss(n) for n in (3, 5))


def dense_hash(stream, begin, end, dense):
    for value in (np.asarray([begin, end], dtype=np.float64), dense.y_old, dense.Q):
        stream.update(np.ascontiguousarray(value).tobytes())


class AcceptedStageCapture:
    def __init__(self, rhs):
        self.rhs, self.last = rhs, deque(maxlen=3)

    def __call__(self, clock, state):
        self.last.append((float(clock), state.copy()))
        return self.rhs(clock, state)

    def states(self, begin, end, dense, actual_terminal):
        expected = [begin+.5*(end-begin), begin+.75*(end-begin), end]
        if ([r[0] for r in self.last] != expected
                or not np.array_equal(self.last[-1][1], actual_terminal)):
            raise ValueError('Accepted BS3 stage arguments do not match the sealed tableau')
        return (dense.y_old, self.last[0][1], self.last[1][1])


def numerical_fork(model, parent, max_step):
    validate_state(model, parent)
    if max_step not in STEPS or parent['numerical_policy']['max_step_s'] != .005:
        raise ValueError('Only the declared maximum-step refinement of this parent is allowed')
    result = copy.deepcopy(parent)
    result['numerical_policy']['max_step_s'] = max_step
    for key in ('state', 'summation_remainder'):
        np.testing.assert_array_equal(result[key], parent[key])
    for key in STATE_KEYS:
        if key != 'numerical_policy' and result[key] != parent[key]:
            raise ValueError('A numerical diagnostic fork changed inherited history')
    return result


def gauss_increment(model, stage, begin, end, dense, cp):
    middle, half = (begin+end)/2, (end-begin)/2
    return np.asarray([half*(weights@np.asarray([metrics(model, dense(middle+half*x), stage, cp)
        for x in nodes])) for nodes, weights in QUADRATURES])


def observed_cycle_run(model, resume, cp, previous_phase_segments=None):
    """Same four-stage solver path; extra data are read-only observations."""
    validate_state(model, resume)
    y0 = model.initial_state(); y = resume['state'].copy(); remainder = resume['summation_remainder'].copy()
    start = float(resume['time_s']); cycle_start = start
    policy = resume['numerical_policy']; duration = sum(model.c['stage_durations_s'])
    peak = resume['maximum_online_numerical_residuals'].copy()
    accepted, evaluations = resume['accepted_steps'], resume['RHS_evaluations']
    phase_range = list(resume['phase_range_all_accepted_steps'])
    rk, rk_low, gauss, gauss_low = np.zeros(6), np.zeros(6), np.zeros((2, 6)), np.zeros((2, 6))
    trajectory = hashlib.sha256(); rows, clocks, stages = [y.copy()], [start], [4]
    columns = np.r_[np.arange(model.slices['phase_a'].start, model.slices['phase_a'].stop),
        np.arange(model.slices['phase_r'].start, model.slices['phase_r'].stop)]
    phase_curve = CubicPhaseCycles(columns, duration)
    if previous_phase_segments is not None: phase_curve.previous = previous_phase_segments
    for stage, span in enumerate(model.c['stage_durations_s'], 1):
        old = y.copy()
        for test_stage in (stage, (stage-2) % 4+1): model.evaluate(y, test_stage)
        np.testing.assert_array_equal(y, old)
        end = start+span
        capture = AcceptedStageCapture(lambda t, value: model.evaluate(value, stage)[0])
        solver = CompensatedBS3(capture, start, y, end, compensation=remainder,
            max_step=policy['max_step_s'], rtol=policy['rtol'], atol=policy['atol_by_coordinate'])
        next_sample = start+.05
        while solver.status == 'running':
            begin = solver.t; message = solver.step()
            if solver.status == 'failed': raise RuntimeError(str(message))
            y = solver.y.copy(); accepted += 1
            _, p, mechanical = model.evaluate(y, stage)
            for key, value in model.balance(y, y0).items(): peak[key] = max(peak[key], abs(float(value)))
            for key in ('force_residual_N', 'displacement_residual_m'):
                peak[key] = max(peak[key], abs(float(mechanical[key])))
            peak['instantaneous_mechanical_residual_W'] = max(peak['instantaneous_mechanical_residual_W'],
                abs(float(mechanical['mechanical_a_W'].sum()+mechanical['mechanical_r_W'].sum())))
            phase_range[0] = min(phase_range[0], float(min(p['xa'].min(), p['xr'].min())))
            phase_range[1] = max(phase_range[1], float(max(p['xa'].max(), p['xr'].max())))
            if peak['net_energy_residual_J'] > 1e-8 or peak['SE_mass_residual_kg'] > 1e-15:
                raise ValueError('Original physical-coordinate numerical budget failed')
            dense = solver.dense_output()
            actual_stages = capture.states(begin, solver.t, dense, y)
            increment = (solver.t-begin)*(CompensatedBS3.B@np.asarray([metrics(model, value, stage, cp) for value in actual_stages]))
            rk, rk_low = compensated_add(rk, increment, rk_low)
            gauss, gauss_low = compensated_add(gauss, gauss_increment(model, stage, begin, solver.t, dense, cp), gauss_low)
            dense_hash(trajectory, begin, solver.t, dense)
            phase_curve.observe(cycle_start, begin, solver.t, dense)
            while next_sample < end-1e-12 and next_sample <= solver.t+1e-12:
                value = dense(next_sample); model.unpack(value)
                clocks.append(next_sample); rows.append(value.copy()); stages.append(stage); next_sample += .05
        if solver.t != end: raise ValueError('Stage endpoint not reached')
        evaluations += solver.nfev+solver.initial_control_nfev
        remainder = solver.compensation.copy()
        clocks.append(end); rows.append(y.copy()); stages.append(stage); start = end
    segments = phase_curve.current.copy(); phase_difference = phase_curve.finish()
    terminal = {key: copy.deepcopy(resume[key]) for key in ('numerical_policy',)}
    terminal.update(completed_cycles=resume['completed_cycles']+1, time_s=start, state=y,
        summation_remainder=remainder, accepted_steps=accepted, RHS_evaluations=evaluations,
        maximum_online_numerical_residuals=peak, phase_range_all_accepted_steps=phase_range)
    validate_state(model, terminal)
    profiles = dict(time_s=np.asarray(clocks), diagnostic_coordinates_NOT_OP=np.asarray(rows), completed_stage=np.asarray(stages))
    data = dict(trajectory_sha256=trajectory.hexdigest().upper(), RK_weighted_metrics=rk.tolist(),
        Gauss3_metrics=gauss[0].tolist(), Gauss5_metrics=gauss[1].tolist(),
        phase_interpolant_comparison=phase_difference)
    return profiles, terminal, data, segments


def cold_boundary(model, first, last, metric_vector, seconds):
    delta = last-first; s, c = model.slices, model.c; ledger = delta[s['ledgers']]
    cold_heat = float(delta[s['cold_reservoir_heat']][0])
    fluid_change = float(delta[s['chex']].sum()); bus_change = float(delta[s['bus_E']][2])
    leak = c['chex_leak_UA_W_K']*(c['ambient_K']-c['cold_reservoir_K'])*seconds
    advective = cold_heat+ledger[7]+leak-fluid_change-bus_change
    return dict(duration_s=seconds, external_cold_reaction_J=cold_heat,
        CHEX_fluid_storage_change_J=fluid_change, cold_bus_storage_change_J=bus_change,
        sensor_link_heat_J=float(ledger[7]), declared_ambient_leak_J=float(leak),
        endpoint_derived_advective_J=float(advective), metric_advective_J=float(metric_vector[3]),
        metric_minus_endpoint_advective_J=float(metric_vector[3]-advective),
        nominal_cp_Eq10_J=float(metric_vector[2]), SHEX_net_heat_J=float(ledger[0]),
        boundary_thermal_COP=float(cold_heat/ledger[0]),
        pump_electric_work_or_full_system_COP_qualified=False)


def run(output):
    if output.exists(): raise FileExistsError('Never replace an existing resolution study')
    root = Path(__file__).resolve().parents[1]
    cpath = root/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
    parent_path = root/'outputs_storage_audit/caloric_restart_steady_20261117/C92_reference_checkpoint_NOT_Simulink_OP.npz'
    csha = 'CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3'
    psha = '18FF2A7F70364E14D44A49673A118223B8ADF1BC943CE41175CF6DFFB05FAD3A'
    if sha256(cpath) != csha: raise ValueError('Changed physical contract')
    model = reconstruct(read(cpath)); parent, _ = read_checkpoint(parent_path, model, csha, psha)
    parent_execution = root/'outputs_storage_audit/caloric_restart_steady_20261117/round_storage_closeout/se21_fixed_cold_caloric_steady_fromC51_20261117_r2/continuation_execution.json'
    parent_execution_sha = '4C9B7D13E2EE28756511281C0E998BF52F95B973A2D2E0BDA131EC4CEF075A84'
    if sha256(parent_execution) != parent_execution_sha: raise ValueError('Changed C92 metric definition')
    cp = float(read(parent_execution)['metric_cp_J_kgK'])
    provenance = execution_provenance((Path(__file__).name, 'HeatDriveECC_CaloricPeriodicity.py', 'HeatDriveECC_CurrentCaloricMetrics.py'))
    output.mkdir(parents=True)
    plan = dict(schema='heatdrive_ecc_C92_one_cycle_time_resolution_v1', **provenance,
        collection_complete=False, parent_checkpoint_path=str(parent_path), parent_checkpoint_sha256=psha,
        parent_execution_path=str(parent_execution), parent_execution_sha256=parent_execution_sha,
        metric_cp_J_kgK=cp,
        contract_sha256=csha, physical_contract_unchanged=True, parent_cycles=92,
        studied_time_s=[920., 930.], max_step_s=STEPS,
        numerical_policy_forks='Only max_step changes explicitly in an in-memory diagnostic copy; all150 coordinates, remainders, counts, budget history and original file remain unchanged',
        no_checkpoint_saved=True, repeated_warmup=False,
        comparison_resolution=dict(sampled_temperature_K=.001, full_paired_cubic_phase=1e-4),
        all_mechanism_gates_evaluated=False, new_ten_cycle_qualification=False,
        production_recovery_allowed=False, outer_solve_eligible=False, Table4_reproduction_claim=False, arms={})
    write(output/'preflight.json', plan); begin_wall = time.perf_counter()
    try:
        original_hash = hashlib.sha256(); original_terminal = []
        def original_sink(cycle, stage, left, right, dense): dense_hash(original_hash, left, right, dense)
        original, original_result = simulate(model, 93, .005, parent['numerical_policy']['rtol'],
            step_sink=original_sink, resume=parent, cycle_sink=lambda state: original_terminal.append(state) or False)
        raw = output/'original_driver_C93_profiles_NOT_OP.npz'; np.savez_compressed(raw, **original)
        plan['arms']['original_driver'] = dict(raw_path=str(raw), raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size,
            trajectory_sha256=original_hash.hexdigest().upper(), wall_seconds=time.perf_counter()-begin_wall,
            accepted_steps=original_result['accepted_steps'], RHS_evaluations=original_result['RHS_evaluations'])
        previous_segments = None; previous_grid = None
        for index, step in enumerate(STEPS):
            wall = time.perf_counter(); fork = numerical_fork(model, parent, step)
            profiles, terminal, observation, segments = observed_cycle_run(model, fork,
                cp, previous_segments)
            if index == 0:
                if observation['trajectory_sha256'] != plan['arms']['original_driver']['trajectory_sha256']:
                    raise ValueError('Read-only stage observer changed the original accepted trajectory')
                for key in ('state', 'summation_remainder'):
                    np.testing.assert_array_equal(terminal[key], original_terminal[0][key])
                for key in ('accepted_steps', 'RHS_evaluations'):
                    if terminal[key] != original_terminal[0][key]: raise ValueError('Observer changed integration counts')
            grid, selection = observed_cycle(model, profiles['time_s'], profiles['diagnostic_coordinates_NOT_OP'], 930., return_selection=True)
            boundary_rk = cold_boundary(model, parent['state'], terminal['state'], observation['RK_weighted_metrics'], 10.)
            boundary_gauss = cold_boundary(model, parent['state'], terminal['state'], observation['Gauss5_metrics'], 10.)
            if abs(boundary_rk['metric_minus_endpoint_advective_J']) > 1e-8:
                raise ValueError('RK-consistent cold boundary ledger failed the original numerical energy budget')
            raw = output/('step_'+str(step).replace('.', 'p')+'_profiles_NOT_OP.npz')
            np.savez_compressed(raw, **profiles)
            row = dict(max_step_s=step, wall_seconds=time.perf_counter()-wall,
                actual_time_s=[920., terminal['time_s']], raw_path=str(raw), raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size,
                accepted_steps=terminal['accepted_steps'], RHS_evaluations=terminal['RHS_evaluations'],
                state_and_remainder_initial_bits_preserved=True,
                sampled_observation_selection=selection, **observation,
                RK_cold_boundary=boundary_rk, Gauss5_cold_boundary=boundary_gauss)
            if previous_grid is not None: row['previous_coarser_same_clock_comparison'] = observed_drift(model, previous_grid, grid)
            plan['arms']['step_'+str(step)] = row
            previous_segments, previous_grid = segments, grid
        if sha256(parent_path) != psha: raise ValueError('The frozen parent checkpoint changed')
        plan.update(collection_complete=True, original_driver_observer_all_accepted_trajectory_bit_identical=True,
            physical_or_ledger_state_reset=False, wall_seconds=time.perf_counter()-begin_wall,
            source_parent_file_unchanged=True,
            scope='Local numerical resolution and passive flux-operator test at one frozen reference state; not spatial convergence, new ten-cycle steady state, material/hardware validation or a Table4 endpoint')
        write(output/'time_resolution_execution.json', plan)
        print(json.dumps(dict(output=str(output), collection_complete=True,
            wall_seconds=plan['wall_seconds'], accepted_path_passivity=True,
            execution_sha256=sha256(output/'time_resolution_execution.json'), Table4_reproduction_claim=False)))
    except Exception:
        plan.update(wall_seconds=time.perf_counter()-begin_wall, error_traceback=traceback.format_exc())
        write(output/'FAILED_RESOLUTION_DO_NOT_PROPAGATE.json', plan)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--output', type=Path, required=True)
    a = p.parse_args(); run(a.output.resolve())
