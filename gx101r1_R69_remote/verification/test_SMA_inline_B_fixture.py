import json
from pathlib import Path
import unittest

import numpy as np

from Audit_HeatDriveECC_SMAInlineCompliance import wall_load_energy
from Review_HeatDriveECC_SMAInlineBFixture import commands, signed_wall_identity


REGISTRATION = Path(__file__).resolve().parents[1]/'outputs_storage_audit/SMA_inline_B_fixture_20261119/preregistered_fixture.json'


class SMAInlineFixtureLawTests(unittest.TestCase):
    def test_both_native_clocks_have_equal_and_opposite_mass_and_heat_commands(self):
        plan = json.loads(REGISTRATION.read_text(encoding='utf-8'))
        g = dict(throughput_kg_s=.05,mass_lobe_area_kg=.00016)
        for h in plan['steps_s']:
            t = np.arange(round(plan['duration_s']/h)+1)*h
            y = commands(plan,g,t)
            dm = np.cumsum(h*y[1:,:2].sum(axis=1))
            self.assertAlmostEqual(dm.max(),g['mass_lobe_area_kg'],places=15)
            self.assertAlmostEqual(dm.min(),-g['mass_lobe_area_kg'],places=15)
            self.assertAlmostEqual(dm[-1],0.,places=15)
            self.assertTrue((y[y[:,2]!=0,:2]==0).all())
            self.assertAlmostEqual(h*y[1:,2].sum(),0.,places=12)
            self.assertGreater(y[:,0].max(),g['throughput_kg_s'])
            self.assertLess(y[:,0].min(),-g['throughput_kg_s'])

    def test_biased_elastic_work_has_both_signs_and_no_loop_gain(self):
        dp = np.array([0.,1e5,2e5,-1e5,0.])
        p0,C = 850000.,8e-13
        x = C*dp
        w = wall_load_energy(p0,x,C)
        self.assertEqual(w[-1],w[0])
        self.assertLess(w.min(),0.)
        self.assertGreater(w.max(),0.)
        np.testing.assert_allclose(signed_wall_identity(p0+dp,1.6e-6+x,w),0.,rtol=0.,atol=2e-16)
