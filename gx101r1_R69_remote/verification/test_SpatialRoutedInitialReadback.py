import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Run_HeatDriveECC_SpatialRoutedInitialReadback.m')


class SpatialRoutedInitialReadbackTests(unittest.TestCase):
    def test_only_zero_duration_readback_is_allowed(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'StopTime', '0'", text)
        self.assertIn("result.simulation_calls = 1", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("stored_mass", text)
        self.assertIn("stored_energy", text)


if __name__ == '__main__':
    unittest.main()
