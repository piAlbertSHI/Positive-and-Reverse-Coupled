"""Numerical regression for offline window recovery and unchanged public gates."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

from Analyze_HeatDriveECC_SavedControlVolume import (
    PUBLIC_T, checked_digest, nearest_rank, production_statistics, window_fields)
from Audit_HeatDriveECC_SegmentedEvidence import sha256


class SavedWindowTests(unittest.TestCase):
    def test_leading_nan_is_not_a_native_window_failure(self):
        time = np.arange(3001)*.001
        data = np.full((2, len(time)), np.nan)
        data[:, 1000:] = np.arange(2001)
        original = data.copy()
        t, fields = window_fields(time, {"test": data}, 1, 3)
        self.assertEqual(len(t), 2001)
        np.testing.assert_array_equal(fields["test"], original[:, 1000:])
        np.testing.assert_array_equal(data, original)

    def test_nan_inside_window_is_not_filled(self):
        time = np.arange(3001)*.001
        data = np.zeros((1, len(time)))
        data[0, 2000] = np.nan
        with self.assertRaisesRegex(ValueError, "Nonfinite inside"):
            window_fields(time, {"test": data}, 1, 3)

    def test_missing_window_and_wrong_axes_are_rejected(self):
        time = np.arange(2001)*.001
        with self.assertRaises(ValueError):
            window_fields(time, {"test": np.zeros((2001, 1))}, 0, 2)
        with self.assertRaises(ValueError):
            window_fields(time, {"test": np.zeros((1, 2001))}, 1, 3)
        with self.assertRaises(ValueError):
            window_fields(time, {}, 0, 2)

    def test_changed_hash_cannot_be_rebound(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/"evidence.txt"
            p.write_text("immutable", encoding="ascii")
            digest = sha256(p)
            self.assertEqual(checked_digest(p, digest), digest)
            with self.assertRaises(ValueError):
                checked_digest(p, "0"*64)


class PublicStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.time = np.arange(200001)*.001
        self.temperatures = {name: np.full((2 if "21" in name else 1, len(self.time)), 300.)
                             for name in PUBLIC_T}
        self.phases = [np.full((2, len(self.time)), .5) for _ in range(2)]
        self.limits = {
            "periodic_endpoint_limit_K": .05,
            "periodic_same_phase_temperature_p99_limit_K": .05,
            "periodic_same_phase_temperature_rms_limit_K": .01,
            "periodic_phase_limit": 1e-4,
            "periodic_same_phase_phase_p99_limit": .002,
            "periodic_same_phase_phase_rms_limit": .0004,
        }

    def evaluate(self):
        return production_statistics(self.time, self.temperatures, self.phases, 20, 10, self.limits)

    def test_constant_trajectory_passes_original_six_gates(self):
        r = self.evaluate()
        self.assertEqual(r["window_s"], [100, 200])
        self.assertTrue(r["statistics"]["periodic_steady_state"])
        self.assertTrue(r["predicate_review"]["six_predicates_recomputed"])

    def test_transient_drift_is_not_converted_to_periodic(self):
        self.temperatures["SE_T_21_K"] += .01*self.time
        r = self.evaluate()["statistics"]
        self.assertFalse(r["periodic_steady_state"])
        self.assertAlmostEqual(r["last_cycle_endpoint_drift_K"], .10001, places=8)
        self.assertAlmostEqual(r["last_cycle_same_phase_temperature_drift_K"], .1, places=8)

    def test_final_endpoint_belongs_to_last_cycle(self):
        self.temperatures["CHEX_T_K"][0, -1] += 1
        r = self.evaluate()["statistics"]
        self.assertEqual(r["last_cycle_endpoint_drift_K"], 1.)
        self.assertFalse(r["periodic_steady_state"])

    def test_public_maximum_is_diagnostic_not_a_new_seventh_gate(self):
        self.temperatures["SE_T_21_K"][0, 199000] += .1
        r = self.evaluate()["statistics"]
        self.assertGreater(r["last_cycle_same_phase_temperature_drift_K"], .05)
        self.assertTrue(r["periodic_steady_state"])

    def test_nearest_rank_is_not_linear_percentile(self):
        self.assertEqual(nearest_rank(np.arange(100)), 98)
        self.assertNotEqual(nearest_rank(np.arange(100)), np.percentile(np.arange(100), 99))

    def test_nonfinite_public_samples_fail(self):
        self.phases[0][0, -2] = np.nan
        with self.assertRaises(ValueError):
            self.evaluate()


if __name__ == "__main__":
    unittest.main()
