import unittest

import numpy as np

from Analyze_HeatDriveECC_SharedInventoryTransfer import density_partition


class InventoryTransferTests(unittest.TestCase):
    def test_sequential_EOS_split_is_an_exact_identity(self):
        def density(points):
            return 1000-.5*(points[:, 0]-300)+1e-6*(points[:, 1]-8e5)
        r = density_partition(density, 1e-6, 300, 8e5, 380, 9e5)
        self.assertAlmostEqual(r["temperature_contribution_kg"], -40e-6)
        self.assertAlmostEqual(r["pressure_contribution_kg"], .1e-6)
        self.assertAlmostEqual(r["total_EOS_change_kg"],
            r["temperature_contribution_kg"]+r["pressure_contribution_kg"])

    def test_temperature_independent_density_has_no_thermal_inventory_release(self):
        def density(points):
            return 1000+1e-6*(points[:, 1]-8e5)
        r = density_partition(density, 1e-6, 300, 8e5, 380, 8e5)
        self.assertEqual(r["temperature_contribution_kg"], 0)
        self.assertEqual(r["total_EOS_change_kg"], 0)

    def test_invalid_volume_and_nonfinite_coordinates_rejected(self):
        table = lambda points: np.full(len(points), 1000.)
        with self.assertRaises(ValueError):
            density_partition(table, 0, 300, 8e5, 380, 8e5)
        with self.assertRaises(ValueError):
            density_partition(table, 1e-6, 300, np.nan, 380, 8e5)


if __name__ == "__main__":
    unittest.main()
