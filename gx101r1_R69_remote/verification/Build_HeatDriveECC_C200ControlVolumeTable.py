"""Build a hash-bound C200 control-volume and Eq.9/Eq.10 evidence snapshot."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any


STATUS_BY_VOLUME = {
    "CHEX boundary heat sensor": "CHEX_sensor_and_boundary",
    "SHEX fluid reservoir": "SHEX_fluid",
    "HHEX fluid reservoir": "HHEX_fluid",
    "CHEX fluid node": "CHEX_fluid",
    "SMA solid bed": "SMA_solid",
    "SE solid bed": "SE_solid",
    "SMA/SE route buffers": "buffers",
    "finite connecting pipes/manifolds": "pipes_and_manifolds",
    "SMA and SE pumps": "pumps",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest().upper()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def classify_status(volume: str, status: dict[str, Any]) -> str:
    key = STATUS_BY_VOLUME.get(volume)
    if key is None:
        return "not_classified_in_reaudit_summary"
    return str(status.get(key, "not_reported"))


def build(repo: Path, output_dir: Path) -> dict[str, Any]:
    remote = repo / "gx101r1_R69_remote"
    freeze_path = remote / "verification" / "c200_mainline_freeze_contract.json"
    freeze = read_json(freeze_path)
    result_path = remote / Path(freeze["result_relative_path"])
    checkpoint_path = remote / Path(freeze["checkpoint_relative_path"])
    result_sha = sha256(result_path)
    checkpoint_sha = sha256(checkpoint_path)
    if result_sha != freeze["result_sha256"].upper():
        raise ValueError("Frozen C200 result SHA-256 does not match its contract")
    if checkpoint_sha != freeze["checkpoint_sha256"].upper():
        raise ValueError("Frozen C200 checkpoint SHA-256 does not match its contract")

    contract_path = remote / "outputs_storage_audit" / "c200_control_volume_contract_20261003" / "control_volume_contract.json"
    audit_path = remote / "outputs_storage_audit" / "c200_control_volume_reaudit_20261128.json"
    contract = read_json(contract_path)
    audit = read_json(audit_path)
    actual_status = audit["control_volume_status"]
    missing = set(audit["missing_for_outer_solve"])

    rows = []
    for row in contract["rows"]:
        volume = row["control_volume"]
        status_key = STATUS_BY_VOLUME.get(volume)
        rows.append({
            **row,
            "measured_evidence_status": classify_status(volume, actual_status),
            "status_key": status_key or "",
            "missing_for_outer_solve": status_key in missing if status_key else None,
            "status_source": str(audit_path),
        })

    eq_rows = [row for row in contract["equations"] if row["metric"] in {
        "Eq.9 temperature lift", "Eq.10 cooling power",
        "Eq.10 specific cooling power", "CHEX sensor cross-check",
        "mean pump power", "hydraulic COP diagnostic",
        "modeled thermal first-law residual", "closed-loop fluid mass drift",
    }]
    snapshot = {
        "schema": "heatdrive_ecc_c200_control_volume_table_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "scope": "C200 frozen benchmark evidence and current control-volume completeness; no state restore authorization",
        "freeze": {
            "freeze_contract_path": str(freeze_path.resolve()),
            "freeze_contract_sha256": sha256(freeze_path),
            "physical_result_path": str(result_path.resolve()),
            "physical_result_sha256": result_sha,
            "final_operating_point_path": str(checkpoint_path.resolve()),
            "final_operating_point_sha256": checkpoint_sha,
            "unique_mainline_recovery_reference": "final_operating_point.mat",
            "state_reset": False,
        },
        "source_contract": {
            "control_volume_contract_path": str(contract_path.resolve()),
            "control_volume_contract_sha256": sha256(contract_path),
            "control_volume_contract_schema": contract["schema"],
            "reaudit_path": str(audit_path.resolve()),
            "reaudit_sha256": sha256(audit_path),
            "reaudit_schema": audit["schema"],
        },
        "sampling_contract": contract["sampling_contract"],
        "mass_basis_contract": contract["mass_basis_contract"],
        "control_volumes": rows,
        "equations": eq_rows,
        "performance_window": audit["performance_window"],
        "periodic_conflict": audit["periodic_flag_conflict"],
        "eligibility": {
            "actual_complete_control_volume_observations": all(
                value == "complete" for value in actual_status.values()
            ),
            "outer_solve_eligible": bool(audit["outer_solve_eligible"]),
            "paired_table4_eligible": bool(audit["paired_table4_eligible"]),
            "strict_table4_pass": bool(audit["performance_window"]["strict_table4_pass"]),
            "decision": audit["decision"],
        },
        "governance": {
            "structure_contract_is_not_measured_evidence": True,
            "rejected_results_may_resume": False,
            "failed_result_promoted": False,
            "scientific_gates_changed": False,
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "c200_control_volume_table.json", snapshot)
    with (output_dir / "c200_control_volume_table.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = ["control_volume", "domain", "inventory_or_storage", "mass_boundary",
                  "energy_boundary", "logged_signals", "audit_role",
                  "measured_evidence_status", "missing_for_outer_solve", "status_key"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({field: row.get(field, "") for field in fields} for row in rows)
    return snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--output-dir", type=Path,
        default=Path(__file__).resolve().parents[1] / "outputs_storage_audit" / "c200_control_volume_table_20261129",
    )
    args = parser.parse_args()
    snapshot = build(args.repo.resolve(), args.output_dir.resolve())
    print(json.dumps({
        "schema": snapshot["schema"],
        "result_sha256": snapshot["freeze"]["physical_result_sha256"],
        "final_operating_point_sha256": snapshot["freeze"]["final_operating_point_sha256"],
        "outer_solve_eligible": snapshot["eligibility"]["outer_solve_eligible"],
        "paired_table4_eligible": snapshot["eligibility"]["paired_table4_eligible"],
        "output_dir": str(args.output_dir.resolve()),
    }, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
