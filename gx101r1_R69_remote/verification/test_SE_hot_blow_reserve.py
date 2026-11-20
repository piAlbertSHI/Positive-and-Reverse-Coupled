import unittest

import numpy as np

from Audit_HeatDriveECC_SEHotBlowReserve import END, N, START, compare_reserve


class SEHotBlowReserveTest(unittest.TestCase):
    def test_extractable_wall_heat_is_a_budget_not_any_added_energy(self):
        t = .001*np.arange(END-START+1)
        q = np.zeros((len(t), N))
        wall = -2.*np.ones_like(q)
        T = 290.-2.*t[:, None]+np.zeros_like(q)
        bounds = dict(initial_temperature_K=T[-1].tolist(),
                      greatest_cumulative_sampled_heat_J=np.zeros(N).tolist(),
                      energy_required_at_zero_tension_J=np.r_[1., 4., np.zeros(N-2)].tolist())
        r = compare_reserve(T, q, wall, t, 1., bounds)
        self.assertAlmostEqual(r['signed_wall_heat_into_SE_stage2_J'], -2.*t[-1]*N)
        self.assertEqual([x['passes_energy_availability_only'] for x in r['heat_affected_nodes']], [True, False])
        self.assertFalse(r['all_heat_affected_nodes_have_sufficient_observed_stage2_wall_removal'])
        with self.assertRaisesRegex(ValueError, 'ledgers disagree'):
            compare_reserve(T, q, -wall, t, 1., bounds)


if __name__ == '__main__':
    unittest.main()
