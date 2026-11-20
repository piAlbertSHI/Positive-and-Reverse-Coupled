import unittest

from Review_HeatDriveECC_PhaseDoseReference import frozen_unload_bound


class FrozenUnloadBoundTest(unittest.TestCase):
    contract = {
        'nodes': 3,
        'geometry': dict(L_a_m=1., L_r_m=1., S_a_m2=1., S_r_m2=1.),
        'materials': {
            'SMA': dict(E_m_Pa=1000., epsilon_T=.1),
            'SE': dict(E_m_Pa=1000., epsilon_T=.1, T_As_K=270., T_Ms_K=260., C_A_Pa_per_K=10.),
        },
    }

    def test_crossing_accounts_for_lost_compression_not_current_stress(self):
        args = ([1., 1., 1.], [.3, .2, 0.], [268., 271., 267.], self.contract, .01)
        signed = frozen_unload_bound(*args, 'bilateral_signed')
        tensile = frozen_unload_bound(*args, 'unilateral_tension')
        self.assertEqual(signed['node_count'], 1)
        self.assertEqual(signed['worst']['node_zero_based'], 0)
        self.assertAlmostEqual(signed['worst']['optimistic_crossing_stress_Pa'], -3.5)
        self.assertAlmostEqual(signed['worst']['minimum_conditional_warming_K'], 1.55)
        self.assertEqual(tensile['node_count'], 1)
        self.assertAlmostEqual(tensile['worst']['minimum_conditional_warming_K'], 1.9)

    def test_positive_drive_is_not_a_guarantee_of_a_release(self):
        ok = frozen_unload_bound([1.]*3, [.3, 0., 0.], [271.]*3, self.contract, .01, 'bilateral_signed')
        self.assertEqual(ok, dict(node_count=0, nodes=[], worst=None))

    def test_preserves_original_phase_domain(self):
        with self.assertRaisesRegex(ValueError, 'original phase domain'):
            frozen_unload_bound([1.]*3, [1.01, 0., 0.], [271.]*3, self.contract, .01, 'bilateral_signed')


if __name__ == '__main__':
    unittest.main()
