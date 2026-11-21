import math
import unittest

import numpy as np

from Analyze_HeatDriveECC_HHEXFiniteBundle import film, friction, geometry_at
from Run_HeatDriveECC_HHEXFiniteBundleFixture import audit_finite_sink


class FiniteHHEXTest(unittest.TestCase):
    pipe = dict(area=6*math.pi*.001**2, Dh=.002, length=.15, length_add=0.,
                roughness=15e-6, shape_factor=64., Re_lam=2000., Re_tur=4000., Nu_lam=3.66)
    table = {k:(lambda x,v=v:np.full(len(x),v)) for k,v in
             dict(mu=.001, pr=7., k=.6, rho=1000.).items()}

    def test_derived_bores_preserve_volume_and_increase_area(self):
        g = geometry_at(self.pipe,24)
        self.assertEqual(g['area']*g['length'],self.pipe['area']*self.pipe['length'])
        self.assertAlmostEqual(g['Dh'],self.pipe['Dh']/2,places=15)
        self.assertAlmostEqual(24*math.pi*g['Dh']**2/4,g['area'],places=16)
        with self.assertRaises(ValueError):
            geometry_at(self.pipe,6.5)

    def test_signed_laminar_resistance_uses_same_total_section(self):
        q = np.array([-.001,0.,.001])
        T,P = np.full(3,300.),np.full(3,850000.)
        p = friction(self.pipe,q,T,P,self.table)
        self.assertEqual(p[0],-p[2])
        self.assertGreater(p[2],0.)
        np.testing.assert_allclose(friction(geometry_at(self.pipe,24),q,T,P,self.table),4*p)

    def test_stopped_flow_retains_conduction_not_forced_convection(self):
        q = np.array([0.,.01])
        ti,tw,tl,p = (np.full(2,v) for v in (330.,300.,310.,850000.))
        finite,re = film(self.pipe,q,ti,tw,tl,p,self.table,977.)
        ideal,_ = film(self.pipe,q,ti,tw,tl,p,self.table,math.inf)
        cond = .6*(4*self.pipe['area']*self.pipe['length']/self.pipe['Dh'])/self.pipe['Dh']
        self.assertEqual(re[0],0.)
        self.assertAlmostEqual(ideal[0],cond*10)
        self.assertTrue(np.all((ideal>finite)&(finite>0)))

    def test_finite_sink_owns_the_sma_se_and_ambient_balance(self):
        t = np.array([0., .1, .2])
        s = dict(capacity_J_K=10., initial_temperature_K=300., ambient_temperature_K=300., ambient_conduction_W_K=5.)
        T = np.array([300.,301.,302.])
        ambient = (T-300.)*5
        sq = 98.+ambient
        values = {('Bath','T'):T,('Bath','Q'):np.full(3,100.),('HHEX','Q_H'):np.full(3,-2.),
                  ('SEInput','Q'):sq,('Ambient','Q'):ambient,('AmbientLink','Q'):ambient,('AmbientLink','T'):T-300.}
        val = lambda n,k,_:values[n,k]
        self.assertTrue(audit_finite_sink(t,val,s,sq)['all_pass'])
        self.assertFalse(audit_finite_sink(t,val,s,sq*.9)['all_pass'])


if __name__=='__main__':
    unittest.main()
