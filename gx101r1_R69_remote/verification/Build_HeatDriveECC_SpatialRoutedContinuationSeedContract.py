"""Derive a compact, hash-bound input contract from a passed split38 seed."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


SCHEMA = "ecc_sma_spatial_routed_continuation_seed_contract_v1"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def build(execution_path: Path, output_path: Path) -> dict[str, Any]:
    execution_path = execution_path.resolve()
    execution = read_json(execution_path)
    assert execution.get("schema") == "ecc_sma_spatial_routed_full_short_v1"
    seed = execution.get("seed_gate")
    assert isinstance(seed, dict) and seed.get("available")
    assert seed.get("mechanism_gates_complete") is True
    assert seed.get("flow_gate", {}).get("pass") is True
    assert seed.get("pressure_gate", {}).get("pass") is True
    assert seed.get("exact_ledger_gate", {}).get("pass") is True
    assert seed.get("phase_gate", {}).get("pass") is True
    assert seed.get("source_port_gate", {}).get("pass") is True
    assert seed.get("solid_energy_gate", {}).get("pass") is True
    assert execution.get("simulation_calls") == 1
    assert execution.get("physical_time_advanced") is True
    assert execution.get("production_recovery_allowed") is False
    assert execution.get("restart_eligible") is False
    assert execution.get("table4_eligible") is False

    inventory_path = Path(str(execution.get("private_endpoint_inventory_json", "")))
    inventory_record = {"path": str(inventory_path)}
    if inventory_path.is_file():
        inventory_record["sha256"] = sha256(inventory_path)
    output = {
        "schema": SCHEMA,
        "created_from_execution_path": str(execution_path),
        "created_from_execution_sha256": sha256(execution_path),
        "execution_commit": execution.get("execution_commit"),
        "source_model": execution.get("c2_inputs", {}).get("path"),
        "source_model_sha256": execution.get("endpoint_target_source_model_sha256"),
        "candidate_template_sha256": execution.get("template_model", {}).get("sha256"),
        "prepared_model_path": execution.get("target_model", {}).get("path"),
        "prepared_model_sha256": execution.get("target_model", {}).get("sha256"),
        "candidate_library": execution.get("candidate_library"),
        "runtime_context_rebind": execution.get("runtime_context_rebind"),
        "adapter_target_package": execution.get("adapter_target_package"),
        "private_endpoint_inventory_json": inventory_record,
        "public_target_contract": {
            "c2_inputs_path": execution.get("c2_inputs", {}).get("path"),
            "c2_inputs_sha256": execution.get("c2_inputs", {}).get("sha256"),
            "skipped_replaced_block_targets": execution.get("skipped_replaced_block_targets", []),
            "spatial_cell_initial_targets": execution.get("spatial_cell_initial_targets", {}),
        },
        "private_endpoint_targets": execution.get("private_endpoint_targets", []),
        "private_endpoint_inventory_targets": execution.get("private_endpoint_inventory_targets", []),
        "controller_contract": {
            "command_shadow": execution.get("source_command_hash_shadow"),
            "pump_power_spec": execution.get("source_pump_power_spec"),
            "pump_power_spec_match": execution.get("source_pump_power_spec_match"),
            "controller_unchanged": execution.get("original_controller_unchanged"),
        },
        "solver_contract": execution.get("solver_contract"),
        "solver_contract_sha256": execution.get("solver_contract_sha256"),
        "initial_state_contract": execution.get("initial_state_contract"),
        "initial_state_contract_sha256": execution.get("initial_state_contract_sha256"),
        "input_contract_sha256": execution.get("input_contract_sha256"),
        "seed_gate_mat_path": seed.get("mat_path"),
        "seed_gate_mat_sha256": seed.get("mat_sha256"),
        "seed_gate_summary": {
            "flow_gate": seed.get("flow_gate"),
            "pressure_gate": seed.get("pressure_gate"),
            "exact_ledger_gate": seed.get("exact_ledger_gate"),
            "phase_gate": seed.get("phase_gate"),
            "source_port_gate": seed.get("source_port_gate"),
            "solid_energy_gate": seed.get("solid_energy_gate"),
        },
        "authorization": {
            "simulation_calls_in_builder": 0,
            "state_imported": False,
            "production_recovery_allowed": False,
            "long_continuation_authorized": False,
            "outer_solve_allowed": False,
            "table4_eligible": False,
        },
        "claim_boundary": "Compact input contract only; it is not a checkpoint, periodic result, recovery authority, outer-solve input, or Table 4 evidence.",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("execution", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    value = build(args.execution, args.output)
    print(json.dumps({
        "schema": value["schema"],
        "execution_sha256": value["created_from_execution_sha256"],
        "prepared_model_sha256": value["prepared_model_sha256"],
        "seed_gate_mat_sha256": value["seed_gate_mat_sha256"],
        "long_continuation_authorized": value["authorization"]["long_continuation_authorized"],
    }, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
