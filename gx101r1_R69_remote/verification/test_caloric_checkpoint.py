import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np

from HeatDriveECC_CaloricCheckpoint import write_checkpoint, read_checkpoint
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_CaloricCycle import simulate, CompensatedBS3


class CaloricCheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.contract = json.loads((root/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json').read_text(encoding='utf-8'))

    def model(self):
        c = copy.deepcopy(self.contract)
        c['stage_durations_s'] = [.01]*4
        return reconstruct(c)

    def test_exact_disk_roundtrip_continuation_preserves_all_coordinates_and_steps(self):
        m = self.model(); captured = []
        whole, result = simulate(m, 2, .001, cycle_sink=lambda s: captured.append(s), rolling_samples=True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'latest.npz'
            saved = write_checkpoint(path, m, 'test-contract', captured[0], dict(purpose='test'))
            state, meta = read_checkpoint(path, m, 'test-contract', saved['sha256'])
            restored, end = simulate(self.model(), 2, .001, resume=state, rolling_samples=True)
            common, first, second = np.intersect1d(whole['time_s'], restored['time_s'], return_indices=True)
            self.assertTrue(len(common))
            np.testing.assert_array_equal(whole['diagnostic_coordinates_NOT_OP'][first], restored['diagnostic_coordinates_NOT_OP'][second])
            self.assertEqual(result['accepted_steps'], end['accepted_steps'])
            self.assertEqual(result['RHS_evaluations'], end['RHS_evaluations'])
            self.assertFalse(meta['production_recovery_allowed'])
            self.assertTrue(np.any(state['summation_remainder'] != 0))

    def test_default_path_matches_frozen_historical_function(self):
        root = Path(__file__).resolve().parents[2]
        text = subprocess.check_output(['git', '-C', str(root), 'show', '51616eed:gx101r1_R69_remote/verification/Run_HeatDriveECC_CaloricCycle.py'], text=True, encoding='utf-8')
        import ast
        import time
        module = ast.Module(body=[node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == 'simulate'], type_ignores=[])
        scope = dict(np=np, time=time, CompensatedBS3=CompensatedBS3)
        exec(compile(module, '<frozen-simulate>', 'exec'), scope)
        a, ra = scope['simulate'](self.model(), 2, .001)
        b, rb = simulate(self.model(), 2, .001)
        for key in a: np.testing.assert_array_equal(a[key], b[key])
        for key in ('accepted_steps', 'RHS_evaluations', 'maximum_online_numerical_residuals'):
            self.assertEqual(ra[key], rb[key])

    def checkpoint_state(self):
        m = self.model()
        state = dict(state=m.initial_state(), summation_remainder=np.zeros(m.size), completed_cycles=1,
            time_s=.04, accepted_steps=0, RHS_evaluations=0, phase_range_all_accepted_steps=[0., 1.],
            numerical_policy=dict(max_step_s=.001, rtol=1e-8, atol_by_coordinate=[1e-10]*m.size),
            maximum_online_numerical_residuals={key: 0. for key in ('net_energy_residual_J', 'SE_mass_residual_kg',
                'mechanical_exchange_residual_J', 'force_residual_N', 'displacement_residual_m', 'instantaneous_mechanical_residual_W')})
        return m, state

    def test_contract_hash_and_missing_remainder_rejected(self):
        m, state = self.checkpoint_state()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'latest.npz'; saved = write_checkpoint(path, m, 'one', state, {})
            with self.assertRaises(ValueError): read_checkpoint(path, m, 'two')
            with self.assertRaises(ValueError): read_checkpoint(path, m, 'one', '0'*64)
            bad = copy.deepcopy(state); bad['summation_remainder'] = np.zeros(m.size-1)
            with self.assertRaises(ValueError): write_checkpoint(Path(directory)/'bad.npz', m, 'one', bad, {})
            with self.assertRaises(ValueError): write_checkpoint(path, m, 'one', state, {})
            self.assertEqual(read_checkpoint(path, m, 'one', saved['sha256'])[0]['time_s'], .04)

    def test_failed_history_and_off_cycle_state_cannot_be_checkpointed(self):
        m, state = self.checkpoint_state()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'bad.npz'
            bad = copy.deepcopy(state); bad['time_s'] = .041
            with self.assertRaises(ValueError): write_checkpoint(path, m, 'one', bad, {})
            bad = copy.deepcopy(state); bad['maximum_online_numerical_residuals']['net_energy_residual_J'] = 1e-7
            with self.assertRaises(ValueError): write_checkpoint(path, m, 'one', bad, {})
            bad = copy.deepcopy(state); bad['state'][m.slices['phase_r'].start] = 1.1
            with self.assertRaises(ValueError): write_checkpoint(path, m, 'one', bad, {})

    def test_only_verified_older_checkpoint_may_be_replaced(self):
        m, state = self.checkpoint_state()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'latest.npz'; first = write_checkpoint(path, m, 'one', state, {})
            later = copy.deepcopy(state); later.update(completed_cycles=2, time_s=.08)
            second = write_checkpoint(path, m, 'one', later, {}, first['sha256'])
            self.assertNotEqual(first['sha256'], second['sha256'])
            with self.assertRaises(ValueError): write_checkpoint(path, m, 'one', later, {}, second['sha256'])

    def test_dense_observer_and_early_stop_do_not_change_physical_solution(self):
        from HeatDriveECC_CaloricPeriodicity import CubicPhaseCycles
        m = self.model(); a, ra = simulate(m, 2, .001)
        columns = np.r_[np.arange(*m.slices['phase_a'].indices(m.size)), np.arange(*m.slices['phase_r'].indices(m.size))]
        observer = CubicPhaseCycles(columns, .04)
        def step(cycle, stage, begin, end, dense): observer.observe((cycle-1)*.04, begin, end, dense)
        def boundary(state):
            observer.finish()
            return state['completed_cycles'] == 2
        b, rb = simulate(self.model(), 4, .001, step_sink=step, cycle_sink=boundary, rolling_samples=True)
        for key in a: np.testing.assert_array_equal(a[key], b[key])
        self.assertEqual(ra['accepted_steps'], rb['accepted_steps']); self.assertEqual(ra['RHS_evaluations'], rb['RHS_evaluations'])

    def test_numerical_policy_cannot_change_silently_on_resume(self):
        m, state = self.checkpoint_state()
        with self.assertRaises(ValueError): simulate(m, 2, .002, resume=state)

    def recovery_fixture(self, directory):
        from Audit_HeatDriveECC_SegmentedEvidence import sha256
        checkpoint = Path(directory)/'latest.npz'; digest = '1'*64; qualification = '2'*64
        failure = Path(directory)/'failure.json'; history = Path(directory)/'history.jsonl'
        latest = dict(path=str(checkpoint), sha256=digest, completed_cycles=51)
        failure.write_text(json.dumps(dict(error_traceback='observed_cycle: Need all actual 50ms cycle observations', last_verified_checkpoint=latest)), encoding='utf-8')
        history.write_text(json.dumps(dict(cycle=51, latest_checkpoint=latest))+'\n', encoding='utf-8')
        clearance = dict(schema='heatdrive_ecc_caloric_observation_recovery_v1', checkpoint_sha256=digest,
            qualification_sha256=qualification, clock_only_reproduction_passed=True,
            physical_source_or_numerical_policy_changed=False, scientific_thresholds_changed=False,
            failure_record_path=str(failure), failure_record_sha256=sha256(failure),
            cycle_history_path=str(history), cycle_history_sha256=sha256(history))
        path = Path(directory)/'clearance.json'; path.write_text(json.dumps(clearance), encoding='utf-8')
        return path, checkpoint, digest, qualification, clearance

    def test_recovery_clearance_matches_last_verified_cycle_not_failed_cycle(self):
        from Run_HeatDriveECC_CaloricSteadyContinuation import verify_recovery_clearance
        with tempfile.TemporaryDirectory() as directory:
            path, checkpoint, digest, proof, _ = self.recovery_fixture(directory)
            verify_recovery_clearance(path, checkpoint, digest, proof)
            with self.assertRaises(ValueError): verify_recovery_clearance(None, checkpoint, digest, proof)
            with self.assertRaises(ValueError): verify_recovery_clearance(path, checkpoint, '3'*64, proof)
            with self.assertRaises(ValueError): verify_recovery_clearance(path, Path(directory)/'other.npz', digest, proof)

    def test_recovery_clearance_rejects_changed_evidence_or_thresholds(self):
        from Run_HeatDriveECC_CaloricSteadyContinuation import verify_recovery_clearance
        with tempfile.TemporaryDirectory() as directory:
            path, checkpoint, digest, proof, clearance = self.recovery_fixture(directory)
            bad = dict(clearance, scientific_thresholds_changed=True)
            path.write_text(json.dumps(bad), encoding='utf-8')
            with self.assertRaises(ValueError): verify_recovery_clearance(path, checkpoint, digest, proof)
            path.write_text(json.dumps(clearance), encoding='utf-8')
            Path(clearance['cycle_history_path']).write_text('{}\n', encoding='utf-8')
            with self.assertRaises(ValueError): verify_recovery_clearance(path, checkpoint, digest, proof)

    def test_completed_source_requires_its_hash_and_last_checkpoint_identity(self):
        from Audit_HeatDriveECC_SegmentedEvidence import sha256
        from Run_HeatDriveECC_CaloricSteadyContinuation import verify_completed_source
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'execution.json'; digest, proof = '1'*64, '2'*64
            record = dict(schema='heatdrive_ecc_caloric_steady_continuation_v1', collection_complete=True,
                natural_exit_code=0, production_recovery_allowed=False, qualification_sha256=proof,
                latest_checkpoint=dict(sha256=digest), cycle_reviews=[dict(latest_checkpoint=dict(sha256=digest))])
            path.write_text(json.dumps(record), encoding='utf-8'); expected = sha256(path)
            verify_completed_source(path, expected, digest, proof)
            with self.assertRaises(ValueError): verify_completed_source(path, '3'*64, digest, proof)
            with self.assertRaises(ValueError): verify_completed_source(path, expected, '3'*64, proof)


if __name__ == '__main__': unittest.main()
