import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Run_HeatDriveECC_SpatialRoutedFlowShort.m')


class SpatialRoutedFlowShortTests(unittest.TestCase):
    def test_short_segment_uses_external_sensors_and_no_state_import(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'StopTime', '0.2'", text)
        self.assertIn("Flow Rate Sensor (TL)", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("mass_balance_residual_kg", text)
        self.assertIn("energy_balance_without_H_residual_J", text)


if __name__ == '__main__':
    unittest.main()
