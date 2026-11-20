import unittest

import numpy as np

from Run_HeatDriveECC_SEHotBlowRetention import solid_floor, wall_response


class HotBlowRetentionTest(unittest.TestCase):
    def test_floor_pays_reverse_latent_heat_without_future_source_credit(self):
        r = dict(T_As_K=268.15,T_Ms_K=258.15,Delta_h_J_per_kg=10000.,cp_J_per_kgK=500.)
        f = solid_floor(np.array([1., .5, .01, 0.]),r,.01)
        np.testing.assert_allclose(f,[287.85,277.85,268.05,268.05],rtol=0.,atol=1e-12)

    def test_change_is_passive_spatial_and_does_not_block_inward_heat(self):
        a = np.array([288.,287.5,280.,287.5])
        b = np.array([277.,277.,290.,277.])
        g = np.array([4.,4.,4.,4.])
        mask = np.array([True,True,True,False])
        normal,new,delta = wall_response(a,b,g,.05,np.full(4,287.85),.07,mask)
        np.testing.assert_allclose(new,[44.,.525,-40.,42.])
        np.testing.assert_allclose(delta,normal-new)
        self.assertTrue(np.all(new*(1/b-1/a)>=0.))
        self.assertTrue(np.all(delta>=0.))
        self.assertAlmostEqual(sum(delta)+sum(-delta),0.)

    def test_finite_control_is_never_an_increase_or_discontinuous_at_band_ends(self):
        t = np.array([287.849,287.85,287.885,287.92,287.921])
        g = np.full(t.shape,5.)
        tf = np.full(t.shape,275.)
        mask = np.ones(t.shape,dtype=bool)
        _,q,_ = wall_response(t,tf,g,.1,np.full(t.shape,287.85),.07,mask)
        np.testing.assert_allclose(q/(t-tf),[.1,.1,2.55,5.,5.],rtol=0.,atol=3e-12)


if __name__ == '__main__':
    unittest.main()
