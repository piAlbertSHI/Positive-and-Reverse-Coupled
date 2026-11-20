import unittest

import numpy as np

from Analyze_HeatDriveECC_SMARoutedC3PhaseMargin import frozen_forward_limit, sma_stress


class SMAForwardMarginTests(unittest.TestCase):
    def setUp(self):
        self.o = {
            'geometry': dict(S_r_m2=1., S_a_m2=1., L_r_m=1., L_a_m=1.),
            'material': {
                'SMA': dict(T_As_K=320., T_Ms_K=310., C_M_Pa_per_K=1., epsilon_T=0., E_m_Pa=2.),
                'SE': dict(epsilon_T=0., E_m_Pa=2.),
            },
        }

    def test_zero_drive_ceiling_and_conditional_cooling(self):
        r = frozen_forward_limit(np.array([313.,312.]), np.array([.2,.2]), 0., self.o, .99)
        self.assertAlmostEqual(r['frozen_equilibrium_mean_xM'], .75)
        self.assertAlmostEqual(r['conditional_uniform_solid_cooling_to_target_K'], 2.8)
        self.assertFalse(r['measured_state_modified'])

    def test_warm_snapshot_cannot_reverse_existing_forward_phase(self):
        r = frozen_forward_limit(np.array([332.,334.]), np.array([.72,.97]), .2, self.o, .8)
        self.assertAlmostEqual(r['frozen_equilibrium_mean_xM'], .845)
        self.assertEqual(r['conditional_uniform_solid_cooling_to_target_K'], 0.)

    def test_coupled_stress_reduction_limits_progress(self):
        self.o['material']['SMA']['epsilon_T'] = 2.
        r = frozen_forward_limit(np.array([315.]), np.array([.2]), 0., self.o, .9)
        x = r['frozen_equilibrium_mean_xM']
        self.assertAlmostEqual(x, 7/12)
        self.assertAlmostEqual(x, (5+sma_stress(x, 0., self.o))/10)
        self.assertLess(x, (5+sma_stress(.2, 0., self.o))/10)


if __name__=='__main__':
    unittest.main()
