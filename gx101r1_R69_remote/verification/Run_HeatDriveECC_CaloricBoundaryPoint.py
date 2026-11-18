"""One sealed fresh-cold boundary point, bounded data and whole-cycle recovery."""
import argparse
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, fingerprint, write_checkpoint
from HeatDriveECC_CaloricPeriodicity import CubicPhaseCycles, observed_cycle, observed_drift
from HeatDriveECC_CurrentCaloricMetrics import metrics
from Prepare_HeatDriveECC_CaloricBoundaryPoint import BASE, BASE_SHA, STEADY, STEADY_SHA, validate_family
from Reference_HeatDriveECC_CompensatedBS3 import compensated_add
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_CaloricTimeResolution import cold_boundary
from Run_HeatDriveECC_MechanicalMatrix import read, write


def saved_budget(model, grid, cold_energy):
    s = model.slices
    external = grid[:, s['ledgers']][:, :3].sum(axis=1)+grid[:, s['cold_reservoir_heat']][:, 0]
    residual = np.array([independent_energy(model, y) for y in grid])-cold_energy-external
    mass = grid[:, s['buffer_mass_change']].sum(axis=1)
    phases = np.c_[grid[:, s['phase_a']], grid[:, s['phase_r']]]
    row = dict(independent_saved_energy_max_J=float(abs(residual).max()),
        independent_saved_SE_mass_max_kg=float(abs(mass).max()),
        saved_phase_bounds_pass=bool(np.all((phases >= -1e-10) & (phases <= 1+1e-10))))
    if row['independent_saved_energy_max_J'] > 1e-8 or row['independent_saved_SE_mass_max_kg'] > 1e-15 or not row['saved_phase_bounds_pass']:
        raise ValueError('Original saved physical budget failed; do not propagate this cycle')
    return row


def thermal_pair_pass(drift, dense):
    return bool(drift is not None and drift['sampled_thermal_periodic_subset_pass']
        and dense is not None and dense['max_phase_difference'] <= 1e-4)


def load_plan(path, expected):
    if sha256(path) != expected: raise ValueError('Changed preregistered boundary-point plan')
    plan = read(path)
    if (plan['schema'] != 'heatdrive_ecc_caloric_ambient_boundary_point_plan_v1'
            or not plan['collection_complete'] or not plan['no_C200_or_C92_state_import']
            or plan['min_cycles'] != 20 or plan['max_cycles'] != 120):
        raise ValueError('Not the authorized bounded cold point')
    if sha256(BASE) != BASE_SHA or sha256(STEADY) != STEADY_SHA:
        raise ValueError('Changed parent contract or completed reference')
    reference = read(STEADY)
    if any(reference['source_sha256'][name] != digest for name, digest in fingerprint().items()):
        raise ValueError('Changed frozen physical/integrator epoch')
    contract_path = Path(plan['contract_path'])
    if sha256(contract_path) != plan['contract_sha256']: raise ValueError('Boundary contract changed')
    model, _ = validate_family(read(BASE), read(contract_path))
    return plan, model


def run(plan_path, expected, output):
    if output.exists(): raise FileExistsError('Never overwrite/restart an existing boundary-point directory')
    plan, model = load_plan(plan_path, expected)
    provenance = execution_provenance((Path(__file__).name, 'Prepare_HeatDriveECC_CaloricBoundaryPoint.py',
        'HeatDriveECC_CaloricPeriodicity.py', 'HeatDriveECC_CurrentCaloricMetrics.py',
        'Run_HeatDriveECC_CaloricTimeResolution.py', 'Review_HeatDriveECC_CurrentCaloric.py'))
    reference = read(STEADY); cp = reference['metric_cp_J_kgK']
    output.mkdir(parents=True)
    record = dict(schema='heatdrive_ecc_caloric_cold_boundary_point_v1', **provenance, collection_complete=False,
        plan_path=str(plan_path), plan_sha256=expected, contract_path=plan['contract_path'],
        contract_sha256=plan['contract_sha256'], network_contract=model.c,
        initial_state_source='This contract fresh cold construction; no result/OP import',
        metric_cp_J_kgK=cp, min_cycles=plan['min_cycles'], max_cycles=plan['max_cycles'],
        numerical_policy=plan['numerical_policy'], scientific_budgets=plan['scientific_budgets'],
        gate_applicability=plan['gate_applicability'], checkpoint_policy=plan['checkpoint_policy'],
        raw_policy='Stage endpoints and rolling last-two-cycle 50ms profiles only',
        all_engineering_mechanism_gates_evaluated=False, material_parameters_identified=False,
        pressure_pump_hardware_qualification=False, full_EOS_equivalence=False,
        production_recovery_allowed=False, qualified_outer_solve_allowed=False,
        paired_Table4_reproduction_claim=False)
    write(output/'boundary_point_preflight.json', record)
    initial = model.initial_state(); cold_energy = independent_energy(model, initial)
    columns = np.r_[np.arange(*model.slices['phase_a'].indices(model.size)), np.arange(*model.slices['phase_r'].indices(model.size))]
    phase = CubicPhaseCycles(columns)
    rules = [np.polynomial.legendre.leggauss(n) for n in (3, 5)]
    integrals, low = np.zeros((2, 6)), np.zeros((2, 6))
    previous = None; streak = 0; rows = []; latest = None; digest = None
    begin_wall = time.perf_counter()
    try:
        with (output/'completed_cycles.jsonl').open('x', encoding='utf-8') as stream:
            def step_sink(cycle, stage, left, right, dense):
                nonlocal integrals, low
                phase.observe((cycle-1)*10., left, right, dense)
                middle, half = (left+right)/2, (right-left)/2
                delta = np.asarray([half*(weights@np.asarray([metrics(model, dense(middle+half*x), stage, cp)
                    for x in nodes])) for nodes, weights in rules])
                integrals, low = compensated_add(integrals, delta, low)

            def cycle_sink(boundary):
                nonlocal previous, streak, latest, digest
                current, selection = observed_cycle(model, boundary['time_grid_s'], boundary['coordinate_grid'], boundary['time_s'], return_selection=True)
                budget = saved_budget(model, current, cold_energy)
                drift = observed_drift(model, previous, current) if previous is not None else None
                dense = phase.finish(); passed = thermal_pair_pass(drift, dense)
                streak = streak+1 if passed else 0
                latest = write_checkpoint(output/'latest_cycle_checkpoint.npz', model, plan['contract_sha256'], boundary,
                    dict(plan_sha256=expected, role='same_contract_thermal_reference_only',
                        numerical_and_saved_budget_pass=True, passing_thermal_periodic_pair=passed), digest)
                digest = latest['sha256']
                row = dict(cycle=boundary['completed_cycles'], time_s=boundary['time_s'],
                    sampled_drift=drift, full_cubic_phase_comparison=dense,
                    thermal_periodic_pair_pass=passed, consecutive_passing_thermal_pairs=streak,
                    original_numerical_residuals=boundary['maximum_online_numerical_residuals'],
                    independent_saved_budget=budget, observation_selection=selection,
                    integrated_metrics_Gauss3=integrals[0].tolist(), integrated_metrics_Gauss5=integrals[1].tolist(),
                    latest_checkpoint=latest, wall_seconds=time.perf_counter()-begin_wall)
                stream.write(json.dumps(row, allow_nan=False)+'\n'); stream.flush()
                rows.append(row); previous = current
                integrals[:] = 0.; low[:] = 0.
                return boundary['completed_cycles'] >= plan['min_cycles'] and streak >= 10

            data, result = simulate(model, plan['max_cycles'], .005, 1e-8,
                step_sink=step_sink, cycle_sink=cycle_sink, rolling_samples=True)
        if not all(row['state_bitwise_unchanged'] for row in result['stage_transitions']):
            raise ValueError('A switching boundary changed a physical/ledger coordinate')
        raw = output/'selected_boundary_profiles_NOT_OP.npz'; np.savez_compressed(raw, **data)
        window = rows[-10:]; duration = 10*len(window)
        gauss5 = np.sum([row['integrated_metrics_Gauss5'] for row in window], axis=0)
        gauss3 = np.sum([row['integrated_metrics_Gauss3'] for row in window], axis=0)
        start, end = 10.*(window[0]['cycle']-1), 10.*window[-1]['cycle']
        def at(clock):
            selected = np.flatnonzero(data['time_s'] == clock)
            if len(selected) != 1: raise ValueError('Need an actual unique metric-window endpoint')
            return data['diagnostic_coordinates_NOT_OP'][selected[0]]
        cold = cold_boundary(model, at(start), at(end), gauss5, duration)
        metric = dict(actual_window_s=[start, end], cycles=[window[0]['cycle'], window[-1]['cycle']],
            Eq9_outlet_lift_K=float((gauss5[0]-gauss5[1])/duration),
            Eq10_nominal_cp_W=float(gauss5[2]/duration),
            Eq10_SCP_W_g=float(gauss5[2]/duration/(1000*model.c['solid_mass_kg']['SE'])),
            caloric_advective_W=float(gauss5[3]/duration),
            positive_SHEX_W=float(gauss5[5]/duration), Gauss3_minus_5_average=((gauss3-gauss5)/duration).tolist(),
            CHEX_endpoint_boundary=cold, Gauss_discrepancy_is_not_a_discrete_invariant_failure=True)
        complete_thermal = streak >= 10
        record.update(collection_complete=True, natural_exit_code=0, result=result, cycle_reviews=rows,
            raw=dict(path=str(raw), sha256=sha256(raw), bytes=raw.stat().st_size), latest_checkpoint=latest,
            thermal_periodic_ten_cycle_subset=complete_thermal, metric_window=metric,
            zero_outlet_lift_endpoint_solved=False, zero_load_endpoint_solved=False,
            scoped_thermal_continuation_allowed=True,
            stop_reason='ten_consecutive_thermal_pairs_after_C20' if complete_thermal else 'bounded_maximum_cycle',
            wall_seconds=time.perf_counter()-begin_wall)
        write(output/'boundary_point_execution.json', record)
        print(json.dumps(dict(output=str(output), collection_complete=True, actual_cycles=result['cycles'],
            thermal_periodic_ten_cycle_subset=complete_thermal, stop_reason=record['stop_reason'],
            metric_window=metric, raw_bytes=raw.stat().st_size, latest_checkpoint=latest,
            wall_seconds=record['wall_seconds'], execution_sha256=sha256(output/'boundary_point_execution.json'),
            paired_Table4_reproduction_claim=False)))
    except Exception:
        record.update(error_traceback=traceback.format_exc(), last_verified_checkpoint=latest,
            wall_seconds=time.perf_counter()-begin_wall, automatically_resume_failed_cycle=False)
        write(output/'FAILED_BOUNDARY_POINT_DO_NOT_PROPAGATE.json', record)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', type=Path, required=True); p.add_argument('--plan-sha256', required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args(); run(a.plan.resolve(), a.plan_sha256, a.output.resolve())
