import unittest

import numpy as np

from Audit_HeatDriveECC_SMAControllerHeadroom import PI, connector_loss, replay, score


class ControllerHeadroom(unittest.TestCase):
    def setUp(self):
        self.cfg=PI(.002,1.,600000.,10000000.,-100000.,147337.,-20000.,350000.)

    def test_zero_resistance_intervention_replays_frozen_state(self):
        ratio=np.linspace(0.,2.,401)
        h=np.linspace(215000.,246000.,201)
        m=np.linspace(.050,.052,201)
        i=np.linspace(0.,5000.,201)
        q,p,I=replay(self.cfg,h[:,None]*ratio**2,ratio,h,m,i,0.,2)
        np.testing.assert_allclose(q,m,atol=1e-12,rtol=0)
        np.testing.assert_allclose(p,h,atol=1e-7,rtol=0)
        np.testing.assert_allclose(I,i,atol=1e-7,rtol=0)

    def test_added_resistance_delays_return_to_band_without_changing_rails(self):
        ratio=np.linspace(0.,2.,401)
        t=np.arange(2001)*.001
        h=np.full(len(t),220000.)
        m=np.full(len(t),.0508)
        i=np.zeros(len(t))
        q,p,I=replay(self.cfg,290000.*np.tile(ratio**2,(len(t),1)),ratio,h,m,i,0.,2)
        self.assertLess(q[0],.04826)
        self.assertGreater(q[-1],q[0])
        self.assertLessEqual(p.max(),self.cfg.head_max_Pa)
        self.assertLessEqual(I.max(),self.cfg.i_max_Pa)
        self.assertGreater(score(t,t>=0.,q,p,I,.04826,.05334,self.cfg)['out_of_gate_samples'],0)

    def test_geometry_change_keeps_total_charge_but_reduces_friction(self):
        d=dict(diameter_m=.0032,common_fraction=.5,roughness_m=15e-6,K_total=0.)
        def case(**change):
            return connector_loss(.0508,960.,.00032,d|change)
        common,orig=case()
        moved,move=case(common_fraction=.1)
        wide,new=case(diameter_m=.0036)
        for r in (move,new):
            self.assertAlmostEqual(r['total_pair_volume_m3'],orig['total_pair_volume_m3'],places=18)
        self.assertGreater(common,moved)
        self.assertGreater(moved,wide)
        self.assertGreater(case(K_total=1.)[0],common)
