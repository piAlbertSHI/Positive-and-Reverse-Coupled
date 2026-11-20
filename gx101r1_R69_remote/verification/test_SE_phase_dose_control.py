import unittest

import numpy as np

from HeatDriveECC_PhaseDoseControl import PhaseRelease, matched_dose_profile


class PhaseDoseControlTests(unittest.TestCase):
    def test_one_unready_node_prevents_release_even_if_the_mean_passes(self):
        guard=PhaseRelease(4,.01,2,1,4)
        p=np.zeros(21)
        p[17]=.10
        self.assertLess(p.mean(),.01)
        self.assertEqual([guard.sample(k,p) for k in range(5)],['wait']*4+['hold_budget_exhausted'])
        self.assertIsNone(guard.release_tick)

    def test_rebound_resets_dwell_and_requires_another_complete_interval(self):
        guard=PhaseRelease(2,.01,2,2,7)
        full=np.ones(21)
        self.assertEqual(guard.sample(0,full),'wait')
        self.assertEqual(guard.sample(1,full),'wait')
        partial=full.copy();partial[13]=.98
        self.assertEqual(guard.sample(2,partial),'wait')
        self.assertEqual(guard.sample(3,full),'wait')
        self.assertEqual(guard.sample(4,full),'wait')
        self.assertEqual(guard.sample(5,full),'release')
        self.assertEqual(guard.release_tick,5)
        with self.assertRaises(ValueError):
            guard.sample(6,full)

    def test_no_skipping_samples_or_accepting_wrong_node_count(self):
        guard=PhaseRelease(4,.01,2,2,7)
        with self.assertRaises(ValueError):
            guard.sample(1,np.zeros(21))
        with self.assertRaises(ValueError):
            guard.sample(0,np.zeros(20))

    def test_matched_delivered_mass_and_no_hidden_compression_or_flow_clip(self):
        q,e=matched_dose_profile([.002,-1e-6,.003],[1000.,1020.,1010.],1040.,4.1e-9,.001,.005)
        self.assertEqual(q[1],0.)
        self.assertAlmostEqual(e['prescribed_transport_mass_kg'],1040.*4.1e-9,places=16)
        self.assertGreater(e['source_reverse_volume_m3'],0.)
        self.assertLess(q.max(),.005)
        with self.assertRaisesRegex(ValueError,'do not clip'):
            matched_dose_profile([.002,.003],[1000.,1000.],1040.,1e-5,.001,.005)
        with self.assertRaisesRegex(ValueError,'Too much reversal'):
            matched_dose_profile([.002,-.001],[1000.,1000.],1040.,2e-9,.001,.005)


if __name__=='__main__':
    unittest.main()
