"""Tighten active adaptive controls after the declared maximum-step study.

Reuse the existing observer and existing coarse C93 raw; do not rerun warmup or
the coarse arm. Each new arm starts with identical full C92 state/remainder.
"""
import argparse
import copy
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import read_checkpoint, execution_provenance, validate_state, STATE_KEYS
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift
from Run_HeatDriveECC_CaloricTimeResolution import numerical_fork, observed_cycle_run, cold_boundary
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write


SCALES = (.1, .01)


def inputs():
    root = Path(__file__).resolve().parents[1]
    source = Path('<local-path>')
    expected = '95151B0C3F6F68565B4A38593E193AFE15019163874F2AFF4F8430A091FE0AB7'
    if sha256(source) != expected: raise ValueError('Changed completed maximum-step study')
    coarse = read(source)
    if not coarse['collection_complete'] or not coarse['original_driver_observer_all_accepted_trajectory_bit_identical']:
        raise ValueError('No verified passive observer/coarse comparison')
    cpath = root/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
    if sha256(cpath) != coarse['contract_sha256']: raise ValueError('Changed physical contract')
    model = reconstruct(read(cpath))
    parent, _ = read_checkpoint(Path(coarse['parent_checkpoint_path']), model,
        coarse['contract_sha256'], coarse['parent_checkpoint_sha256'])
    row = coarse['arms']['step_0.005']; raw = Path(row['raw_path'])
    if sha256(raw) != row['raw_sha256']: raise ValueError('Changed coarse C93 observations')
    with np.load(raw, allow_pickle=False) as f:
        grid = observed_cycle(model, f['time_s'], f['diagnostic_coordinates_NOT_OP'], 930.)
    return model, parent, grid, coarse, dict(path=str(source), sha256=expected, raw_path=str(raw), raw_sha256=sha256(raw))


def tolerance_fork(model, parent, scale):
    if scale not in SCALES: raise ValueError('Only the predeclared strict tolerance factors are allowed')
    result = numerical_fork(model, parent, .005)
    result['numerical_policy']['rtol'] = parent['numerical_policy']['rtol']*scale
    result['numerical_policy']['atol_by_coordinate'] = (np.asarray(parent['numerical_policy']['atol_by_coordinate'])*scale).tolist()
    for key in ('state', 'summation_remainder'): np.testing.assert_array_equal(result[key], parent[key])
    for key in STATE_KEYS:
        if key != 'numerical_policy' and result[key] != parent[key]:
            raise ValueError('Tolerance study changed inherited physical/history metadata')
    validate_state(model, result)
    return result


def run(output):
    if output.exists(): raise FileExistsError('Never overwrite a tolerance study')
    model, parent, previous_grid, coarse, evidence = inputs()
    proof = execution_provenance((Path(__file__).name, 'Run_HeatDriveECC_CaloricTimeResolution.py',
        'HeatDriveECC_CaloricPeriodicity.py', 'HeatDriveECC_CurrentCaloricMetrics.py'))
    output.mkdir(parents=True)
    record = dict(schema='heatdrive_ecc_C92_adaptive_tolerance_resolution_v1', **proof,
        collection_complete=False, reused_coarse_study=evidence,
        parent_checkpoint_path=coarse['parent_checkpoint_path'], parent_checkpoint_sha256=coarse['parent_checkpoint_sha256'],
        tolerance_scales=SCALES, max_step_s=.005, actual_window_s=[920., 930.],
        fork_policy='Tighten rtol and every dimensioned atol together; preserve all150 coordinates, numerical remainders, cumulative counts and budget history',
        unchanged_physical_energy_budget_J=1e-8, unchanged_physical_mass_budget_kg=1e-15,
        no_new_checkpoint_or_warmup=True, no_state_reset=True,
        no_new_ten_cycle_or_spatial_qualification=True, all_mechanism_gates_evaluated=False,
        production_recovery_allowed=False, outer_solve_eligible=False, Table4_reproduction_claim=False, arms={})
    write(output/'preflight.json', record); start = time.perf_counter(); previous_segments = None
    try:
        for scale in SCALES:
            begin = time.perf_counter(); fork = tolerance_fork(model, parent, scale)
            profiles, terminal, observation, segments = observed_cycle_run(model, fork,
                coarse['metric_cp_J_kgK'], previous_segments)
            grid = observed_cycle(model, profiles['time_s'], profiles['diagnostic_coordinates_NOT_OP'], 930.)
            difference = observed_drift(model, previous_grid, grid)
            difference.pop('sampled_thermal_periodic_subset_pass')
            rk = cold_boundary(model, parent['state'], terminal['state'], observation['RK_weighted_metrics'], 10.)
            gauss = cold_boundary(model, parent['state'], terminal['state'], observation['Gauss5_metrics'], 10.)
            if abs(rk['metric_minus_endpoint_advective_J']) > 1e-8:
                raise ValueError('Method-consistent CHEX ledger failed the original numerical energy budget')
            raw = output/('scale_'+str(scale).replace('.', 'p')+'_profiles_NOT_OP.npz')
            np.savez_compressed(raw, **profiles)
            record['arms'][str(scale)] = dict(tolerance_scale=scale, numerical_policy=fork['numerical_policy'],
                wall_seconds=time.perf_counter()-begin, local_accepted_steps=terminal['accepted_steps']-parent['accepted_steps'],
                local_RHS_calls=terminal['RHS_evaluations']-parent['RHS_evaluations'],
                same_clock_numerical_difference_not_periodicity=difference, **observation,
                RK_cold_boundary=rk, Gauss5_cold_boundary=gauss,
                raw_path=str(raw), raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size)
            previous_grid, previous_segments = grid, segments
        if sha256(Path(coarse['parent_checkpoint_path'])) != coarse['parent_checkpoint_sha256']:
            raise ValueError('Frozen C92 parent changed')
        record.update(collection_complete=True, wall_seconds=time.perf_counter()-start,
            scope='One intact warm-cycle temporal error-control study, not independent material validation or a newly converged spatial/periodic model')
        write(output/'tolerance_resolution_execution.json', record)
        print(json.dumps(dict(output=str(output), collection_complete=True, new_arms=2,
            coarse_recomputed=False, wall_seconds=record['wall_seconds'],
            execution_sha256=sha256(output/'tolerance_resolution_execution.json'), Table4_reproduction_claim=False)))
    except Exception:
        record.update(wall_seconds=time.perf_counter()-start, error_traceback=traceback.format_exc())
        write(output/'FAILED_TOLERANCE_DO_NOT_PROPAGATE.json', record)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--output', type=Path, required=True)
    a = p.parse_args(); run(a.output.resolve())
