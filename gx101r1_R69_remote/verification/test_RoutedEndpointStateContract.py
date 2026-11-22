import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Audit_HeatDriveECC_RoutedEndpointStateContract.m')


class RoutedEndpointStateContractTests(unittest.TestCase):
    def test_is_read_only_and_requires_two_routes(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn('SMA_SHEX_RoutedInventory', text)
        self.assertIn('SMA_HHEX_RoutedInventory', text)
        self.assertIn('not_an_OP_or_restart_state', text)
        self.assertIn('production_recovery_allowed', text)
        self.assertIn('stored_mass', text)
        self.assertIn('stored_energy', text)


if __name__ == '__main__':
    unittest.main()
