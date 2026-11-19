import unittest

import numpy as np

from Review_HeatDriveECC_SENativeSteadyAdmission import port_transport_intervals


class PortTransportTests(unittest.TestCase):
    def test_exact_reconstruction_at_known_density_for_both_signs_and_zero(self):
        m=np.array([-.01,0.,.01,0.,-.01,.01]); p=np.full_like(m,8.5e5)
        u_in=np.array([3e5,3e5,3e5,2e5,2e5,2e5]); u_out=np.full_like(m,2.5e5)
        G=.001; rho=975.
        s=np.hypot(m,2*G); advection=np.where(m>0,m*u_in,m*u_out)
        smoothing=.5*(s-abs(m))*(u_in-u_out)
        work=m*p/rho; power=advection+smoothing+work
        rows=port_transport_intervals(m,power,p,u_out,G,(rho,rho))
        for key,expected in (('advection',advection),('smoothing',smoothing),('flow_work',work),
                             ('mixed_u',.5*((1+m/s)*u_in+(1-m/s)*u_out))):
            np.testing.assert_allclose(rows[key],np.stack([expected,expected]),rtol=0,atol=1e-10)

    def test_density_uncertainty_bounds_and_closed_mass_outflow_advection(self):
        m=np.array([-.001,0.,.001]); p=np.full_like(m,1e6); u_out=np.full_like(m,3e5)
        G=.00001; rho=1005.; u_in=u_out+1e4; s=np.hypot(m,2*G)
        work=m*p/rho; smoothing=.5*(s-abs(m))*(u_in-u_out)
        advection=np.where(m>0,m*u_in,m*u_out)
        rows=port_transport_intervals(m,advection+smoothing+work,p,u_out,G,(900,1100))
        for key,point in [('flow_work',work),('smoothing',smoothing),('advection',advection)]:
            low,high=rows[key]
            self.assertTrue(np.all(low-1e-12<=point) and np.all(point<=high+1e-12))
        np.testing.assert_array_equal(rows['advection'][:,:2],np.tile(advection[:2],(2,1)))

    def test_no_unsupported_zero_conductance_or_invalid_density(self):
        x=np.ones(1)
        for conductance,densities in ((0.,(1,2)),(.1,(3,2)),(.1,(0,2))):
            with self.assertRaises(ValueError):
                port_transport_intervals(x,x,x,x,conductance,densities)
