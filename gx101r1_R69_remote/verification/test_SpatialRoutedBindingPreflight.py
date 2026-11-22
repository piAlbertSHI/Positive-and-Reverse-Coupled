import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Build_HeatDriveECC_SpatialRoutedBindingPreflight.m')


class SpatialRoutedBindingPreflightTests(unittest.TestCase):
    def test_binding_is_fresh_and_simulation_free(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("assert(~isfolder(output_root)", text)
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("replace_block", text)
        self.assertIn("Export_HeatDriveECC_TLConnectivity", text)
        self.assertIn("'production_recovery_allowed', false", text)


if __name__ == '__main__':
    unittest.main()
