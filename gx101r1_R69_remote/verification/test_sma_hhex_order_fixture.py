import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Run_HeatDriveECC_HHEXOrderFixture import enthalpy_temperature


class HHEXBoundaryTests(unittest.TestCase):
    def setUp(self):
        T = np.array([290., 330., 390.])
        p = np.array([500000., 800000.])
        self.tab = {
            'rho': RegularGridInterpolator((T, p), np.full((3, 2), 1000.)),
            'u': RegularGridInterpolator((T, p), 4000.*T[:, None] - .01*p[None, :]),
        }

    def test_roundtrip_retains_pressure_and_flow_enthalpy(self):
        T = np.array([301., 366.])
        p = np.array([517000., 749000.])
        h = self.tab['u']((T,p))+p/self.tab['rho']((T,p))
        self.assertTrue(np.allclose(enthalpy_temperature(self.tab,h,p),T,rtol=0.,atol=1e-10))

    def test_rejects_out_of_domain_instead_of_clipping(self):
        with self.assertRaisesRegex(ValueError, 'outside the fixture table'):
            enthalpy_temperature(self.tab,np.array([1.e8]),np.array([600000.]))


if __name__ == '__main__':
    unittest.main()
