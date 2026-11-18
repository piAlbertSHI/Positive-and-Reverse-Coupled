import unittest

import numpy as np

from Review_HeatDriveECC_SESharedPistonFixture import PLAN, measured_topology_bridge, motion, storage_error
from Run_HeatDriveECC_MechanicalMatrix import read


class SharedPistonFixtureTests(unittest.TestCase):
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


if __name__=='__main__': unittest.main()
