import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Run_HeatDriveECC_SMAConservedConnector import eos_basis, invert


class StockEOS(unittest.TestCase):
    def property_tables(self, perturbed=0.):
        t=np.array([280.,300.,340.,370.]);p=np.array([5e5,7e5,1e6,5e6])
        r0=np.array([999.7,997.2,980.2,968.]);f=np.array([1.,1.00009,1.00024,1.0021]);r=r0[:,None]*f
        r[-1,-1]+=perturbed
        u=(t[:,None]-273.16)*4180-(p[None,:]-5e5)*.0003
        return dict(rho=RegularGridInterpolator((t,p),r),u=RegularGridInterpolator((t,p),u))

    def test_bilinear_roundtrip_does_not_drop_thermal_expansion(self):
        table=self.property_tables();b,_=eos_basis(table)
        t,p=np.meshgrid([280.,291.,300.,324.,370.],[5e5,6e5,7e5,1e6,5e6])
        props=[table[key]((t,p)) for key in ('rho','u')]
        T,P=invert(b,*props)
        np.testing.assert_allclose(T,t,atol=1e-9,rtol=0)
        np.testing.assert_allclose(P,p,atol=1e-4,rtol=0)
        self.assertGreater(np.ptp(props[0]),25.)

    def test_no_approximation_for_nonseparable_density(self):
        with self.assertRaisesRegex(ValueError,'nonseparable'):
            eos_basis(self.property_tables(.000001))


if __name__=='__main__':
    unittest.main()
