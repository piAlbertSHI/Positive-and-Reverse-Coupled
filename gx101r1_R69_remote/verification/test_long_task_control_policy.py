"""Static checks for the event-driven long-task control contract."""

from __future__ import annotations

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "gx101r1_R69_remote" / "verification" / "long_task_control_policy.json"
DOCUMENT = ROOT / "gx101r1_R69_remote" / "verification" / "LONG_TASK_CONTROL_POLICY.md"


class LongTaskControlPolicyTests(unittest.TestCase):
    def test_policy_forbids_parallel_polling_and_timers(self) -> None:
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        execution = policy["execution"]
        self.assertTrue(execution["single_foreground_process"])
        self.assertTrue(execution["natural_exit_only"])
        self.assertTrue(execution["reuse_exact_process_and_session"])
        self.assertFalse(execution["status_polling_loop"])
        self.assertFalse(execution["timer_or_watchdog"])
        self.assertEqual(execution["segment_cycles"], 20)

    def test_review_is_coarse_but_due_at_a_natural_boundary(self) -> None:
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        review = policy["self_review"]
        self.assertEqual(review["review_at_accepted_segments"], 5)
        self.assertEqual(review["review_after_hours"], 24)
        self.assertTrue(review["review_on_terminal_status"])
        self.assertTrue(review["evaluate_time_due_only_at_segment_boundary"])
        self.assertFalse(review["human_facing_review_per_segment"])
        self.assertTrue(review["write_machine_review_artifact"])
        self.assertIn("window.accepted_cycles_per_wall_hour", review["required_efficiency_fields"])
        self.assertIn("window.failure_signatures", review["required_efficiency_fields"])
        self.assertIn("endpoint_drift_K", review["required_fields"])
        self.assertIn("process_exit_state", review["required_fields"])
        self.assertIn("runner_source_sha256", review["required_fields"])
        self.assertIn("scientific_gates_changed", review["required_fields"])
        self.assertIn("accepted_result_path", review["required_fields"])

    def test_failed_segments_cannot_promote_or_relax_the_chain(self) -> None:
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        recovery = policy["recovery"]
        self.assertFalse(recovery["failed_segment_promotes_state"])
        self.assertFalse(recovery["blind_retry"])
        self.assertFalse(recovery["gate_relaxation"])
        self.assertFalse(recovery["state_reset"])
        self.assertEqual(
            recovery["authority"],
            "last_accepted_result_and_checkpoint_same_chain",
        )

    def test_independent_diagnostics_use_a_coarse_review_window(self) -> None:
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        review = policy["diagnostic_campaign_review"]
        self.assertEqual(review["review_at_completed_attempts"], 5)
        self.assertEqual(review["review_after_hours"], 24)
        self.assertTrue(review["count_preflight_and_rejected_attempts"])
        self.assertFalse(review["human_facing_review_per_attempt"])
        self.assertFalse(review["identical_execution_contract_retry_allowed"])
        self.assertTrue(review["repeat_failure_requires_causal_contract_change"])
        self.assertFalse(review["classify_preflight_as_physical_failure"])
        self.assertFalse(review["scientific_gates_mutable"])
        self.assertIn("input_contract_sha256", review["required_attempt_fields"])
        self.assertIn("failure_signature", review["required_attempt_fields"])

    def test_document_names_the_same_contract(self) -> None:
        document = DOCUMENT.read_text(encoding="utf-8")
        self.assertIn("five accepted segments", document)
        self.assertIn("24 hours", document)
        self.assertIn("user-facing message solely because time passed", document)
        self.assertIn("failed segment", document)
        self.assertIn("five completed probes", document)
        self.assertIn("identical", document)
        self.assertIn("execution contract is never rerun", document)
        self.assertIn("Review_HeatDriveECC_DiagnosticCampaign.py", document)
        self.assertIn("checks that ledger before compile/simulation", document)

    def test_review_is_integrated_at_segment_and_terminal_boundaries(self) -> None:
        runner = (POLICY.parent / "Run_HeatDriveECC_LongSteadyContinuation.m").read_text(encoding="utf-8")
        self.assertIn("load_efficiency_review_policy", runner)
        helper = (POLICY.parent / "Write_HeatDriveECC_LongTaskEfficiencyReview.m").read_text(encoding="utf-8")
        self.assertIn("Write_HeatDriveECC_LongTaskEfficiencyReview", runner)
        self.assertIn("Write_HeatDriveECC_LongTaskEfficiencyReview", helper)
        self.assertIn("failed_gate_names", runner)
        self.assertIn("accepted_cycles_per_wall_hour", helper)
        self.assertIn("accepted_result_path", runner)
        self.assertIn("failure_signatures", helper)
        self.assertIn("terminal_execution_error", runner)


if __name__ == "__main__":
    unittest.main()
