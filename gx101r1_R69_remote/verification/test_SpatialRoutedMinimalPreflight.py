import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Build_HeatDriveECC_SpatialRoutedMinimalPreflight.m')


class SpatialRoutedMinimalPreflightTests(unittest.TestCase):
    def test_minimal_network_is_compile_only_and_closed(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'StopTime', '0'", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("result.liquid_ports_closed = true", text)
        self.assertIn("result.thermal_port_closed = true", text)
        self.assertIn("SMA_ThermalLiquidSettings", text)
        self.assertIn("'production_recovery_allowed', false", text)


if __name__ == '__main__':
    unittest.main()
