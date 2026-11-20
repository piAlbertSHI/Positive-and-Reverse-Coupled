from types import SimpleNamespace
import math
import unittest

import numpy as np

from Run_HeatDriveECC_SEColdHoldBridge import MeteredKernel, PassiveBridge, cold_ledger


class PassiveBridgeTest(unittest.TestCase):
    def test_time_constant_and_two_opposite_face_rates(self):
        bridge = PassiveBridge(4, [(0, 3), (1, 2)], 2., .1, 3.5)
        self.assertAlmostEqual(math.exp(-2*bridge.G*3.5/2.), .1)
        r = np.zeros(4)
        q, entropy = bridge.exchange(np.array([20., -8., 4., -14.]), r)
        self.assertGreater(entropy, 0.)
        self.assertAlmostEqual(q, 23.*bridge.G)
        np.testing.assert_allclose(r, bridge.G*np.array([-17., 6., -6., 17.]))
        self.assertAlmostEqual(float(r.sum()), 0.)
        uniform = np.zeros(4)
        self.assertEqual(bridge.exchange(np.ones(4), uniform), (0., 0.))
        self.assertTrue(np.array_equal(uniform, np.zeros(4)))

    def test_invalid_overlapping_pairs_fail(self):
        with self.assertRaises(ValueError):
            PassiveBridge(4, [(0, 3), (0, 2)], 2., .1, 3.5)

    def test_only_the_stage3_solid_coordinates_change(self):
        base = SimpleNamespace(params=SimpleNamespace(flow=[.05, .004]),
                               evaluate=lambda y, s, r: np.zeros_like(y))
        model = SimpleNamespace(
            fluids={'SE': SimpleNamespace(temperature=lambda h: np.array([290., 276., 265.]))},
            slices=dict(hhex_r=slice(0, 1), chex=slice(1, 2), bed_r=slice(2, 3), solid_r=slice(3, 5)),
            masses=dict(hhex_r=1., chex=1., bed_r=1.), c={'cold_reservoir_K': 276.95},
            components={'chex': {'UA_W_K': 17.}})
        bridge = PassiveBridge(2, [(0, 1)], 2., .1, 3.5)
        kernel = MeteredKernel(base, model, 2, 4000., bridge)
        y = np.array([100., 20., 5., 0., -10.])
        for s in (1, 2, 4):
            self.assertTrue(np.array_equal(kernel.evaluate(y, s, 0.), np.zeros(5)))
        np.testing.assert_allclose(kernel.evaluate(y, 3, 0.), [0., 0., 0., -5.*bridge.G, 5.*bridge.G])
        self.assertEqual(kernel.rates[0, 2, 2], .004*(20.-5.))
        self.assertEqual(kernel.rates[1, 0, 2], 0.)

    def test_signed_thermostat_and_glycol_stock_are_not_the_same_metric(self):
        q = np.array([0., 0., 12., 15., 0., 0.])
        result = cold_ledger(q, reaction=10.5, cold_inventory=3., sensor=4., leak=.5)
        self.assertEqual(result['wall_minus_advective_minus_inventory_J'], 0.)
        self.assertEqual(result['wall_minus_reservoir_sensor_leak_J'], 0.)
        with self.assertRaisesRegex(ValueError, 'did not close'):
            cold_ledger(q, reaction=12., cold_inventory=3., sensor=4., leak=.5)


if __name__ == '__main__':
    unittest.main()
