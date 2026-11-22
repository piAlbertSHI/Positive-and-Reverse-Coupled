import unittest
from pathlib import Path


ROOT = Path(__file__).parent
ROUTE = ROOT / 'simscape_SMA_routed_cell' / '+ecc_sma_routed_cell' / 'spatial_routed_inventory.ssc'
CELL = ROOT / 'simscape_SMA_routed_cell' / '+ecc_sma_routed_cell' / 'spatial_chamber_cell.ssc'
RUNNER = ROOT / 'Build_HeatDriveECC_SpatialRoutedCellLibraryPreflight.m'


class SpatialRoutedCellLibraryPreflightTests(unittest.TestCase):
    def test_composes_four_square_cells_with_finite_h_links(self):
        route = ROUTE.read_text(encoding='utf-8')
        cell = CELL.read_text(encoding='utf-8')
        runner = RUNNER.read_text(encoding='utf-8')
        self.assertEqual(route.count('spatial_chamber_cell('), 4)
        self.assertEqual(route.count('foundation.thermal.elements.conduction('), 4)
        self.assertIn('connect(h_link_1.B,cell_1.H)', route)
        self.assertIn('der(stored_energy)', cell)
        self.assertIn('mass_initial', cell)
        self.assertIn('energy_initial', cell)
        self.assertIn('Q_H == heat_transfer_coeff*(H.T-T_I)', cell)
        self.assertIn('cell_mass_initial', route)
        self.assertIn('cell_energy_initial', route)
        self.assertIn("'simulation_calls',0", runner.replace(' ', ''))
        self.assertIn("'production_recovery_allowed',false", runner.replace(' ', ''))


if __name__ == '__main__':
    unittest.main()
