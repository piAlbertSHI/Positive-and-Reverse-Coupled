"""Register one completed diagnostic and emit sparse campaign reviews."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any


SCHEMA = "heatdrive_ecc_diagnostic_campaign_v1"
REVIEW_SCHEMA = "heatdrive_ecc_diagnostic_campaign_review_v1"
REVIEW_EVERY_ATTEMPTS = 5
REVIEW_AFTER_HOURS = 24


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest().upper()


def file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest().upper()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _failure_signature(execution: dict[str, Any], result_class: str) -> str:
    failed: list[str] = []
    seed = execution.get("seed_gate", {})
    checks = (
        ("flow", seed.get("flow_gate", {}).get("pass")),
        ("pressure", seed.get("pressure_gate", {}).get("pass")),
        ("ledger", seed.get("exact_ledger_gate", {}).get("pass")),
        ("phase", seed.get("phase_gate", {}).get("pass")),
        ("source_port", seed.get("source_port_gate", {}).get("pass")),
        ("solid_energy", seed.get("solid_energy_gate", {}).get("pass")),
    )
    failed.extend(name for name, passed in checks if passed is False)
    detail = _text(execution.get("failure") or execution.get("sim_error"))
    detail = re.sub(r"(?:[A-Za-z]:)?[/\\][^\s:]+", "<path>", detail)
    if result_class == "preflight_rejection":
        detail = detail or "zero_simulation_calls"
    elif result_class in {"compile_rejection", "initialization_or_solver_rejection"}:
        detail = detail or _text(execution.get("solver_event")) or result_class
    elif failed:
        detail = ",".join(failed)
    signature = {"result_class": result_class, "detail": detail[:500]}
    return digest(signature)


def classify(execution: dict[str, Any]) -> str:
    calls = int(execution.get("simulation_calls") or 0)
    if calls == 0:
        return "preflight_rejection"
    if execution.get("compile_completed") is not True:
        return "compile_rejection"
    if execution.get("physics_completed") is not True:
        return "initialization_or_solver_rejection"
    seed = execution.get("seed_gate")
    if not isinstance(seed, dict) or not seed.get("available"):
        return "bounded_physical_diagnostic_completed"
    if seed.get("mechanism_gates_complete") is not True:
        return "physical_diagnostic_incomplete"
    gate_values = [
        seed.get("flow_gate", {}).get("pass"),
        seed.get("pressure_gate", {}).get("pass"),
        seed.get("exact_ledger_gate", {}).get("pass"),
        seed.get("phase_gate", {}).get("pass"),
        seed.get("source_port_gate", {}).get("pass"),
        seed.get("solid_energy_gate", {}).get("pass"),
    ]
    if all(value is True for value in gate_values):
        return "mechanism_gate_pass"
    if all(value is not None for value in gate_values):
        return "mechanism_gate_failure"
    return "physical_diagnostic_incomplete"


def contract_fingerprints(execution: dict[str, Any]) -> dict[str, str]:
    model_sha = (
        execution.get("model_sha256_before_binding")
        or execution.get("template_model", {}).get("sha256")
        or execution.get("target_model", {}).get("sha256")
        or ""
    ).upper()
    input_sha = execution.get("input_contract_sha256")
    if not input_sha:
        input_sha = digest({
            "c2_inputs": execution.get("c2_inputs", {}).get("sha256"),
            "candidate_library": execution.get("candidate_library", {}).get("sha256"),
            "runner_source": execution.get("runner_source_sha256"),
            "runtime_context_rebind": execution.get("runtime_context_rebind"),
            "commands": execution.get("source_command_hash_shadow"),
            "pump_power_spec": execution.get("source_pump_power_spec"),
            "controller_unchanged": execution.get("original_controller_unchanged"),
            "overrides": {
                key: execution.get(key) for key in (
                    "selected_override", "coordinate_targets", "hydraulic_loss_scale_override",
                    "interface_th_cond_override_W_per_mK", "align_thermal_targets",
                    "cooldown_topology_source", "template_override",
                )
            },
        })
    initial_sha = execution.get("initial_state_contract_sha256") or digest({
        "reference": execution.get("target_model", {}).get("sha256"),
        "adapter_target_package": execution.get("adapter_target_package", {}).get("sha256"),
        "endpoint_source_model": execution.get("endpoint_target_source_model_sha256"),
        "endpoint_template": execution.get("endpoint_target_selected_template_sha256"),
        "spatial_cell_initial_targets": execution.get("spatial_cell_initial_targets"),
        "private_endpoint_targets": execution.get("private_endpoint_targets"),
        "private_endpoint_inventory_targets": execution.get("private_endpoint_inventory_targets"),
        "target_counts": [execution.get("public_target_count"), execution.get("private_endpoint_target_count")],
        "coordinate_options": [execution.get("coordinate_targets"), execution.get("private_endpoint_coordinate_targets")],
    })
    solver_sha = execution.get("solver_contract_sha256") or digest({
        "window_s": execution.get("window_s"),
        "stop_time_s": execution.get("stop_time_s"),
        "local_solver_sample_time_override": execution.get("local_solver_sample_time_override"),
        "runner_source": execution.get("runner_source_sha256"),
    })
    if not model_sha:
        raise ValueError("Execution receipt has no model identity hash")
    return {
        "model_sha256": model_sha,
        "input_contract_sha256": str(input_sha).upper(),
        "initial_state_contract_sha256": str(initial_sha).upper(),
        "solver_contract_sha256": str(solver_sha).upper(),
        "fingerprint_quality": "native_contract_hashes" if execution.get("input_contract_sha256") and execution.get("solver_contract_sha256") and execution.get("initial_state_contract_sha256") else "legacy_receipt_projection",
    }


def attempt_record(execution_path: Path, attempt_id: str, hypothesis: str,
                   expected_discriminator: str, stop_condition: str,
                   wall_budget_s: float | None) -> dict[str, Any]:
    execution = read_json(execution_path)
    result_class = classify(execution)
    fingerprints = contract_fingerprints(execution)
    wall_time = float(execution.get("sim_wall_s") or 0.0)
    if wall_time <= 0:
        wall_time = float(execution.get("wall_time_s") or 0.0)
    physical_time = 0.0
    for ledger in execution.get("routed_ledgers", {}).values():
        times = ledger.get("time_s", [])
        if isinstance(times, list) and times:
            physical_time = max(physical_time, float(times[-1]) - float(times[0]))
        elif isinstance(times, dict):
            # MATLAB compact receipts replace long vectors with scalar bounds.
            # The bounds still support a useful physical-time metric; they do
            # not pretend to preserve the omitted samples.
            if times.get("min") is not None and times.get("max") is not None:
                physical_time = max(physical_time, float(times["max"]) - float(times["min"]))
            elif (times.get("time_start_s") is not None and
                  times.get("time_end_s") is not None):
                physical_time = max(physical_time, float(times["time_end_s"]) -
                                    float(times["time_start_s"]))
    if physical_time == 0 and execution.get("physics_completed") is True:
        physical_time = float(execution.get("stop_time_s") or 0.0)
    contract_key = digest({key: fingerprints[key] for key in (
        "model_sha256", "input_contract_sha256", "initial_state_contract_sha256",
        "solver_contract_sha256",
    )})
    return {
        "attempt_id": attempt_id,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "execution_path": str(execution_path.resolve()),
        "execution_sha256": file_digest(execution_path),
        **fingerprints,
        "execution_contract_sha256": contract_key,
        "hypothesis": hypothesis,
        "expected_discriminator": expected_discriminator,
        "stop_condition": stop_condition,
        "simulation_calls": int(execution.get("simulation_calls") or 0),
        "physical_time_advanced": execution.get("physical_time_advanced") is True,
        "useful_physical_time_s": physical_time,
        "wall_time_s": wall_time,
        "result_class": result_class,
        "failure_signature": _failure_signature(execution, result_class),
        "solver_event": execution.get("solver_event"),
        "physics_completed": execution.get("physics_completed") is True,
        "production_recovery_allowed": execution.get("production_recovery_allowed") is True,
        "periodic_steady_state": False,
        "table4_eligible": execution.get("table4_eligible") is True,
        "wall_budget_s": wall_budget_s,
    }


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def review_due(ledger: dict[str, Any], terminal_failure: bool = False,
               now: datetime | None = None) -> tuple[bool, str]:
    if terminal_failure:
        return True, "terminal_failure_before_next_attempt"
    count = len(ledger["attempts"])
    since = count - int(ledger.get("last_review_attempt_count", 0))
    if since >= REVIEW_EVERY_ATTEMPTS:
        return True, "completed_attempt_threshold"
    now = now or datetime.now(timezone.utc)
    anchor = ledger.get("last_review_at") or ledger.get("created_at")
    if anchor:
        elapsed = (now - datetime.fromisoformat(anchor)).total_seconds() / 3600
        if elapsed >= REVIEW_AFTER_HOURS:
            return True, "elapsed_time_at_natural_task_boundary"
    return False, "not_due"


def build_review(ledger: dict[str, Any], trigger: str, review_id: int) -> dict[str, Any]:
    attempts = ledger["attempts"]
    accepted = [a for a in attempts if a["result_class"] == "mechanism_gate_pass"]
    physical = [a for a in attempts if a["simulation_calls"] > 0]
    wall_by_class: dict[str, float] = {}
    failures: dict[str, list[str]] = {}
    for row in attempts:
        wall_by_class[row["result_class"]] = wall_by_class.get(row["result_class"], 0.0) + row["wall_time_s"]
        if row["result_class"] not in {"mechanism_gate_pass", "bounded_physical_diagnostic_completed"}:
            failures.setdefault(row["failure_signature"], []).append(row["attempt_id"])
    physical_wall = sum(row["wall_time_s"] for row in physical)
    useful_time = sum(row["useful_physical_time_s"] for row in physical)
    return {
        "schema": REVIEW_SCHEMA,
        "campaign_id": ledger["campaign_id"],
        "review_id": review_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "trigger": trigger,
        "attempt_count": len(attempts),
        "preflight_rejections": sum(row["result_class"] == "preflight_rejection" for row in attempts),
        "physical_attempts": len(physical),
        "mechanism_gate_passes": len(accepted),
        "useful_physical_time_s": useful_time,
        "useful_physical_time_per_reported_simulation_hour": useful_time / physical_wall * 3600 if physical_wall else 0.0,
        "wall_time_basis": "sum of execution.sim_wall_s when present; excludes MATLAB startup, compile, preflight, and postprocessing",
        "wall_time_by_result_class_s": wall_by_class,
        "repeated_failure_signatures": [
            {"signature": signature, "attempt_ids": ids}
            for signature, ids in failures.items() if len(ids) > 1
        ],
        "latest_attempt": attempts[-1] if attempts else None,
        "next_discriminating_action": (
            "Diagnose the latest terminal failure before authorizing another attempt."
            if attempts and attempts[-1]["result_class"] not in {"mechanism_gate_pass", "bounded_physical_diagnostic_completed"}
            else "Use the recorded contract hashes and failure signatures to select one bounded, discriminating next action."
        ),
        "governance": {
            "scientific_gates_changed": False,
            "rejected_state_promoted": False,
            "human_facing_per_attempt_updates": False,
        },
    }


def register(ledger_path: Path, execution_path: Path, attempt_id: str,
             hypothesis: str, expected_discriminator: str,
             stop_condition: str, wall_budget_s: float | None) -> dict[str, Any]:
    ledger_path = ledger_path.resolve()
    execution_path = execution_path.resolve()
    campaign_id = ledger_path.parent.name
    if ledger_path.exists():
        ledger = read_json(ledger_path)
        if ledger.get("schema") != SCHEMA or ledger.get("campaign_id") != campaign_id:
            raise ValueError("Campaign ledger schema or identity mismatch")
    else:
        ledger = {
            "schema": SCHEMA,
            "campaign_id": campaign_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "attempts": [],
            "review_count": 0,
            "last_review_at": None,
            "last_review_attempt_count": 0,
        }
    if any(row["attempt_id"] == attempt_id for row in ledger["attempts"]):
        raise ValueError(f"Attempt ID already exists: {attempt_id}")
    row = attempt_record(execution_path, attempt_id, hypothesis,
                         expected_discriminator, stop_condition, wall_budget_s)
    duplicate = next((item for item in ledger["attempts"]
                      if item["execution_contract_sha256"] == row["execution_contract_sha256"]), None)
    if duplicate:
        raise ValueError(
            "Identical model/input/initial-state/solver execution contract already recorded as "
            f"{duplicate['attempt_id']}; do not repeat it."
        )
    ledger["attempts"].append(row)
    terminal = row["result_class"] in {
        "preflight_rejection", "compile_rejection", "initialization_or_solver_rejection",
        "mechanism_gate_failure", "physical_diagnostic_incomplete",
    }
    due, trigger = review_due(ledger, terminal_failure=terminal)
    review = None
    if due:
        review_id = int(ledger["review_count"]) + 1
        review = build_review(ledger, trigger, review_id)
        review_path = ledger_path.parent / f"campaign_review_{review_id:03d}.json"
        if review_path.exists():
            raise FileExistsError(f"Refusing to overwrite review: {review_path}")
        _atomic_json(review_path, review)
        ledger["review_count"] = review_id
        ledger["last_review_at"] = review["created_at"]
        ledger["last_review_attempt_count"] = len(ledger["attempts"])
        ledger["last_review_path"] = str(review_path.resolve())
    _atomic_json(ledger_path, ledger)
    return {"attempt": row, "review": review, "ledger_path": str(ledger_path)}


def backfill(ledger_path: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Import prior immutable receipts and create one retrospective review."""
    ledger_path = ledger_path.resolve()
    campaign_id = ledger_path.parent.name
    if ledger_path.exists():
        ledger = read_json(ledger_path)
        if ledger.get("schema") != SCHEMA or ledger.get("campaign_id") != campaign_id:
            raise ValueError("Campaign ledger schema or identity mismatch")
    else:
        ledger = {
            "schema": SCHEMA,
            "campaign_id": campaign_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "attempts": [],
            "review_count": 0,
            "last_review_at": None,
            "last_review_attempt_count": 0,
        }
    known_ids = {row["attempt_id"] for row in ledger["attempts"]}
    known_contracts = {row["execution_contract_sha256"] for row in ledger["attempts"]}
    imported = []
    for entry in entries:
        attempt_id = str(entry["attempt_id"])
        if attempt_id in known_ids:
            continue
        row = attempt_record(
            Path(entry["execution_path"]).resolve(), attempt_id,
            str(entry["hypothesis"]), str(entry["expected_discriminator"]),
            str(entry["stop_condition"]), entry.get("wall_budget_s"),
        )
        if row["execution_contract_sha256"] in known_contracts:
            raise ValueError(
                f"Historical receipts contain the same execution contract: {attempt_id}"
            )
        ledger["attempts"].append(row)
        imported.append(attempt_id)
        known_ids.add(attempt_id)
        known_contracts.add(row["execution_contract_sha256"])
    needs_policy_refresh = False
    if not imported and ledger.get("last_review_path"):
        prior_path = Path(ledger["last_review_path"])
        if prior_path.is_file():
            prior_review = read_json(prior_path)
            needs_policy_refresh = (
                "physical_time_per_wall_hour" in prior_review
                or "useful_physical_time_per_wall_hour" not in prior_review
            )
    if imported or needs_policy_refresh:
        review_id = int(ledger["review_count"]) + 1
        review_path = ledger_path.parent / f"campaign_review_{review_id:03d}.json"
        if review_path.exists():
            raise FileExistsError(f"Refusing to overwrite review: {review_path}")
        trigger = "historical_backfill_closeout" if imported else "historical_metric_label_correction"
        review = build_review(ledger, trigger, review_id)
        review["historical_backfill_attempt_ids"] = imported
        _atomic_json(review_path, review)
        ledger["review_count"] = review_id
        ledger["last_review_at"] = review["created_at"]
        ledger["last_review_attempt_count"] = len(ledger["attempts"])
        ledger["last_review_path"] = str(review_path.resolve())
        _atomic_json(ledger_path, ledger)
    else:
        review = None
    return {"imported_attempt_ids": imported, "review": review, "ledger_path": str(ledger_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--execution", type=Path, required=True)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--hypothesis", required=True)
    parser.add_argument("--expected-discriminator", required=True)
    parser.add_argument("--stop-condition", required=True)
    parser.add_argument("--wall-budget-s", type=float)
    parser.add_argument("--backfill-json", type=Path)
    args = parser.parse_args()
    if args.wall_budget_s is not None and args.wall_budget_s <= 0:
        parser.error("--wall-budget-s must be positive")
    if args.backfill_json:
        result = backfill(args.ledger, read_json(args.backfill_json)["attempts"])
        print(json.dumps({
            "imported_attempt_ids": result["imported_attempt_ids"],
            "review_written": result["review"] is not None,
            "ledger_path": result["ledger_path"],
        }, indent=2))
        return 0
    result = register(args.ledger, args.execution, args.attempt_id,
                      args.hypothesis, args.expected_discriminator,
                      args.stop_condition, args.wall_budget_s)
    print(json.dumps({
        "attempt_id": result["attempt"]["attempt_id"],
        "result_class": result["attempt"]["result_class"],
        "simulation_calls": result["attempt"]["simulation_calls"],
        "useful_physical_time_s": result["attempt"]["useful_physical_time_s"],
        "review_written": result["review"] is not None,
        "ledger_path": result["ledger_path"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
