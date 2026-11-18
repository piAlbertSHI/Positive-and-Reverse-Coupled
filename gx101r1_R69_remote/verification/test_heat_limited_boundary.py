import unittest
from pathlib import Path

import numpy as np

from Review_HeatDriveECC_HeatLimitedBoundary import checked_ledger, endpoint, sma_half, se_dwell
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_HeatLimitedComponent import fixture
from Run_HeatDriveECC_MechanicalMatrix import read


class BoundaryReadbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, _, inputs = fixture()
        cls.model = reconstruct(read(Path(inputs['contract_path'])))

    def test_endpoint_does_not_retime_or_pick_duplicate(self):
        data = dict(time_s=np.array([0., 1.]), diagnostic_coordinates_NOT_OP=np.array([[2.], [3.]]))
        np.testing.assert_array_equal(endpoint(data, 1.), [3.])
        with self.assertRaises(ValueError): endpoint(data, 1.+1e-12)
        data['time_s'] = np.array([1., 1.])
        with self.assertRaises(ValueError): endpoint(data, 1.)

    def test_budget_not_relaxed_and_nonfinite_rejected(self):
        self.assertEqual(checked_ledger({'a': 1., 'b': 2., 'q': 3.}, ('a', 'b'), 'q')['endpoint_balance_residual_J'], 0.)
        for value in (3.1, float('nan')):
            with self.assertRaises(ValueError): checked_ledger({'a': value, 'q': 3.}, ('a',), 'q')

    def test_half_cycle_inactive_exchangers_and_mechanical_sign(self):
        model = self.model
        s = model.slices; first = model.initial_state(); last = first.copy()
        last[s['hhex_a']] += 2.
        self.assertEqual(sma_half(model, first, last, 5., True)['active_water_storage_change_J'], 0.)
        last = first.copy(); last[s['ledgers']][5] = 2.; last[s['solid_a']][0] += 2.
        row = sma_half(model, first, last, 5., True)
        self.assertEqual(row['minus_SMA_mechanical_work_J'], -2.)
        self.assertEqual(row['endpoint_balance_residual_J'], 0.)

    def test_flow_off_internal_heat_cancels(self):
        model = self.model
        first = model.initial_state(); last = first.copy()
        last[model.slices['solid_r']][0] += .5
        last[model.slices['bed_r']][0] -= .5
        self.assertEqual(se_dwell(model, first, last)['endpoint_balance_residual_J'], 0.)

    def test_cooling_includes_shared_inactive_SE_exchanger(self):
        model = self.model; s, c = model.slices, model.c
        first = model.initial_state(); last = first.copy()
        leak = c['chex_leak_UA_W_K']*(c['ambient_K']-c['cold_reservoir_K'])*5.
        last[s['hhex_r']] += 1.; last[s['ledgers']][1] = 1.+leak
        row = sma_half(model, first, last, 5., False)
        self.assertEqual(row['inactive_SE_HHEX_storage_change_J'], 1.)
        self.assertEqual(row['endpoint_balance_residual_J'], 0.)


if __name__ == '__main__': unittest.main()
