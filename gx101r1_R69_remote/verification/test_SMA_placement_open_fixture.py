"""Exercise the signed, mass/energy-conservative open chamber closure."""
import unittest

import numpy as np

from Run_HeatDriveECC_SMAPlacementOpenFixture import cell_step


class SMAPlacementOpenFixtureTest(unittest.TestCase):
    def setUp(self):
        self.T = np.array([290., 310., 360.])
        self.rho = np.array([995., 988., 963.])
        self.u = 4200.*(self.T-273.15)
        self.p = 8.5e5
        self.V = 1.6e-6
        self.h = self.u+self.p/self.rho
        self.state = self.V*self.rho[1], self.V*self.rho[1]*self.u[1]

    def test_matching_source_is_an_equilibrium(self):
        q = .05
        v = cell_step(self.T, self.rho, self.u, self.p, self.V, self.state, (q, q*self.h[1]),
                      (self.u[1], self.h[1]), .001, 3e-7)
        np.testing.assert_allclose(v, (310., *self.state, q, q*self.h[1]), rtol=1e-12)

    def test_warming_ejects_enough_mass_and_does_not_assign_exit_rate(self):
        q, incoming = .05, .05*self.h[2]
        T, m, E, outgoing, phi = cell_step(self.T,self.rho,self.u,self.p,self.V,self.state,(q,incoming),
                                          (self.u[1],self.h[1]),.001,0.)
        self.assertGreater(T, 310.)
        self.assertLess(m, self.state[0])
        self.assertGreater(outgoing, q)
        self.assertAlmostEqual(m-self.state[0], .001*(q-outgoing), places=14)
        self.assertAlmostEqual(E-self.state[1], .001*(incoming-phi), places=9)

    def test_nonzero_heat_exchange_at_zero_feed_is_conservative(self):
        T, m, E, q, phi = cell_step(self.T,self.rho,self.u,self.p,self.V,self.state,(0.,0.),
                                    (self.u[2],self.h[2]),.001,3.5e-7)
        self.assertGreater(T, 310.)
        self.assertGreater(q, 0.)
        self.assertLess(phi, 0.)
        self.assertAlmostEqual(E-self.state[1], -.001*phi, places=9)
