import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Audit_HeatDriveECC_SMAConnectorSwitchBoundary import trapped_envelope, work_partition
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

    def test_trapped_boundary_preserves_both_mass_and_pump_head(self):
        r=trapped_envelope(self.property_tables(),[315.,325.],[700000.,750000.],[500000.,1500000.],1.6e-6)
        cool,warm=r['limits']
        self.assertAlmostEqual(cool['p_B_p_A_Pa'][0],500000.)
        self.assertAlmostEqual(warm['p_B_p_A_Pa'][1],1500000.)
        for edge in (cool,warm):
            pB,pA=edge['p_B_p_A_Pa'];self.assertAlmostEqual(pA-pB,50000.)
            self.assertLess(edge['mass_root_error_kg'],1e-18)
        self.assertLess(cool['temperature_change_K'],0.)
        self.assertGreater(warm['temperature_change_K'],0.)

    def test_whole_cycle_pump_work_keeps_hold_and_gate_separate(self):
        t=np.arange(10001)*.001;one=np.ones_like(t)
        a=work_partition(t,1e5*one,-1e-5*one,.05*one,one,3.*one)
        self.assertAlmostEqual(a['signed_total_J'],10.)
        self.assertAlmostEqual(a['by_window_kind_J']['route_hold'],3.)
        self.assertAlmostEqual(a['by_window_kind_J']['flow_gate'],4.7)
        self.assertEqual(sum(x['intervals'] for x in a['windows']),10000)
        finer_t=np.arange(20001)*.0005;x=np.ones_like(finer_t)
        same=work_partition(finer_t,1e5*x,-1e-5*x,.05*x,x,3.*x,step_s=.0005)
        self.assertAlmostEqual(same['signed_total_J'],a['signed_total_J'])
        self.assertEqual(sum(v['intervals'] for v in same['windows']),20000)
        clipped=finer_t[150:];x=np.ones_like(clipped)
        after=work_partition(clipped,1e5*x,-1e-5*x,.05*x,x,3.*x,step_s=.0005,start_s=.075)
        self.assertEqual(after['window_s'],[.075,10.])
        self.assertEqual(after['windows'][0]['intervals'],150)
        self.assertAlmostEqual(after['signed_total_J'],9.925)


if __name__=='__main__':
    unittest.main()
