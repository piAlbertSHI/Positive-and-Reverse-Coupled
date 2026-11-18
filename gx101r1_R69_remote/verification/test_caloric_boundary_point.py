import copy
import unittest

import numpy as np

from Prepare_HeatDriveECC_CaloricBoundaryPoint import BASE, ambient_cold_contract, invariant_projection, validate_family, inventory_attribution
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Run_HeatDriveECC_CaloricBoundaryPoint import saved_budget, thermal_pair_pass
from Run_HeatDriveECC_MechanicalMatrix import read


class BoundaryPointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = read(BASE)
        cls.contract = ambient_cold_contract(cls.base)
        cls.model, cls.initial_error = validate_family(cls.base, cls.contract)

    def test_only_cold_role_changes_and_original_untouched(self):
        original = copy.deepcopy(self.base)
        candidate = ambient_cold_contract(self.base)
        self.assertEqual(self.base, original)
        self.assertEqual(invariant_projection(self.base), invariant_projection(candidate))
        self.assertEqual(candidate['cold_reservoir_K'], self.base['ambient_K'])
        self.assertLessEqual(self.initial_error, 1e-10)
        self.assertEqual(candidate['initial']['solid_r_T_K'], self.base['initial']['solid_r_T_K'])
        self.assertEqual(candidate['initial']['phase_r'], self.base['initial']['phase_r'])

    def test_unregistered_mass_geometry_or_material_change_rejected(self):
        for key in ('solid_mass_kg', 'kinetics', 'geometry'):
            changed = copy.deepcopy(self.contract)
            first = next(iter(changed[key])); changed[key][first] *= 1.001
            with self.assertRaises(ValueError): validate_family(self.base, changed)

    def test_wrong_initial_role_or_arbitrary_reservoir_rejected(self):
        for key in ('cold_reservoir_K', 'ambient_K'):
            changed = copy.deepcopy(self.contract); changed[key] += .1
            with self.assertRaises(ValueError): validate_family(self.base, changed)
        changed = copy.deepcopy(self.contract); changed['initial']['buffer_T_K'][0] += .1
        with self.assertRaises(ValueError): validate_family(self.base, changed)

    def test_independent_budget_does_not_omit_external_source(self):
        model = self.model; initial = model.initial_state(); grid = np.array([initial.copy()])
        self.assertEqual(saved_budget(model, grid, independent_energy(model, initial))['independent_saved_energy_max_J'], 0.)
        grid[0, model.slices['cold_reservoir_heat']] += 1.
        with self.assertRaises(ValueError): saved_budget(model, grid, independent_energy(model, initial))

    def test_periodicity_does_not_confuse_unmeasured_or_failed_pairs(self):
        self.assertFalse(thermal_pair_pass(None, None))
        drift = {'sampled_thermal_periodic_subset_pass': True}
        self.assertFalse(thermal_pair_pass(drift, None))
        self.assertFalse(thermal_pair_pass(drift, {'max_phase_difference': .0002}))
        self.assertTrue(thermal_pair_pass(drift, {'max_phase_difference': .0001}))
        self.assertFalse(thermal_pair_pass({'sampled_thermal_periodic_subset_pass': False}, {'max_phase_difference': 0.}))

    def test_water_compensator_is_not_all_three_buffers(self):
        rows, evidence = inventory_attribution(self.base)
        self.assertEqual(len(rows), 10)
        self.assertEqual(evidence['duplicate_native_paths'], 0)
        self.assertEqual(evidence['means_J']['water_side_compensator_J'], 0.)
        self.assertAlmostEqual(evidence['means_J']['water_total_J'], 6967.538479589694, places=8)
        self.assertAlmostEqual(evidence['fluid_over_solid_volume_ratios']['SMA'], .75)
        self.assertAlmostEqual(evidence['fluid_over_solid_volume_ratios']['SE'], .42)

    def test_fresh_case_has_no_thermal_or_ledger_import(self):
        model = self.model; y = model.initial_state()
        self.assertEqual(float(y[model.slices['cold_reservoir_heat']][0]), 0.)
        np.testing.assert_array_equal(y[model.slices['ledgers']], 0.)
        np.testing.assert_allclose(model.unpack(y)['buffer_T'], self.contract['initial']['buffer_T_K'], rtol=0, atol=1e-10)
        for stage in (1, 2, 3, 4):
            unchanged = y.copy(); derivative, _, _ = model.evaluate(y, stage)
            np.testing.assert_array_equal(y, unchanged)
            self.assertTrue(np.isfinite(derivative).all())


if __name__ == '__main__': unittest.main()
