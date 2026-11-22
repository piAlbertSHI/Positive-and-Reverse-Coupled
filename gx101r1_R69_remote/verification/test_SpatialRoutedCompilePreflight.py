import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Build_HeatDriveECC_SpatialRoutedCompilePreflight.m')


class SpatialRoutedCompilePreflightTests(unittest.TestCase):
    def test_compile_preflight_never_advances_or_restores_state(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'compile_requested', true", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("'SimulationCommand', 'update'", text)
        self.assertNotIn("set_param(model, 'SimulationCommand', 'start')", text)
        self.assertIn("'production_recovery_allowed', false", text)


if __name__ == '__main__':
    unittest.main()
