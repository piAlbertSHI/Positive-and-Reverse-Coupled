import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Review_HeatDriveECC_SESharedPistonFixture import PLAN, measured_topology_bridge, motion, native_scalar, storage_error
from Review_HeatDriveECC_SEPistonInstallation import accommodation, blocked_advance, pressure_in_rigid_volume
from Run_HeatDriveECC_MechanicalMatrix import read


class SharedPistonFixtureTests(unittest.TestCase):
    def test_native_pressure_times_volumetric_flow_is_watts(self):
        np.testing.assert_array_equal(native_scalar(np.array([4e-5,-2e-5]),'bar*m^3/s','W'),[4.,-2.])
        with self.assertRaises(ValueError): native_scalar(np.array([1.]),'bar*m^3/s','J')

    def test_identical_swept_volume_using_each_registered_native_step(self):
        p=read(PLAN);a=1e-4;stroke=.046;peak=stroke/(1.5-p['ramp_s'])
        for dt in p['time_steps_s']:
            t=dt*np.arange(round(20/dt)+1);v=motion(t,p['ramp_s'],peak)
            x=np.r_[0.,np.cumsum(v[1:]*np.diff(t))]
            for cycle in range(2):
                for relative,expected in ((0.,0.),(3.5,0.),(5.,stroke),(8.5,stroke),(10.,0.)):
                    self.assertAlmostEqual(x[round((10*cycle+relative)/dt)],expected,places=13)
            np.testing.assert_allclose(a*x+a*(stroke-x),a*stroke,atol=1e-20,rtol=0)

    def test_right_endpoint_budget_rejects_oracle_retiming_or_hidden_reset(self):
        t=np.array([0.,.1,.3]);rate=np.array([99.,4.,3.]);state=np.array([.38,.78,1.38])
        self.assertLess(storage_error(t,state,rate),1e-15)
        reset=np.array([.38,.78,0.])
        self.assertGreater(storage_error(t,reset,rate),1.)

    def test_saved_source_faces_support_distinct_shared_piston_candidate_ports(self):
        bridge=measured_topology_bridge(read(PLAN))
        self.assertTrue(bridge['actual_original_faces_verified'])
        self.assertFalse(bridge['new_full_device_wiring_executed'])
        a,b=bridge['proposed_interfaces']
        self.assertEqual((a['new_piston_port'],b['new_piston_port']),('A','B'))
        a_key=set(a['inlet_and_junction_wires_to_join_if_pressure_source_removed'])
        b_key=set(b['inlet_and_junction_wires_to_join_if_pressure_source_removed'])
        self.assertTrue(a_key and b_key and not a_key & b_key)

    @staticmethod
    def linear_eos():
        t = np.array([275.,285.])
        p = np.array([4e5,2e6])
        rho = 1000. - .5*(t[:,None]-280.) + 5e-7*(p-1.2e6)
        return RegularGridInterpolator((t,p),rho,bounds_error=True)

    def test_rigid_stock_pressure_rejects_hot_and_cold_outside_eos(self):
        eos = self.linear_eos()
        v = np.array([1e-4,1e-4])
        t = np.array([279.,281.])
        mass = .2
        reference = pressure_in_rigid_volume(eos,t,v,mass)
        self.assertEqual(reference['position'],'inside_domain')
        self.assertAlmostEqual(reference['pressure_Pa'],1.2e6,places=4)
        for delta,position in ((2.,'above_domain'),(-2.,'below_domain')):
            outside = pressure_in_rigid_volume(eos,t+delta,v,mass)
            self.assertEqual(outside['position'],position)
            self.assertIsNone(outside['pressure_Pa'])
        with self.assertRaises(ValueError):
            pressure_in_rigid_volume(eos,t+9.,v,mass)

    def test_trapped_expanding_chamber_limits_positive_stroke(self):
        eos = self.linear_eos()
        t = np.array([280.,280.])
        v = np.array([1e-4,1e-4])
        m = v*(1000.+5e-7*(5e5-1.2e6))
        at_high,at_low = accommodation(eos,t,m,v)
        actual = blocked_advance(eos,t,m,v,1e-4,4e-6)
        self.assertEqual(actual['limiting_side'],'B')
        self.assertAlmostEqual(actual['maximum_forward_displacement_m'],at_low[1]/1e-4,places=12)
        self.assertAlmostEqual(actual['side_A_compression_limit_m3'],-at_high[0],places=18)
        self.assertLess(actual['maximum_fraction_of_full_stroke'],.01)


if __name__=='__main__': unittest.main()
