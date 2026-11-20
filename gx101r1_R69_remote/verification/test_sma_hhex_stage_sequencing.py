import unittest

import numpy as np

from Analyze_HeatDriveECC_HHEXStageSequencing import face_integrals, phase_dose, sustained_index
from Audit_HeatDriveECC_C200PhaseSequence import phase_flow


class HHEXStageSequencingTests(unittest.TestCase):
    def test_signed_flux_keeps_reverse_flow_and_right_endpoint_ownership(self):
        r=face_integrals(np.array([90.,4.,-1.]),np.array([90.,-10.,30.]),np.array([0.,.5,1.5]))
        self.assertEqual(r,dict(signed_mass_kg=1.,signed_flow_energy_J=25.,mass_entering_kg=2.,mass_leaving_kg=1.))

    def test_readiness_is_sustained_not_first_crossing(self):
        self.assertEqual(sustained_index(np.array([.001,.2,.001]),.01),2)
        self.assertEqual(sustained_index(np.array([.001,.002]),.01),0)
        self.assertIsNone(sustained_index(np.array([.001,.2]),.01))

    def test_cap_bound_uses_measured_phase_and_no_next_cycle_sample(self):
        t=np.arange(6,dtype=float)*.1
        # The next cycle event cannot retroactively authorize a blow.
        phase=np.array([[.2,.3],[.2,.3],[.04,.05],[.007,.008],[.009,.012],[0.,0.]])
        v=np.array([0.,-.04,-.04,-.04,-.04,0.])
        x=np.r_[.03,.03+np.cumsum(np.diff(t)*v[1:])]
        q=np.full_like(t,.004)
        out=phase_dose(t,phase,x,v,q,q/1000.,np.ones_like(t),0,5,-1,.011,900.,1.8e-6)
        self.assertEqual(out['first_measured_piston_motion_s'],.1)
        mean,worst=out['by_readiness']['mean'],out['by_readiness']['worst_node']
        self.assertAlmostEqual(mean['first_sustained_ready_absolute_s'],.3)
        self.assertAlmostEqual(mean['measured_bed_inlet_mass_until_readiness_kg'],.0012)
        self.assertAlmostEqual(mean['optimistic_remaining_volume_m3_at_native_domain_rho_min'],.001/900.)
        self.assertFalse(mean['enough_for_registered_face_dose_at_frozen_readiness'])
        self.assertIsNone(worst['first_sustained_ready_absolute_s'])
        self.assertEqual(worst['optimistic_remaining_mass_kg_at_existing_cap'],0.)

    def test_c200_positive_transport_keeps_backflow_separate(self):
        t=np.arange(5,dtype=float)
        phase=np.array([[.1,.1],[.05,.1],[.004,.008],[.003,.017],[0.,0.]])
        q=np.array([99.,.004,-.001,.004,.004])
        s=phase_flow(t,phase,q,stage=4,phase_limit=.011,original_target=.0032)
        self.assertEqual(s['material_inlet_flow_onset_s'],1.)
        self.assertAlmostEqual(s['positive_inlet_mass_kg'],.012)
        self.assertAlmostEqual(s['signed_inlet_mass_kg'],.011)
        self.assertEqual(s['stage_readiness']['mean']['first_sustained_ready_absolute_s'],2.)
        self.assertAlmostEqual(s['stage_readiness']['mean']['positive_inlet_mass_before_readiness_fraction'],1/3)
        self.assertIsNone(s['stage_readiness']['worst_node']['first_sustained_ready_absolute_s'])


if __name__=='__main__':
    unittest.main()
