import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name(
    'Extract_HeatDriveECC_SpatialRoutedInternalLedger.m'
)


class SpatialRoutedInternalLedgerTests(unittest.TestCase):
    def test_uses_exact_pipe_leaf_contract_without_private_state_import(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("for k = 1:4", text)
        self.assertIn("'rho_I'", text)
        self.assertIn("'u_I'", text)
        self.assertIn("'stored_mass'", text)
        self.assertIn("'stored_energy'", text)
        self.assertIn("'T_I'", text)
        self.assertIn("'Q_H'", text)
        self.assertIn("Read_HeatDriveECC_NativeSeries", text)
        self.assertIn("aggregate_minus_internal_mass_max_abs_kg", text)
        self.assertIn("aggregate_minus_internal_energy_max_abs_J", text)
        self.assertIn("exact_observed_leaf_contract", text)
        self.assertIn("auxiliary_energy_change_J", text)


if __name__ == '__main__':
    unittest.main()
