import unittest

import numpy as np

from Analyze_HeatDriveECC_SharedTenCycleWindow import accumulate_drift, final_drift


class SharedTenCycleTests(unittest.TestCase):
    def test_five_packets_contain_nine_not_ten_lagged_comparisons(self):
        prior, summary = None, None
        for i in range(5):
            values = np.arange(i*20000, (i+1)*20000+1, dtype=float)[:, None]
            prior, summary = accumulate_drift(prior, values, summary)
        result = final_drift(summary)
        self.assertEqual(result["adjacent_cycle_comparisons"], 9)
        self.assertEqual(result["same_phase_samples_per_coordinate"], 90000)
        self.assertEqual(result["same_phase_max_abs_per_coordinate"], [10000.])
        self.assertEqual(result["same_phase_rms_per_coordinate"], [10000.])

    def test_different_units_are_never_combined_into_one_norm(self):
        x = np.column_stack((np.arange(20001)*.001, np.arange(20001)*1e-10))
        _, result = accumulate_drift(None, x, None)
        drift = final_drift(result)
        np.testing.assert_allclose(drift["same_phase_rms_per_coordinate"], [10, 1e-6])
        self.assertFalse(drift["tolerance_imposed"])

    def test_same_event_side_is_half_open_not_terminal_vs_internal(self):
        x = np.zeros((20001, 1))
        x[-1] = 100
        _, result = accumulate_drift(None, x, None)
        self.assertEqual(final_drift(result)["same_phase_max_abs_per_coordinate"], [0])

    def test_incomplete_nonfinite_or_changed_coordinate_rejected(self):
        with self.assertRaises(ValueError):
            accumulate_drift(None, np.zeros((20000, 1)), None)
        x = np.zeros((20001, 1));x[-1] = np.nan
        with self.assertRaises(ValueError):
            accumulate_drift(None, x, None)
        with self.assertRaises(ValueError):
            accumulate_drift(np.zeros((10000, 2)), np.zeros((20001, 1)), None)


if __name__ == "__main__":
    unittest.main()
