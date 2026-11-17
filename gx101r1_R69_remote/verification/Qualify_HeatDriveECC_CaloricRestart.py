"""Actual warm-cycle disk/remainder restart controls for the explicit reference.

The historical C20 lacks Kahan low parts. Its unchanged 150 high coordinates
can seed only this declared numerical-reinitialization study, not an exact OP.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, read_checkpoint, write_checkpoint
from Review_HeatDriveECC_CurrentCaloric import packet, read, temperatures
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_CurrentCaloric import reconstruct


def write(path, value):
    with path.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(value, indent=2, allow_nan=False)+'\n')


def legacy_boundary(root, review_path):
    e, model, t, y, _ = packet(root)
    review = read(review_path)
    if (e['cycles'] != 20 or review['execution_sha256'] != sha256(root/'current_caloric_execution.json')
            or not review['cold_numerical_contract_subset_pass'] or not all(review['checks'].values())
            or review['cold_boundary_mode'] != 'fixed_reservoir_temperature'
            or model.c.get('cold_boundary_mode') != 'fixed_reservoir_temperature'):
        raise ValueError('Require the completed fixed-cold C20 and its passing thermal subset review')
    seed = dict(state=y[-1].copy(), summation_remainder=np.zeros(model.size), completed_cycles=e['cycles'],
        time_s=float(t[-1]), accepted_steps=e['accepted_steps'], RHS_evaluations=e['RHS_evaluations'],
        maximum_online_numerical_residuals=e['maximum_online_numerical_residuals'].copy(),
        phase_range_all_accepted_steps=e['phase_range_all_accepted_steps'].copy(),
        numerical_policy=dict(max_step_s=e['max_accepted_step_s'], rtol=e['rtol'], atol_by_coordinate=e['atol_by_coordinate']))
    return e, model, seed


def save_profiles(path, profiles):
    with path.open('xb') as stream:
        np.savez_compressed(stream, **profiles)
    return dict(path=str(path), sha256=sha256(path), bytes=path.stat().st_size)


def worker(args):
    if args.output.exists(): raise FileExistsError('Never overwrite a restart control')
    if sha256(args.contract) != args.contract_sha256: raise ValueError('Changed restart contract')
    model = reconstruct(read(args.contract))
    state, _ = read_checkpoint(args.worker_checkpoint, model, args.contract_sha256, args.checkpoint_sha256)
    before = state['state'].copy()
    if args.drop_remainder:
        state['summation_remainder'] = np.zeros_like(state['summation_remainder'])
    if not np.array_equal(before, state['state']): raise ValueError('A physical/ledger coordinate was reset')
    provenance = execution_provenance((Path(__file__).name,))
    args.output.mkdir(parents=True)
    write(args.output/'worker_plan.json', dict(provenance, checkpoint=str(args.worker_checkpoint),
        checkpoint_sha256=args.checkpoint_sha256, drop_numerical_remainder_only=args.drop_remainder))
    start = time.perf_counter(); endpoints = []
    profiles, result = simulate(model, state['completed_cycles']+1, state['numerical_policy']['max_step_s'],
        state['numerical_policy']['rtol'], resume=state, cycle_sink=lambda s: endpoints.append(s), rolling_samples=True)
    raw = save_profiles(args.output/'profiles.npz', profiles)
    cp = write_checkpoint(args.output/'terminal_checkpoint.npz', model, args.contract_sha256, endpoints[-1],
        dict(control='zero_numerical_remainder' if args.drop_remainder else 'exact_disk_restart',
            parent_checkpoint_sha256=args.checkpoint_sha256))
    record = dict(provenance, collection_complete=True, natural_exit_code=0, result=result, raw=raw,
        checkpoint=cp, wall_seconds=time.perf_counter()-start,
        numerical_remainder_reinitialized=args.drop_remainder, all_physical_ledger_coordinates_initially_unchanged=True,
        production_recovery_allowed=False, all_engineering_mechanism_gates_evaluated=False)
    write(args.output/'worker_execution.json', record)
    print(json.dumps(dict(collection_complete=True, output=str(args.output), wall_seconds=record['wall_seconds'])))


def compare_profiles(model, whole, replay):
    with np.load(whole, allow_pickle=False) as a, np.load(replay, allow_pickle=False) as b:
        common, ia, ib = np.intersect1d(a['time_s'], b['time_s'], return_indices=True)
        if len(common) != 201 or len(b['time_s']) != 201:
            raise ValueError('Need all 201 actually saved samples of the common full cycle')
        ya, yb = a['diagnostic_coordinates_NOT_OP'][ia], b['diagnostic_coordinates_NOT_OP'][ib]
    ta = np.array([temperatures(model, model.unpack(row)) for row in ya])
    tb = np.array([temperatures(model, model.unpack(row)) for row in yb])
    phase = np.r_[np.arange(*model.slices['phase_a'].indices(model.size)), np.arange(*model.slices['phase_r'].indices(model.size))]
    return dict(common_actual_samples=len(common), time_window_s=[float(common[0]), float(common[-1])],
        all_150_observed_coordinates_bitwise_equal=bool(np.array_equal(ya, yb)),
        initial_all_150_coordinates_bitwise_equal=bool(np.array_equal(ya[0], yb[0])),
        max_all_97_temperature_difference_K=float(abs(ta-tb).max()),
        max_all_42_phase_difference=float(abs(ya[:, phase]-yb[:, phase]).max()))


def qualify(args):
    if args.output.exists(): raise FileExistsError('Never overwrite a qualification experiment')
    e, model, seed = legacy_boundary(args.legacy_c20, args.review)
    contract = Path(e['contract_path']); digest = e['contract_sha256']
    if seed['numerical_policy']['max_step_s'] != .005 or seed['numerical_policy']['rtol'] != 1e-8:
        raise ValueError('Unexpected original numerical policy')
    provenance = execution_provenance((Path(__file__).name,))
    args.output.mkdir(parents=True)
    record = dict(provenance, schema='heatdrive_ecc_caloric_restart_qualification_v1', collection_complete=False,
        legacy_execution_path=str(args.legacy_c20/'current_caloric_execution.json'), legacy_execution_sha256=sha256(args.legacy_c20/'current_caloric_execution.json'),
        legacy_raw_sha256=e['raw']['sha256'], review_path=str(args.review), review_sha256=sha256(args.review),
        contract_path=str(contract), contract_sha256=digest, all_legacy_150_coordinates_unchanged=True,
        legacy_numerical_remainder_unavailable=True, legacy_is_not_a_bitwise_historical_restart=True,
        no_thermal_buffer_phase_constitutive_or_ledger_reset=True,
        scope='Independent fixed-cold caloric reference only, no native Simulink OP, pressure, pump or PI model',
        original_comparison_limits=dict(temperature_K=.001, phase=1e-4), production_recovery_allowed=False)
    write(args.output/'qualification_plan.json', record)
    begin = time.perf_counter()
    try:
        checkpoints = {}
        def capture(state):
            cycle = state['completed_cycles']
            checkpoints[cycle] = write_checkpoint(args.output/f'C{cycle}_checkpoint.npz', model, digest, state,
                dict(legacy_c20_execution_sha256=record['legacy_execution_sha256'],
                    declared_numerical_reinitialization_at_cycle=20, role='qualification_control_not_production'))
        profiles, result = simulate(model, 22, .005, resume=seed, cycle_sink=capture, rolling_samples=True)
        if not np.array_equal(profiles['diagnostic_coordinates_NOT_OP'][0], seed['state']):
            raise ValueError('Legacy physical/ledger boundary changed')
        raw = save_profiles(args.output/'continuous_C21_C22_profiles.npz', profiles)
        controls = {}
        for name, drop in (('exact_disk', False), ('zero_remainder', True)):
            output = args.output/name
            command = [sys.executable, str(Path(__file__).resolve()), '--worker-checkpoint', checkpoints[21]['path'],
                '--checkpoint-sha256', checkpoints[21]['sha256'], '--contract', str(contract),
                '--contract-sha256', digest, '--output', str(output)]
            if drop: command.append('--drop-remainder')
            child = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
            (args.output/(name+'_stdout.log')).write_text(child.stdout, encoding='utf-8')
            (args.output/(name+'_stderr.log')).write_text(child.stderr, encoding='utf-8')
            if child.returncode != 0: raise RuntimeError(f'{name} restart child exited {child.returncode}: {child.stderr}')
            controls[name] = read(output/'worker_execution.json')
        comparisons = {name: compare_profiles(model, Path(raw['path']), Path(value['raw']['path'])) for name, value in controls.items()}
        direct, _ = read_checkpoint(Path(checkpoints[22]['path']), model, digest, checkpoints[22]['sha256'])
        exact, _ = read_checkpoint(Path(controls['exact_disk']['checkpoint']['path']), model, digest, controls['exact_disk']['checkpoint']['sha256'])
        exact_remainder = np.array_equal(direct['summation_remainder'], exact['summation_remainder'])
        exact_counts = all(result[key] == controls['exact_disk']['result'][key] for key in ('accepted_steps', 'RHS_evaluations'))
        checks = dict(exact_common_201x150_coordinates=comparisons['exact_disk']['all_150_observed_coordinates_bitwise_equal'],
            exact_boundary_numerical_remainder=bool(exact_remainder), exact_integration_counts=exact_counts,
            numeric_restart_preserves_initial_150_coordinates=comparisons['zero_remainder']['initial_all_150_coordinates_bitwise_equal'],
            numeric_restart_temperature_within_existing_budget=comparisons['zero_remainder']['max_all_97_temperature_difference_K'] < .001,
            numeric_restart_phase_within_existing_budget=comparisons['zero_remainder']['max_all_42_phase_difference'] < 1e-4)
        if not all(checks.values()): raise ValueError('Actual restart comparison failed its original budgets')
        record.update(collection_complete=True, qualification_pass=True, checks=checks, comparisons=comparisons,
            source_result=result, raw=raw, controls=controls, qualified_checkpoint=checkpoints[22],
            wall_seconds=time.perf_counter()-begin,
            limitation='Numerical low-part restart tested locally on this actual warm cycle; not a global perturbation bound or strict recovery of unavailable legacy low parts',
            all_engineering_mechanism_gates_evaluated=False, periodic_or_Table4_qualification=False)
        write(args.output/'qualification_decision.json', record)
        print(json.dumps(dict(qualification_pass=True, checks=checks, comparisons=comparisons,
            qualified_checkpoint=checkpoints[22], wall_seconds=record['wall_seconds'])))
    except Exception:
        record.update(error_traceback=traceback.format_exc(), wall_seconds=time.perf_counter()-begin)
        write(args.output/'FAILED_DO_NOT_RESUME.json', record)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--legacy-c20', type=Path); p.add_argument('--review', type=Path)
    p.add_argument('--worker-checkpoint', type=Path); p.add_argument('--checkpoint-sha256')
    p.add_argument('--contract', type=Path); p.add_argument('--contract-sha256'); p.add_argument('--drop-remainder', action='store_true')
    a = p.parse_args(); a.output = a.output.resolve()
    if a.worker_checkpoint:
        if not all((a.contract, a.contract_sha256, a.checkpoint_sha256)): p.error('Worker needs exact checkpoint and contract hashes')
        worker(a)
    else:
        if not all((a.legacy_c20, a.review)): p.error('Qualification needs completed C20 and its review')
        qualify(a)
