import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Analyze_HeatDriveECC_NativeCHEXOverlap import at_port, interval, phase_overlap
from Analyze_HeatDriveECC_SEColdTransferPath import local_heat_deficit, right_sum


class NativeCHEXOverlapTest(unittest.TestCase):
    def table(self):
        temp = np.array([260.,270.,280.]); pressure = np.array([1.e5,2.e5])
        return {key: RegularGridInterpolator((temp,pressure),values,bounds_error=True) for key,values in (
            ('u',4000*(temp[:,None]-260.)+.01*(pressure[None,:]-1.e5)),
            ('rho',1050.-2*(temp[:,None]-260.)+1.e-5*(pressure[None,:]-1.e5)))}

    def test_smoothed_native_power_is_not_advective_power(self):
        table = self.table()
        m = np.array([.004,0.,-.001]); T = np.array([265.,268.,273.]); p = np.full(3,1.4e5)
        T_i = np.array([274.,275.,267.]); u_i = table['u']((T_i,p))
        h, adv = at_port(table,m,T,p,u_i)
        q = np.hypot(m,2*.0002); w = (1.+m/q)*.5
        u_mix = w*T + (1.-w)*T_i
        flow_work = p/table['rho']((u_mix,p))
        u_net = table['u']((T,p)); u_upwind = np.where(m>0,u_net,u_i)
        true_power = m*(u_upwind+flow_work)
        native = q*(w*u_net-(1.-w)*u_i)+m*flow_work
        self.assertTrue(np.all((adv[0]<=true_power)&(true_power<=adv[1])))
        self.assertTrue(np.all(h[0]<=h[1]))
        self.assertEqual(adv[:,1].tolist(),[0.,0.])
        self.assertNotEqual(native[1],0.)
        self.assertLess(adv[0,2],adv[1,2])
        self.assertEqual(interval(np.ones(3),adv),[float(x.sum()) for x in adv])

    def test_mixture_outside_observed_property_domain_rejected(self):
        with self.assertRaisesRegex(ValueError,'outside'):
            at_port(self.table(),np.array([.001]),np.array([270.]),np.array([1.4e5]),np.array([100000.]))

    def test_causal_readiness_uses_last_excursion_and_left_row(self):
        clock = np.arange(6)*.1
        r = phase_overlap(clock,np.array([.02,.007,.03,.004,.006,.08]),.01,
                          np.full(5,.004),np.full(5,10000.),np.ones(5,dtype=bool))
        self.assertAlmostEqual(r['sustained_readiness_absolute_s'],.3)
        self.assertAlmostEqual(r['after_sustained_forward_mass_fraction'],.4)
        self.assertAlmostEqual(r['before_sustained_forward_mass_kg'],.0012)
        self.assertAlmostEqual(r['remaining_mass_ceiling_kg'],.001)
        self.assertAlmostEqual(r['remaining_ideal_positive_J_at_registered_flow_ceiling_and_frozen_inlet'],10.)
        self.assertAlmostEqual(r['concurrent_ready_left_sample_forward_mass_kg'],.0012)

    def test_terminal_only_crossing_does_not_qualify_blown_mass(self):
        r = phase_overlap(np.array([0.,.1,.2]),np.array([.03,.02,.001]),.01,
                          np.full(2,.004),np.full(2,10000.),np.ones(2,dtype=bool))
        self.assertIsNone(r['sustained_readiness_absolute_s'])
        self.assertEqual(r['remaining_mass_ceiling_kg'],0.)
        self.assertEqual(r['after_sustained_and_reference_inlet_mass_kg'],0.)

    def test_deficit_does_not_charge_ready_or_sensible_surplus_nodes(self):
        result = local_heat_deficit(np.array([268.,290.,260.]),np.array([.2,.2,.005]),.01,2.,20.,270.)
        np.testing.assert_allclose(result,[7.8,0.,0.])

    def test_wall_ledger_weights_recorded_right_port_samples(self):
        sample = np.array([[100., 0.],[2.,3.],[-4.,5.]])
        np.testing.assert_allclose(right_sum(np.array([1.,2.]),sample),[-6.,13.])


if __name__ == '__main__':
    unittest.main()
