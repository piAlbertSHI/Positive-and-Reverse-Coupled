import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Analyze_HeatDriveECC_HHEXLoadPath import compare_inlet
from Run_HeatDriveECC_HHEXLoadExteriorFixture import cold_budget, comparison, program


class HHEXLoadExteriorFixtureTest(unittest.TestCase):
    def test_switches_only_supported_inlet_and_preserves_repeated_samples(self):
        T = np.array([200., 400.])
        p = np.array([50_000., 200_000.])
        table = {'u': RegularGridInterpolator((T,p), np.tile(4*T[:,None],(1,2))),
                 'rho': RegularGridInterpolator((T,p), np.full((2,2),1000.))}
        t = np.arange(10001)*.001
        q2, q3, bath = (np.full_like(t,x) for x in (.020,.050,290.))
        q2[8501] = .004
        q3[8502:8504] = (.001,-.001)
        raw, spec = program(t, q2,q2*1300.,q3,q3*1340.,bath,table,100_000.,.001)
        y = raw['commands']
        np.testing.assert_array_equal(y[0], [0.,310.,310.,290.])
        np.testing.assert_array_equal(y[3501], [.05,310.,300.,290.])
        np.testing.assert_array_equal(y[8501:8504,2], [310.,310.,310.])
        np.testing.assert_array_equal(y[10001:], np.tile(y[1:10001],(2,1)))
        self.assertGreater(spec['projection_mass_fraction'], 0)
        with self.assertRaisesRegex(ValueError, 'mass projection'):
            program(t,q2,q2*1300.,q3,q3*1340.,bath,table,100_000.,0.)

    def test_cold_half_removes_energy_credit_but_not_mass_change(self):
        t = np.array([0.,.5,1.])
        get = lambda x: np.full_like(t,x)
        b = cold_budget(t, 2.+.5*t, 10.+8*t, get(2), get(-1.5), get(40), get(-27), get(-5), 0, 2, 20.)
        self.assertTrue(b['closure']['energy_closure_pass'])
        self.assertTrue(b['closure']['mass_closure_pass'])
        self.assertEqual(b['mass_return_kg'],1.5)
        self.assertEqual(b['return_specific_signed_energy_J_kg'],18.)
        self.assertAlmostEqual(b['return_specific_no_net_energy_storage_credit_J_kg'],35./1.5)
        self.assertEqual(b['excess_without_storage_credit_vs_observed_C2_J'],5.)

    def test_independent_step_and_late_period_checks(self):
        key = 'excess_without_storage_credit_vs_observed_C2_J'
        history = [dict(arms=[dict(cycles=[None]+[dict(cold_half_budget={key:v}) for v in (x,y)])
                              for x,y in zip(a,b)]) for a,b in (
                                  ((1500,1400,500,-100),(1000,900,100,-200)),
                                  ((1600,1450,400,-150),(1040,945,200,-180)))]
        r = comparison(history,1400.)
        self.assertTrue(r['contrasts']['exterior_only']['favorable_in_both_steps_and_periods'])
        self.assertFalse(r['contrasts']['exterior_only']['reaches_native_C3_gap_scale'])
        self.assertFalse(r['contrasts']['both']['reaches_native_C3_gap_scale'])
        self.assertTrue(r['returns_at_or_below_C2_signed_specific_benchmark_without_net_energy_credit']['C2Direct'])
        self.assertFalse(r['returns_at_or_below_C2_signed_specific_benchmark_without_net_energy_credit']['C2Wall'])

    def test_warmer_inlet_can_have_less_heat_pickup_between_hhex_faces(self):
        c2 = dict(HHEX_inlet_J=150., HHEX_return_J=100., SMA_bed_wall_to_fluid_J=35.,
                  manifolds_wall_to_fluid_J=0., SHEX_net_liquid_in_J=5., actual_pump_energy_into_liquid_J=0.,
                  interior_fluid_inventory_increase_J=-10.)
        c3 = dict(c2, HHEX_inlet_J=164., HHEX_return_J=120., SMA_bed_wall_to_fluid_J=31.,
                  interior_fluid_inventory_increase_J=-8.)
        r = compare_inlet(c2,c3)
        self.assertEqual(r['net_heat_picked_up_between_HHEX_outlet_and_inlet_J'],-6.)
        self.assertEqual(r['change_reconstruction_residual_J'],0.)
        with self.assertRaisesRegex(ValueError,'independent cut'):
            compare_inlet(c2,dict(c3,HHEX_inlet_J=168.))


if __name__ == '__main__':
    unittest.main()
