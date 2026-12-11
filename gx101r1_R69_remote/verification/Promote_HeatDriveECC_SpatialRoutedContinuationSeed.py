"""Promote one fully observed split38 seed to a bounded continuation authority.

Promotion is deliberately separate from the short runner.  A seed may be a
valid physical diagnostic while still lacking the evidence needed for a long
chain.  This command checks the registered execution and writes only a small
hash-bound authority receipt; it never starts MATLAB or imports state.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


SCHEMA = "ecc_sma_spatial_routed_continuation_authority_v1"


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


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def promote(execution_path: Path, continuation_contract_path: Path,
            campaign_ledger_path: Path, attempt_id: str,
            output_path: Path) -> dict[str, Any]:
    execution_path = execution_path.resolve()
    continuation_contract_path = continuation_contract_path.resolve()
    campaign_ledger_path = campaign_ledger_path.resolve()
    execution = read_json(execution_path)
    base_contract = read_json(continuation_contract_path)
    ledger = read_json(campaign_ledger_path)
    gate = execution.get("seed_gate")
    require(execution.get("schema") == "ecc_sma_spatial_routed_full_short_v1",
            "Unexpected split38 execution schema")
    require(base_contract.get("schema") ==
            "ecc_sma_spatial_routed_continuation_contract_v1",
            "Unexpected base continuation contract schema")
    require(ledger.get("schema") == "heatdrive_ecc_diagnostic_campaign_v1",
            "Unexpected campaign ledger schema")
    require(isinstance(gate, dict), "Execution has no seed_gate receipt")

    required_execution = {
        "simulation_calls": 1,
        "physical_time_advanced": True,
        "physics_completed": True,
        "operating_point_written": False,
        "state_imported": False,
        "production_recovery_allowed": False,
        "restart_eligible": False,
        "table4_eligible": False,
    }
    for name, expected in required_execution.items():
        require(execution.get(name) == expected,
                f"Execution authorization field failed: {name}")
    require(execution.get("solver_contract", {}).get("stop_time_s") == 10,
            "Promotion requires the registered 10 s seed window")
    require(execution.get("failure", "") == "", "Seed execution contains failure text")

    required_gates = {
        "available": True,
        "mechanism_gates_complete": True,
        "phase_gate_evaluated": True,
        "source_port_gate_evaluated": True,
    }
    for name, expected in required_gates.items():
        require(gate.get(name) == expected, f"Seed gate field failed: {name}")
    for name in ("flow_gate", "pressure_gate", "exact_ledger_gate",
                 "phase_gate", "solid_energy_gate", "source_port_gate",
                 "se_pressure_gate"):
        require(gate.get(name, {}).get("pass") is True,
                f"Seed gate did not pass: {name}")
    require(not gate.get("missing") and not gate.get("mechanism_missing"),
            "Seed gate has missing observations")

    attempts = ledger.get("attempts", [])
    attempt = next((row for row in attempts if row.get("attempt_id") == attempt_id), None)
    require(attempt is not None, f"Execution is not registered as {attempt_id}")
    execution_sha = sha256(execution_path)
    require(attempt.get("execution_sha256") == execution_sha,
            "Campaign registration does not match the execution receipt")
    require(attempt.get("result_class") == "mechanism_gate_pass",
            "Campaign registration is not a mechanism-gate pass")
    for key in ("model_sha256", "input_contract_sha256",
                "initial_state_contract_sha256", "solver_contract_sha256"):
        require(attempt.get(key) == execution.get(
            "model_sha256_before_binding" if key == "model_sha256" else key),
                f"Campaign fingerprint mismatch: {key}")

    seed_mat = Path(gate["mat_path"]).resolve()
    require(seed_mat.is_file(), f"Missing seed signal packet: {seed_mat}")
    require(sha256(seed_mat) == gate.get("mat_sha256"),
            "Seed signal packet SHA-256 mismatch")
    observation = execution.get("observation_contract")
    require(isinstance(observation, dict) and observation.get("schema") ==
            "ecc_sma_spatial_routed_dual_flow_observation_contract_v1",
            "Missing dual-flow observation contract")

    value = {
        "schema": SCHEMA,
        "created_from_execution": {
            "path": str(execution_path),
            "sha256": execution_sha,
        },
        "campaign_registration": {
            "path": str(campaign_ledger_path),
            "attempt_id": attempt_id,
            "execution_sha256": execution_sha,
        },
        "base_continuation_contract": {
            "path": str(continuation_contract_path),
            "sha256": sha256(continuation_contract_path),
        },
        "model": execution.get("template_model"),
        "candidate_library": execution.get("candidate_library"),
        "runtime_context_rebind": execution.get("runtime_context_rebind"),
        "adapter_target_package": execution.get("adapter_target_package"),
        "private_endpoint_inventory_json": execution.get("private_endpoint_inventory_json"),
        "input_contract_sha256": execution.get("input_contract_sha256"),
        "initial_state_contract_sha256": execution.get("initial_state_contract_sha256"),
        "solver_contract": execution.get("solver_contract"),
        "solver_contract_sha256": execution.get("solver_contract_sha256"),
        "observation_contract": observation,
        "seed_gate": {
            "mat_path": str(seed_mat),
            "mat_sha256": gate.get("mat_sha256"),
            "flow_gate": gate.get("flow_gate"),
            "pressure_gate": gate.get("pressure_gate"),
            "se_pressure_gate": gate.get("se_pressure_gate"),
            "exact_ledger_gate": gate.get("exact_ledger_gate"),
            "phase_gate": gate.get("phase_gate"),
            "solid_energy_gate": gate.get("solid_energy_gate"),
            "source_port_gate": gate.get("source_port_gate"),
        },
        "controller_contract": {
            "command_shadow": execution.get("source_command_hash_shadow"),
            "pump_power_spec": execution.get("source_pump_power_spec"),
            "pump_power_spec_match": execution.get("source_pump_power_spec_match"),
            "controller_unchanged": execution.get("original_controller_unchanged"),
        },
        "authorization": {
            "long_continuation_authorized": True,
            "cold_seed_only_until_first_accepted_segment": True,
            "c200_state_import_allowed": False,
            "operating_point_imported": False,
            "failed_segment_may_resume": False,
            "failed_segment_may_interpolate": False,
            "outer_solve_allowed": False,
            "sensitivity_allowed": False,
            "paired_table4_allowed": False,
        },
        "claim_boundary": (
            "This receipt authorizes one split38 20-cycle continuation chain only. "
            "It does not establish periodic steady state, Table 4 reproduction, "
            "validation, or production recovery from C200."
        ),
    }
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n",
                           encoding="utf-8")
    value["authority_sha256"] = sha256(output_path)
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution", type=Path, required=True)
    parser.add_argument("--continuation-contract", type=Path, required=True)
    parser.add_argument("--campaign-ledger", type=Path, required=True)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    value = promote(args.execution, args.continuation_contract,
                    args.campaign_ledger, args.attempt_id, args.output)
    print(json.dumps({
        "schema": value["schema"],
        "authority_path": str(args.output.resolve()),
        "authority_sha256": value["authority_sha256"],
        "long_continuation_authorized": value["authorization"]["long_continuation_authorized"],
    }, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
