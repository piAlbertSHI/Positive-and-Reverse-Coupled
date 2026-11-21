import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Run_HeatDriveECC_HHEXPipeWrapFixture import comparison, matched_geometry, program, quiescent_first_sample


class HHEXWrapTest(unittest.TestCase):
    def forcing(self):
        clock=np.arange(10000,20001)*.001
        mdot=np.r_[0.,np.full(10000,.05)]
        T=300.+np.linspace(0.,20.,clock.size)
        p=850000.
        phi=mdot*(4000*T+p/1000.)
        t=np.array([290.,330.,390.]);grid=(t,np.array([800000.,900000.]))
        tab={'u':RegularGridInterpolator(grid,4000.*np.tile(t[:,None],(1,2))),
             'rho':RegularGridInterpolator(grid,np.full((3,2),1000.))}
        return clock,mdot,phi,T,tab,p,.001

    def test_full_stage_four_dose_and_seam_samples_are_retained(self):
        r,s=program(*self.forcing())
        q=r['commands']
        self.assertEqual(q.shape,(30001,3))
        np.testing.assert_array_equal(q[1:10001],q[10001:20001])
        np.testing.assert_array_equal(q[10001:20001],q[20001:])
        self.assertAlmostEqual(s['stages']['4']['forward_command_mass_kg'],.075)
        self.assertAlmostEqual(q[10000,1],320.)
        self.assertAlmostEqual(q[10001,1],300.002)

    def test_boundary_projection_rejects_large_reverse_dose(self):
        args=self.forcing()
        args[1][4000:8000]*=-1
        with self.assertRaisesRegex(ValueError,'too much of the native mass dose'):
            program(*args)

    def test_quiescent_correction_changes_only_initial_mdot(self):
        args=self.forcing();args[1][0]=args[1][1];args[2][0]=args[2][1]
        raw,_=program(*args)
        fixed=quiescent_first_sample(raw)
        np.testing.assert_array_equal(raw['commands'][1:],fixed['commands'][1:])
        np.testing.assert_array_equal(raw['commands'][0,1:],fixed['commands'][0,1:])
        self.assertEqual(fixed['commands'][0,0],0.)
        self.assertEqual(raw['commands'][0,0],.05)

    def test_half_tube_must_preserve_wetted_and_outer_area(self):
        g=dict(length_m=.15,local_loss_length_m=.1,bore_area_m2=1.8e-5,hydraulic_diameter_m=.005,
               outer_wall_area_m2=1.,outer_wall_thickness_m=.3,outer_wall_conductivity_W_mK=15.)
        half=dict(g,length_m=.075,local_loss_length_m=.05,outer_wall_area_m2=.5)
        meta={'mask_parameters':{'area':{'value':1.8e-5,'unit':'m^2'},'length':{'value':.15,'unit':'m'}}}
        view=matched_geometry(dict(Downstream=g,Wrap=[half,half]),meta)
        self.assertAlmostEqual(view['total_external_wall_conduction_W_K'],50.)
        self.assertAlmostEqual(view['total_internal_film_area_m2'],4*1.8e-5*.15/.005)
        with self.assertRaisesRegex(ValueError,'changed geometry'):
            matched_geometry(dict(Downstream=g,Wrap=[dict(half,outer_wall_area_m2=.6)]*2),meta)

    def test_better_outlet_with_worse_inventory_return_is_not_a_candidate(self):
        def arm(T,J):
            return dict(cycles=[dict(cold_half={'mean_exit_K':T},tail={'mean_exit_K':T},
                stock_delta_J=J,stock_delta_kg=1e-6,entire_pipe_plus_stock_delta_J=J)]*3)
        base=arm(310.,2.)
        both_steps=lambda w:[dict(arms=[base,w])]*2
        bad=comparison(both_steps(arm(309.,-3.)))
        self.assertTrue(bad['comparative_design_checks']['cold_half_cooling_K'])
        self.assertFalse(bad['preferred_for_next_screen'])
        self.assertTrue(comparison(both_steps(arm(309.,-1.)))['preferred_for_next_screen'])


if __name__=='__main__':
    unittest.main()
