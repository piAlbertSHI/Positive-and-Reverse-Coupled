import unittest

from Audit_HeatDriveECC_SMAPumpReferenceBoundary import mass_intersection, minimum_compliance


class PumpReferenceBoundaryTests(unittest.TestCase):
    def test_disjoint_tick_envelopes_exclude_every_constant_fill(self):
        self.assertEqual(mass_intersection([1.,3.],[2.,4.]), (1,0,1.))

    def test_overlapping_envelopes_do_not_force_a_stroke(self):
        self.assertEqual(mass_intersection([1.,2.],[2.,4.]), (1,0,0.))

    def test_minimum_compliance_checks_both_pressure_edges(self):
        self.assertEqual(minimum_compliance([1.,3.],[1.5,4.],[0.,0.],[2.,2.],2.,1.),
                         (1.,1,'lower_pressure'))
        self.assertEqual(minimum_compliance([1.,2.],[1.5,4.],[0.,0.],[2.,2.],2.,1.),
                         (.5,0,'upper_pressure'))

    def test_unregistered_pressure_anchor_is_not_extrapolated(self):
        with self.assertRaisesRegex(ValueError,'anchor-centered'):
            minimum_compliance([1.,2.],[1.5,4.],[0.,1.],[2.,2.],2.,1.)
