from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent


class SpatialRoutedContinuationRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = (ROOT / "Run_HeatDriveECC_SpatialRoutedContinuation.m").read_text(
            encoding="utf-8"
        )

    def test_runner_is_segmented_and_promotes_only_passed_segments(self) -> None:
        self.assertIn("segment_cycles', 20", self.text)
        self.assertIn("state.current_cycles = target_cycles", self.text)
        self.assertIn("if ~segment.mechanism_pass", self.text)
        self.assertIn("failed_segment_may_resume", self.text)
        self.assertIn("rejected_diagnostic_package.json", self.text)
        self.assertIn("SaveFinalState", self.text)
        self.assertIn("setInitialState", self.text)

    def test_runner_keeps_claim_boundary_closed(self) -> None:
        self.assertIn("c200_state_import_allowed", self.text)
        self.assertNotIn("C200", self.text)
        self.assertIn("eq9_lift_K', []", self.text)
        self.assertIn("eq10_SCP_W_per_g', []", self.text)
        self.assertIn("human_facing_per_segment_notification', false", self.text)

    def test_runner_uses_local_segment_clock_for_resume_segments(self) -> None:
        self.assertIn("stop_time = settings.segment_cycles * 10.0", self.text)
        self.assertIn("periodic = periodic_gate(signals, settings.segment_cycles)", self.text)
        self.assertIn("segment_end = t(end)", self.text)
        self.assertNotIn("stop_time = target_cycles * 10.0", self.text)

    def test_runner_preserves_abandoned_segment_evidence_on_resume(self) -> None:
        self.assertIn("segment_root = next_segment_root(settings.output_root, target_cycles)", self.text)
        self.assertIn("segment_C%03d_retry%02d", self.text)
        self.assertNotIn("Refusing to overwrite a segment directory", self.text)


if __name__ == "__main__":
    unittest.main()
