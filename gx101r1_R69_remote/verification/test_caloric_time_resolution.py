"""Read-only accepted-stage integration and explicit full-state numerical forks."""
import copy
from pathlib import Path
import hashlib
import unittest

import numpy as np

from Run_HeatDriveECC_CaloricTimeResolution import (
    AcceptedStageCapture, observed_cycle_run, numerical_fork, dense_hash, cold_boundary)
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read
from Reference_HeatDriveECC_CompensatedBS3 import CompensatedBS3


class TimeResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = read(Path(__file__).resolve().parents[1]/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json')
        c = copy.deepcopy(c); c['stage_durations_s'] = [.01]*4
        cls.model = reconstruct(c); cls.states = []; digest = hashlib.sha256()
        def sink(cycle, stage, left, right, dense):
            if cycle == 2: dense_hash(digest, left, right, dense)
        cls.profiles, cls.result = simulate(cls.model, 2, .005, step_sink=sink,
            cycle_sink=lambda state: cls.states.append(state) or False)
        cls.original_hash = digest.hexdigest().upper()

    def test_stage_observer_is_bitwise_passive_on_original_driver(self):
        profiles, terminal, observation, _ = observed_cycle_run(self.model, self.states[0], 3638.)
        self.assertEqual(observation['trajectory_sha256'], self.original_hash)
        for key in ('state', 'summation_remainder'):
            np.testing.assert_array_equal(terminal[key], self.states[1][key])
        self.assertEqual(terminal['accepted_steps'], self.states[1]['accepted_steps'])
        self.assertEqual(terminal['RHS_evaluations'], self.states[1]['RHS_evaluations'])

    def test_refinement_changes_only_declared_numerical_policy(self):
        parent = self.states[0]; before = copy.deepcopy(parent)
        for step in (.005, .0025, .00125):
            fork = numerical_fork(self.model, parent, step)
            for key in ('state', 'summation_remainder'): np.testing.assert_array_equal(fork[key], parent[key])
            for key in ('completed_cycles', 'time_s', 'accepted_steps', 'RHS_evaluations',
                    'maximum_online_numerical_residuals', 'phase_range_all_accepted_steps'):
                self.assertEqual(fork[key], parent[key])
            self.assertEqual(fork['numerical_policy']['max_step_s'], step)
        for key in ('state', 'summation_remainder'): np.testing.assert_array_equal(parent[key], before[key])
        with self.assertRaises(ValueError): numerical_fork(self.model, parent, .01)

    def test_accepted_stage_capture_handles_rejections_and_never_changes_rhs(self):
        capture = AcceptedStageCapture(lambda t, y: -100*y)
        solver = CompensatedBS3(capture, 0., np.ones(1), .02, first_step=.02,
            rtol=1e-9, atol=1e-12)
        steps = 0
        while solver.status == 'running':
            left = solver.t; solver.step(); dense = solver.dense_output()
            stages = capture.states(left, solver.t, dense, solver.y)
            np.testing.assert_array_equal(stages[0], solver.y_old); steps += 1
        self.assertGreater(solver.nfev, 3*steps+1)
        with self.assertRaises(ValueError): capture.states(1., 2., dense, solver.y)

    def test_method_consistent_linear_flux_closes_thermal_control_volume(self):
        _, terminal, observation, _ = observed_cycle_run(self.model, self.states[0], 3638.)
        balance = cold_boundary(self.model, self.states[0]['state'], terminal['state'],
            observation['RK_weighted_metrics'], .04)
        self.assertLess(abs(balance['metric_minus_endpoint_advective_J']), 1e-8)
        self.assertFalse(balance['pump_electric_work_or_full_system_COP_qualified'])


if __name__ == '__main__': unittest.main()
