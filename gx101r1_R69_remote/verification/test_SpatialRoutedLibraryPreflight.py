import unittest
from pathlib import Path


ROOT = Path(__file__).parent
SOURCE = ROOT / 'simscape_SMA_routed_spatial' / '+ecc_sma_routed_spatial' / 'spatial_routed_inventory.ssc'
RUNNER = ROOT / 'Build_HeatDriveECC_SpatialRoutedLibraryPreflight.m'


class SpatialRoutedLibraryPreflightTests(unittest.TestCase):
    def test_uses_four_standard_pipe_cells(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertEqual(text.count('foundation.thermal_liquid.elements.pipe('), 4)
        self.assertIn('connect(cell_1.B, cell_2.A)', text)
        self.assertIn('connect(cell_4.B, B)', text)
        self.assertIn('T0 = cell_T0_1', text)
        for index in range(1, 5):
            self.assertIn(f'cell_p0_{index}', text)
            self.assertIn(f'cell_T0_{index}', text)
            self.assertIn(f'h_link_{index} = foundation.thermal.elements.conduction', text)
        self.assertNotIn('connect(H, cell_1.H)', text)
        self.assertIn("interface_th_cond = {1000,", text)
        self.assertIn('[A,H] : Side = left;', text)
        self.assertIn('B : Side = right;', text)
        self.assertIn('cold_temperature = {300,', text)
        self.assertIn('T_1 = {value=cold_temperature', text)
        self.assertIn('T_2 = {value=cold_temperature', text)
        self.assertIn('T_3 = {value=cold_temperature', text)
        self.assertIn('T_4 = {value=cold_temperature', text)

    def test_preflight_cannot_authorize_a_run(self):
        text = RUNNER.read_text(encoding='utf-8')
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'production_recovery_allowed', false", text)
        self.assertIn("'long_run_allowed', false", text)
        self.assertIn("'table4_eligible', false", text)


if __name__ == '__main__':
    unittest.main()
