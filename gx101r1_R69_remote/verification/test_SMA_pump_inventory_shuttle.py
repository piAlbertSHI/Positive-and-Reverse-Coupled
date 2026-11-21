"""Test pressure headroom exclusion without assuming the observed temperature is a new solution."""
import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Analyze_HeatDriveECC_SMAPumpInventoryShuttle import pressure_box_separation


class PumpInventoryShuttleTest(unittest.TestCase):
    def setUp(self):
        T, p = np.array([300., 400.]), np.array([1e5, 2e5])
        values = 1000.-.6*(T[:, None]-300.)+1e-5*(p[None, :]-1e5)
        self.density = RegularGridInterpolator((T, p), values, bounds_error=True)
        self.volume = np.array([1e-6, 2e-6])
        self.box = (1e5, 2e5)

    def test_independent_pressure_extremes_cannot_cover_a_large_temperature_stroke(self):
        states = np.array([[310., 320.], [380., 390.]])
        bound = pressure_box_separation(self.density, states, self.volume, self.box)
        self.assertTrue(bound['positive_gap_excludes_constant_mass_at_these_measured_temperatures'])
        self.assertAlmostEqual(bound['cold_minimum_minus_hot_maximum_kg'], 41.*sum(self.volume), places=14)

    def test_overlapping_mass_ranges_do_not_prove_a_pressure_only_fix(self):
        states = np.array([[310., 320.], [310.1, 320.1]])
        bound = pressure_box_separation(self.density, states, self.volume, self.box)
        self.assertFalse(bound['positive_gap_excludes_constant_mass_at_these_measured_temperatures'])
        self.assertLess(bound['cold_minimum_minus_hot_maximum_kg'], 0.)

    def test_no_eos_extrapolation_or_wrong_pressure_monotonicity(self):
        states = np.array([[310., 320.], [380., 390.]])
        with self.assertRaises(ValueError):
            pressure_box_separation(self.density, states, self.volume, (1e5, 3e5))
        rho = RegularGridInterpolator(self.density.grid, self.density.values[:, ::-1])
        with self.assertRaises(ValueError):
            pressure_box_separation(rho, states, self.volume, self.box)
