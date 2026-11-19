import unittest

import numpy as np

from Prepare_HeatDriveECC_SEHHEXSyncFixture import backward_euler
from Review_HeatDriveECC_SEHHEXWaveRejection import balance


class HHEXBackwardEulerTests(unittest.TestCase):
    def test_right_endpoint_exchange_and_unique_storage(self):
        wall=np.array([[323.,300.,303.],[305.,295.,303.],[302.,311.,303.]])
        conductance=np.array([978.,54.,9779.]); C=363.8; dt=.001
        temperature, flows=backward_euler(303.,wall,conductance,C,dt)
        self.assertEqual(temperature[0],303.)
        np.testing.assert_allclose(C*np.diff(temperature),-dt*flows[1:].sum(axis=1),atol=3e-11,rtol=0)
        self.assertFalse(np.allclose(C*np.diff(temperature),-dt*flows[:-1].sum(axis=1)))

    def test_equilibrium_is_preserved_without_adding_a_second_capacity(self):
        wall=np.ones((10,3))*310.
        temperature, flows=backward_euler(310.,wall,np.ones(3)*1000.,363.8,.001)
        np.testing.assert_array_equal(temperature,np.full(10,310.))
        np.testing.assert_array_equal(flows,np.zeros_like(wall))

    def test_invalid_capacity_and_nonfinite_forcing_are_rejected(self):
        with self.assertRaises(ValueError):backward_euler(300.,np.array([[301.],[302.]]),np.array([10.]),0.,.001)
        with self.assertRaises(ValueError):backward_euler(300.,np.array([[301.],[np.nan]]),np.array([10.]),363.8,.001)

    def test_interface_readback_counts_only_right_endpoint_exchange(self):
        t = np.array([0., .5, 1.])
        temperature = np.array([303., 302.5, 303.])
        heat = np.array([[100., 200., 300.], [3., 1., -2.], [1., -3., 0.]])
        delta, result = balance(t, temperature, heat, 2., [0, 1, 2])
        np.testing.assert_array_equal(delta, np.zeros(2))
        self.assertEqual(result['max_absolute_prefix_residual_J'], 0.)
        self.assertEqual(result['phases'][0]['exchange_J_by_SMA_SE_ambient'], [1.5, .5, -1.])

    def test_opposite_phase_errors_are_not_hidden_by_total(self):
        t = np.array([0., .25, .5])
        heat = np.array([[0., 0., 0.], [4., 0., 0.], [-4., 0., 0.]])
        _, result = balance(t, np.full(3, 300.), heat, 2., [0, 1, 2])
        self.assertEqual(result['net_residual_J'], 0.)
        self.assertEqual(result['max_absolute_prefix_residual_J'], 1.)
        self.assertEqual(result['absolute_step_residual_sum_J'], 2.)
        self.assertEqual([p['net_residual_J'] for p in result['phases']], [1., -1.])
