import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name(
    'Run_HeatDriveECC_SpatialRoutedThermalBoundaryPreflight.m'
)


class SpatialRoutedThermalBoundaryPreflightTests(unittest.TestCase):
    def test_compares_three_h_boundary_contracts_without_state_or_time_advance(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'controlled_temperature'", text)
        self.assertIn("'open_H'", text)
        self.assertIn("'auxiliary_thermal_mass'", text)
        self.assertIn("'StopTime', '0'", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("'physical_time_advanced', false", text)
        self.assertIn("auxiliary_capacity", text)
        self.assertIn("thermal_port_contract", text)


if __name__ == '__main__':
    unittest.main()
