from types import SimpleNamespace
import unittest

import numpy as np

from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid
from Run_HeatDriveECC_SEFiniteRegenerator import SealedStock, StockModel


class FiniteRegeneratorTest(unittest.TestCase):
    def setUp(self):
        glycol = CaloricFluid([250., 300., 350.], [3700.]*3, [.5]*3, 1040.)
        c = dict(materials={
            'SMA': dict(E_m_Pa=100., epsilon_T=.03),
            'SE': dict(E_m_Pa=100., epsilon_T=.03, T_As_K=268.15, T_Ms_K=258.15, C_A_Pa_per_K=10.)},
            geometry=dict(L_a_m=1., L_r_m=1., S_a_m2=1., S_r_m2=1.))
        design = dict(usable_capacity_J=70., smooth_capacity_band_J=1., initial_temperature_K=303.15,
            sealed_fluid_mass_kg=.003, charge_conductance_total_W_K=2.,
            discharge_drive_width_Pa=1., discharge_conductance_per_node_W_K=.12)
        self.stock = SealedStock(SimpleNamespace(c=c, n=4, fluids={'SE':glycol}), design, .01)
        self.xa = np.ones(4)
        self.xr = np.array([.25, .005, .14, .02])

    def test_charge_from_hot_cells_only_while_space_remains(self):
        temperatures = np.array([320., 301., 340., 285.])
        q, charge, entropy = self.stock.solid_rates(0., temperatures, self.xa, self.xr, 1, 'charge_and_recover')
        np.testing.assert_allclose(q, [-8.425, 0., -18.425, 0.])
        self.assertEqual(charge, -q.sum())
        self.assertGreater(entropy, 0.)
        for E, arm in ((70., 'charge_and_recover'), (0., 'reference')):
            self.assertFalse(self.stock.solid_rates(E, temperatures, self.xa, self.xr, 1, arm)[0].any())

    def test_recovery_requires_earned_credit_and_an_unready_cell_with_low_drive(self):
        temperatures = np.array([260., 260., 284., 317.])
        q, discharge, entropy = self.stock.solid_rates(20., temperatures, self.xa, self.xr, 3, 'charge_and_recover')
        self.assertGreater(q[0], 0.)
        self.assertFalse(q[1:].any())
        self.assertEqual(discharge, -q.sum())
        self.assertGreater(entropy, 0.)
        for E, stage, arm in ((0., 3, 'charge_and_recover'), (20., 3, 'charge_only'),
                              (20., 2, 'charge_and_recover'), (20., 4, 'charge_and_recover')):
            self.assertFalse(self.stock.solid_rates(E, temperatures, self.xa, self.xr, stage, arm)[0].any())
        with self.assertRaisesRegex(ValueError, 'left the preregistered domain'):
            self.stock.solid_rates(-.1, temperatures, self.xa, self.xr, 3, 'charge_and_recover')

    def test_storage_completes_unmodified_plant_energy_ledger(self):
        base = SimpleNamespace(slices={}, c={}, capacities={}, initial_state=lambda: np.array([11., 8.]),
            balance=lambda y, y0: dict(net_energy_residual_J=float((y-y0).sum())))
        model = StockModel(base)
        self.assertTrue(np.array_equal(model.initial_state(), [11., 8., 0.]))
        self.assertEqual(model.balance(np.array([8., 7., 4.]), model.initial_state())['net_energy_residual_J'], 0.)


if __name__ == '__main__':
    unittest.main()
