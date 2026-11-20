import unittest

from Analyze_HeatDriveECC_CHEXDutyWindow import duty_window
from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid


class SEColdDutyWindowTest(unittest.TestCase):
    def setUp(self):
        self.glycol=CaloricFluid([250.,300.,350.],[4000.]*3,[.5]*3,1045.)

    def test_constant_cp_limit(self):
        d=duty_window(self.glycol,280.,.005,160.,270.,7.6e6,0.)
        self.assertAlmostEqual(d['CHEX_inlet_equivalent_upper_K'],272.)
        self.assertAlmostEqual(d['optimistic_compatible_tensile_stress_upper_Pa'],15.2e6)
        self.assertAlmostEqual(d['needed_fraction_of_that_ideal_duty'],.8)
        self.assertTrue(d['overlap_exists_at_tested_stress'])

    def test_overambitious_target_is_reported_without_compressive_shortcut(self):
        d=duty_window(self.glycol,280.,.005,230.,270.,7.6e6,0.)
        self.assertGreater(d['needed_fraction_of_that_ideal_duty'],1.)
        self.assertLess(d['optimistic_compatible_tensile_stress_upper_Pa'],0.)
        self.assertFalse(d['overlap_exists_at_tested_stress'])


if __name__=='__main__':
    unittest.main()
