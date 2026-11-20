import unittest

import numpy as np

from Analyze_HeatDriveECC_SEForceHeatWindow import COMPONENT_PROFILE_NAMES, heat_screen, replay_zero, reverse_rate


class SEForceHeatWindowTest(unittest.TestCase):
    r = dict(T_As_K=268.15, T_Ms_K=258.15, C_A_Pa_per_K=7.6e6, C_M_Pa_per_K=7.3e6, E_m_Pa=30e9,
             epsilon_T=.03, rho_kg_per_m3=6500., cp_J_per_kgK=500., Delta_h_J_per_kg=10000.)
    c = dict(rate_r_stage3_unload_1_per_s=8., max_rate_1_per_s=80., drive_width_r_Pa=.5e6,
             phase_front_smoothing_1_per_s=0., se_unload_assist_Pa=0., se_unloading_work_J_per_kg=0.)

    def test_node_must_reach_temperature_surface_with_available_heat(self):
        u = np.array([[[0., 0.], [4., 13.], [3., 11.]], [[0., 0.], [4.1, 13.3], [3.1, 11.1]]])
        result = heat_screen(np.array([276., 276.]), np.ones(2), u, 1., 20., self.r, .01)
        self.assertEqual(result['nodes_without_enough_heat'], [0])
        self.assertAlmostEqual(result['greatest_deficit_J'], 7.75)
        self.assertEqual(result['greatest_cumulative_sampled_heat_J'], [4.1, 13.3])
        self.assertAlmostEqual(result['conditioned_lowest_possible_phase_floor_lower_bound'], (268.15-276.-4.1+20.)/30.)

    def test_zero_tension_cannot_be_worse_than_a_positive_tensile_stress_at_constant_state(self):
        x, T = np.array([.5, .7]), np.array([273., 265.])
        self.assertTrue(np.all(reverse_rate(x, T, self.r, self.c, 0.) <= reverse_rate(x, T, self.r, self.c, 120e6)))

    def test_fixed_temperature_can_make_false_readiness_without_reverse_latent_heat(self):
        t = np.arange(1001)*.001
        options = dict(geometry=dict(S_a_m2=2e-5, L_a_m=.8, S_r_m2=1e-5, L_r_m=.4),
                       constitutive=self.c, material={'SMA': self.r, 'SE': self.r})
        record = dict(time=t, temp=np.full((len(t),2),277.), x=np.ones((len(t),2)), options=options)
        reports, _ = replay_zero(record, np.zeros((2,len(t),2)), 1., 20., .01, 4)
        fixed, left, right = [reports[n] for n in COMPONENT_PROFILE_NAMES]
        self.assertIsNotNone(fixed['first_all_node_ready_s'])
        self.assertIsNone(left['first_all_node_ready_s'])
        self.assertEqual(left, right)
        self.assertGreater(left['final_max_phase'], .35)


if __name__ == '__main__':
    unittest.main()
