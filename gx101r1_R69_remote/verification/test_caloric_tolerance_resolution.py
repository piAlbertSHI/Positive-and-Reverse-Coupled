"""Strict numerical controls may change; physical state/history may not."""
import copy
import unittest

import numpy as np

from Run_HeatDriveECC_CaloricToleranceResolution import inputs, tolerance_fork
from HeatDriveECC_CaloricCheckpoint import STATE_KEYS


class ToleranceResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.parent, _, _, _ = inputs()

    def test_only_explicit_numerical_controls_tighten_without_a_reset(self):
        parent = self.parent; before = copy.deepcopy(parent)
        for scale in (.1, .01):
            fork = tolerance_fork(self.model, parent, scale)
            for key in ('state', 'summation_remainder'): np.testing.assert_array_equal(fork[key], parent[key])
            for key in STATE_KEYS:
                if key != 'numerical_policy': self.assertEqual(fork[key], parent[key])
            self.assertEqual(fork['numerical_policy']['max_step_s'], .005)
            self.assertEqual(fork['numerical_policy']['rtol'], parent['numerical_policy']['rtol']*scale)
            np.testing.assert_array_equal(fork['numerical_policy']['atol_by_coordinate'],
                np.asarray(parent['numerical_policy']['atol_by_coordinate'])*scale)
        np.testing.assert_array_equal(parent['state'], before['state'])
        np.testing.assert_array_equal(parent['summation_remainder'], before['summation_remainder'])
        self.assertEqual(parent['numerical_policy'], before['numerical_policy'])
        self.assertGreater(np.count_nonzero(parent['summation_remainder']), 0)

    def test_no_relaxation_or_undeclared_probe_factor_is_accepted(self):
        for scale in (0., -1., 1., 2., np.nan):
            with self.assertRaises(ValueError): tolerance_fork(self.model, self.parent, scale)


if __name__ == '__main__': unittest.main()
