import unittest

from Review_HeatDriveECC_CaloricBoundaryPoint import proposed_next_temperature, thermal_window


class BoundaryPointReviewTests(unittest.TestCase):
    def test_positive_pair_proposes_but_does_not_claim_a_root(self):
        result = proposed_next_temperature((276.95, 26.80851681553202), (303.15, .9044577640887655))
        self.assertGreater(result['proposed_cold_reservoir_K'], 303.15)
        self.assertLess(result['proposed_cold_reservoir_K'], 305.)
        self.assertFalse(result['actual_sign_bracket_available'])
        self.assertTrue(result['extrapolation_beyond_sampled_interval'])
        self.assertFalse(result['trial_executed'])
        self.assertFalse(result['root_solved'])

    def test_unsupported_pair_cannot_be_interpolated(self):
        for points in (((1., 2.), (1., 1.)), ((1., 2.), (2., 3.)), ((1., 2.), (2., float('nan')))):
            with self.assertRaises(ValueError): proposed_next_temperature(*points)

    def test_window_requires_ten_consecutive_actual_passes(self):
        rows = [dict(cycle=i, thermal_periodic_pair_pass=True) for i in range(92, 102)]
        self.assertEqual(len(thermal_window(rows, 92, 101)), 10)
        with self.assertRaises(ValueError): thermal_window(rows[:-1], 92, 101)
        rows[3]['thermal_periodic_pair_pass'] = False
        with self.assertRaises(ValueError): thermal_window(rows, 92, 101)


if __name__ == '__main__': unittest.main()
