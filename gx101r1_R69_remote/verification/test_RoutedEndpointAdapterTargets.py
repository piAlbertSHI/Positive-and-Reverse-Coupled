import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Build_HeatDriveECC_RoutedEndpointAdapterTargets.m')


class RoutedEndpointAdapterTargetTests(unittest.TestCase):
    def test_mapping_is_public_and_non_recovery(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn('simulation_calls\', 0', text)
        self.assertIn('model_operating_point_imported\', false', text)
        self.assertIn('SMA_SHEX_RoutedInventory', text)
        self.assertIn('SMA_HHEX_RoutedInventory', text)
        self.assertIn('stored_mass', text)
        self.assertIn('stored_energy', text)
        self.assertIn('production_recovery_allowed\', false', text)


if __name__ == '__main__':
    unittest.main()
