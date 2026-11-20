import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Analyze_HeatDriveECC_HHEXOrderCoupledScreen import gradients, pressure_enclosure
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

    def test_bilinear_gradient_reads_the_active_pressure_cell(self):
        T=np.array([300.,380.]);p=np.array([600000.,700000.])
        a,b=self.tab['u'].grid
        f=RegularGridInterpolator((a,b),2.*a[:,None]-.01*b[None,:]+.0001*a[:,None]*b[None,:])
        dT,dP=gradients(f,T,p)
        np.testing.assert_allclose(dT,2.+.0001*p)
        np.testing.assert_allclose(dP,-.01+.0001*T)

    def test_pressure_screen_restores_only_the_original_total_charge(self):
        T=np.array([[300.,310.],[300.,310.]])
        P=np.array([[600000.,600000.],[600000.,590000.]])
        v=np.array([1.e-4,1.e-4]);c=np.array([0.,6.e-11]);p0=np.array([0.,600000.])
        r=pressure_enclosure(self.tab,T,P,v,c,p0,.2,P,[500000.,800000.])
        np.testing.assert_allclose(r['common_added_pressure_range_Pa'],[0.,10000.],atol=1.e-6)
        self.assertLessEqual(r['conditional_mass_residual_kg'],1.e-15)

    def test_pressure_screen_rejects_missing_mass_bracket(self):
        T=np.array([[300.]]);P=np.array([[600000.]])
        with self.assertRaisesRegex(ValueError,'do not enclose'):
            pressure_enclosure(self.tab,T,P,np.array([1.e-4]),np.array([6.e-11]),np.array([600000.]),
                               .2,P,[500000.,800000.])


if __name__ == '__main__':
    unittest.main()
