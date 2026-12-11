"""Tests for sparse cross-probe efficiency review and duplicate rejection."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from verification.Review_HeatDriveECC_DiagnosticCampaign import (
    backfill,
    classify,
    register,
    review_due,
)


class DiagnosticCampaignReviewTests(unittest.TestCase):
    def test_preflight_rejection_is_not_a_physical_failure(self) -> None:
        self.assertEqual(classify({"simulation_calls": 0}), "preflight_rejection")
        self.assertEqual(
            classify({"simulation_calls": 1, "compile_completed": False}),
            "compile_rejection",
        )

    def test_short_physical_completion_is_diagnostic_not_gate_pass(self) -> None:
        value = {
            "simulation_calls": 1,
            "compile_completed": True,
            "physics_completed": True,
            "physical_time_advanced": True,
            "stop_time_s": 0.2,
        }
        self.assertEqual(classify(value), "bounded_physical_diagnostic_completed")

    def test_compact_time_summary_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / "campaign" / "ledger.json"
            execution = root / "execution.json"
            execution.write_text(json.dumps({
                "model_sha256_before_binding": "A" * 64,
                "input_contract_sha256": "B" * 64,
                "initial_state_contract_sha256": "C" * 64,
                "solver_contract_sha256": "D" * 64,
                "simulation_calls": 1,
                "compile_completed": True,
                "physics_completed": True,
                "physical_time_advanced": True,
                "stop_time_s": 10.0,
                "routed_ledgers": {
                    "route": {"time_s": {"min": 0.0, "max": 10.0}}
                },
            }), encoding="utf-8")
            result = register(ledger, execution, "compact", "test", "time", "stop", 20.0)
            self.assertEqual(result["attempt"]["useful_physical_time_s"], 10.0)

    def test_duplicate_execution_contract_is_rejected_but_longer_window_is_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / "campaign" / "ledger.json"
            execution = root / "execution.json"

            def write_execution(stop_time: float) -> None:
                execution.write_text(json.dumps({
                    "model_sha256_before_binding": "A" * 64,
                    "input_contract_sha256": "B" * 64,
                    "initial_state_contract_sha256": "C" * 64,
                    "solver_contract_sha256": ("D" if stop_time == 0.2 else "E") * 64,
                    "simulation_calls": 1,
                    "compile_completed": True,
                    "physics_completed": True,
                    "physical_time_advanced": True,
                    "stop_time_s": stop_time,
                    "sim_wall_s": 10.0,
                    "routed_ledgers": {},
                    "table4_eligible": False,
                }), encoding="utf-8")

            write_execution(0.2)
            register(ledger, execution, "short", "check initialization",
                     "reaches 0.2 s", "stop after requested window", 20.0)
            with self.assertRaisesRegex(ValueError, "Identical.*execution contract"):
                register(ledger, execution, "duplicate", "same", "same", "same", 20.0)
            write_execution(10.0)
            result = register(ledger, execution, "seed", "test longer seed",
                              "flow and mechanism gates evaluated", "stop at 10 s", 600.0)
            self.assertEqual(result["attempt"]["useful_physical_time_s"], 10.0)
            self.assertIsNone(result["review"])

    def test_five_completed_attempts_trigger_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / "campaign" / "ledger.json"
            execution = root / "execution.json"
            for index in range(5):
                execution.write_text(json.dumps({
                    "model_sha256_before_binding": f"{index:064X}",
                    "input_contract_sha256": f"{index + 10:064X}",
                    "initial_state_contract_sha256": f"{index + 20:064X}",
                    "solver_contract_sha256": f"{index + 30:064X}",
                    "simulation_calls": 1,
                    "compile_completed": True,
                    "physics_completed": True,
                    "physical_time_advanced": True,
                    "stop_time_s": 0.2,
                    "sim_wall_s": 10.0,
                }), encoding="utf-8")
                result = register(ledger, execution, f"a{index}", "test", "classify", "stop", 5.0)
            self.assertIsNotNone(result["review"])
            self.assertEqual(result["review"]["trigger"], "completed_attempt_threshold")
            self.assertEqual(result["review"]["physical_attempts"], 5)
            saved = json.loads(ledger.read_text(encoding="utf-8"))
            self.assertEqual(Path(saved["last_review_path"]).name, "campaign_review_001.json")

    def test_terminal_failure_reviews_before_another_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / "campaign" / "ledger.json"
            execution = root / "execution.json"
            execution.write_text(json.dumps({
                "model_sha256_before_binding": "A" * 64,
                "input_contract_sha256": "B" * 64,
                "initial_state_contract_sha256": "C" * 64,
                "solver_contract_sha256": "D" * 64,
                "simulation_calls": 0,
                "failure": "bad manifest",
            }), encoding="utf-8")
            result = register(ledger, execution, "failed", "check source", "rejects", "stop", 1.0)
            self.assertEqual(result["review"]["trigger"], "terminal_failure_before_next_attempt")

    def test_historical_backfill_writes_one_aggregate_review_without_fabricating_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / "campaign" / "campaign_ledger.json"
            entries = []
            for index in range(3):
                execution = root / f"execution_{index}.json"
                execution.write_text(json.dumps({
                    "model_sha256_before_binding": f"{index + 1:064X}",
                    "input_contract_sha256": f"{index + 10:064X}",
                    "initial_state_contract_sha256": f"{index + 20:064X}",
                    "solver_contract_sha256": f"{index + 30:064X}",
                    "simulation_calls": 0,
                }), encoding="utf-8")
                entries.append({
                    "attempt_id": f"historical_{index}",
                    "execution_path": str(execution),
                    "hypothesis": "retrospective receipt classification",
                    "expected_discriminator": "simulation call count",
                    "stop_condition": "historical receipt ends",
                })
            result = backfill(ledger, entries)
            self.assertEqual(result["imported_attempt_ids"], [
                "historical_0", "historical_1", "historical_2"
            ])
            self.assertEqual(result["review"]["attempt_count"], 3)
            self.assertEqual(result["review"]["trigger"], "historical_backfill_closeout")
            self.assertIn("excludes MATLAB startup", result["review"]["wall_time_basis"])
            self.assertEqual(len(list(ledger.parent.glob("campaign_review_*.json"))), 1)

    def test_time_review_is_evaluated_only_when_registering_at_a_task_boundary(self) -> None:
        ledger = {
            "attempts": [{"attempt_id": "one"}],
            "last_review_attempt_count": 0,
            "created_at": "2026-11-26T00:00:00+00:00",
        }
        from datetime import datetime, timezone
        due, trigger = review_due(ledger, now=datetime(2026, 11, 27, tzinfo=timezone.utc))
        self.assertTrue(due)
        self.assertEqual(trigger, "elapsed_time_at_natural_task_boundary")


if __name__ == "__main__":
    unittest.main()
