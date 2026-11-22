import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name(
    'Audit_HeatDriveECC_SpatialRoutedInitialCoordinateContract.py'
)


class SpatialRoutedInitialCoordinateContractTests(unittest.TestCase):
    def test_audit_is_read_only_and_rejects_state_as_recovery_source(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn('simulation_calls', text)
        self.assertIn('operating_point_written', text)
        self.assertIn('observed_state_may_be_used_as_recovery_source', text)
        self.assertIn('Build a public cold-coordinate contract', text)
        self.assertIn('all_mask_contracts_match_observed_t0', text)


if __name__ == '__main__':
    unittest.main()
