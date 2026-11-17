"""Analytic energy/phase oracles and parity with the frozen SE reverse law."""
import copy
import unittest

import numpy as np

from Reference_HeatDriveECC_CaloricCoupling import reduced_phase_rates
from Reference_HeatDriveECC_HeatLimitedPhase import ZeroForceSECell
from Run_HeatDriveECC_HeatLimitedComponent import fixture, solve_component
from Run_HeatDriveECC_MechanicalMatrix import read
from pathlib import Path


class HeatLimitedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cell, cls.heat, cls.inputs = fixture()
        cls.contract = read(Path(cls.inputs['contract_path']))

    def test_reverse_rate_equals_existing_stage3_SE_rhs(self):
        c, cell = self.contract, self.cell
        for t in (250., 264.54, 268.15, 290.):
            for x in (0., .1, .36, 1.):
                expected = reduced_phase_rates(np.asarray([303.15]), np.asarray([t]),
                    np.ones(1), np.asarray([x]), dict(sigma_a_Pa=0., sigma_r_Pa=0.),
                    c['materials'], c['kinetics'], 3)[1][0]
                self.assertEqual(float(cell.reverse_rate(t, x)), expected)

    def test_linear_energy_invariant_without_residual_feedback(self):
        cell = self.cell; weights = np.asarray([-cell.mass*cell.latent, 1., -1.])
        for heat in (0., self.heat, 2*self.heat):
            rate = cell.rhs(0., cell.initial_state(), heat)
            self.assertLess(abs(weights@rate), 1e-15)
            self.assertEqual(rate[2], heat)

    def test_exact_temperature_elimination_and_head_identity(self):
        cell = self.cell
        for t in (0., .02, 3.5):
            for x in (.05, .2, cell.x0):
                temperature = cell.exact_energy_temperature(t, x, self.heat)
                state = np.asarray([x, cell.mass*cell.cp*(temperature-303.15), self.heat*t])
                self.assertLess(abs(float(cell.energy_residual(state))), 1e-12)
                self.assertLess(abs(float(temperature-cell.surface(x)-cell.exact_head_identity(t, x, self.heat))), 1e-12)

    def test_no_heat_terminal_is_not_a_state_projection(self):
        cell = self.cell; before = cell.initial_state().copy()
        expected = cell.x0-(cell.t0-cell.surface(cell.x0))/cell.B
        self.assertEqual(cell.no_heat_asymptote(), expected)
        np.testing.assert_array_equal(before, cell.initial_state())
        stable = ZeroForceSECell(cell.material, cell.mass, cell.width, cell.rate, 250., .36)
        self.assertEqual(stable.no_heat_asymptote(), .36)
        hot = ZeroForceSECell(cell.material, cell.mass, cell.width, cell.rate, 310., .36)
        self.assertEqual(hot.no_heat_asymptote(), 0.)

    def test_heat_following_rate_follows_the_first_law_not_kinetic_scale(self):
        cell = self.cell
        for factor in (.25, 1., 4.):
            varied = ZeroForceSECell(cell.material, cell.mass, cell.width, cell.rate*factor, cell.t0, cell.x0)
            self.assertEqual(varied.heat_following_rate(self.heat), cell.heat_following_rate(self.heat))
        self.assertAlmostEqual(cell.heat_following_rate(self.heat), -.019560958474263954, places=14)

    def test_short_physical_coordinate_solution_matches_eliminated_equation(self):
        _, values, reference, row = solve_component(self.cell, self.heat, .02, 21)
        self.assertLess(row['cross_form_phase_max'], 1e-7)
        self.assertLess(row['cross_form_temperature_max_K'], 1e-5)
        self.assertLess(row['physical_energy_residual_max_J'], 1e-9)
        self.assertTrue(np.all(np.diff(values[:, 0]) <= 1e-12))
        self.assertEqual(len(reference), 101)

    def test_fast_surface_boundary_layer_has_declared_submillisecond_observations(self):
        clock, _, _, _ = solve_component(self.cell, self.heat, .05, 6)
        np.testing.assert_array_equal(clock[:101], np.linspace(0., .02, 101))
        self.assertEqual(clock[-1], .05)
        self.assertTrue(np.all(np.diff(clock) > 0))

    def test_no_heat_short_run_reaches_the_analytic_residual_not_zero(self):
        _, values, _, row = solve_component(self.cell, 0., .05, 6)
        self.assertAlmostEqual(values[-1, 0], self.cell.no_heat_asymptote(), places=8)
        self.assertGreater(values[-1, 0], .35)
        self.assertLess(row['physical_energy_residual_max_J'], 1e-9)

    def test_invalid_material_and_forcing_do_not_get_floored(self):
        cell = self.cell
        for mass, width, rate in ((0., cell.width, cell.rate), (cell.mass, -1., cell.rate), (cell.mass, cell.width, 0.)):
            with self.assertRaises(ValueError): ZeroForceSECell(cell.material, mass, width, rate, cell.t0, cell.x0)
        with self.assertRaises(ValueError): cell.rhs(0., cell.initial_state(), -.1)
        with self.assertRaises(ValueError): ZeroForceSECell(cell.material, cell.mass, cell.width, cell.rate, cell.t0, 1.1)
        changed = copy.deepcopy(cell.material); changed['cp_J_per_kgK'] = -1
        with self.assertRaises(ValueError): ZeroForceSECell(changed, cell.mass, cell.width, cell.rate, cell.t0, cell.x0)

    def test_snapshot_is_declared_actual_local_evidence_not_a_system_restart(self):
        point = self.inputs['source_observed_endpoint']
        self.assertEqual(point['time_s'], 18.5); self.assertEqual(point['zero_based_SE_cell'], 20)
        self.assertEqual(point['SE_stress_MPa'], 0)
        self.assertEqual(self.cell.initial_state().shape, (3,))


if __name__ == '__main__': unittest.main()
