"""Create an immutable diagnostic runtime-input clone for the split38 short probe."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Any


BUILDER_RELATIVE = Path("gx101r1_R69_remote/Build_HeatDriveECC_EighthRound_Simulink_Model.m")
BASELINE_COMMIT = "ba08a568bd3f6f343bcefdc92578b0d7fb6c14cc"
TOPOLOGY_CHANGE_COMMIT = "ac14eff9c9d63b4398d5ea1bd30e772d11b5c220"
EXPECTED_BASELINE_SHA256 = "F9E8437055F63739609CA8940E61AB7B5BD61B391EF1E29C24DED6F40726E78B"
EXPECTED_CURRENT_SHA256 = "92E1BD327446845E1CFABB20E93C3B51369C315B2811CCE0D8A1AB42445F8004"
EXPECTED_CHANGE_DIFF_SHA256 = "000940281E17BFCF940A514225D92C7747A6BF50A8397988BA524DC9877924E0"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha256(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def verify_runtime_source_change(repo: Path, plan: dict[str, Any]) -> dict[str, Any]:
    mismatches = []
    for row in plan.get("original_sources", []):
        source = Path(row["path"])
        actual = sha256(source) if source.is_file() else "MISSING"
        if actual != row["sha256"].upper():
            mismatches.append({"path": str(source), "expected_sha256": row["sha256"].upper(), "actual_sha256": actual})
    if len(mismatches) != 1:
        raise ValueError(f"Expected exactly one stale original-source hash, found {len(mismatches)}")

    mismatch = mismatches[0]
    builder = (repo / BUILDER_RELATIVE).resolve()
    if Path(mismatch["path"]).resolve() != builder:
        raise ValueError("The sole source mismatch is not the reviewed model builder.")
    if mismatch["expected_sha256"] != EXPECTED_BASELINE_SHA256:
        raise ValueError("The archived C2 builder SHA differs from the reviewed baseline.")
    if mismatch["actual_sha256"] != EXPECTED_CURRENT_SHA256:
        raise ValueError("The current builder SHA differs from the reviewed topology-only change.")

    baseline_source = git_bytes(repo, "show", f"{BASELINE_COMMIT}:{BUILDER_RELATIVE.as_posix()}")
    changed_source = git_bytes(repo, "show", f"{TOPOLOGY_CHANGE_COMMIT}:{BUILDER_RELATIVE.as_posix()}")
    diff = git_bytes(repo, "diff", "--binary", BASELINE_COMMIT, TOPOLOGY_CHANGE_COMMIT, "--", BUILDER_RELATIVE.as_posix())
    if sha256_bytes(baseline_source) != EXPECTED_BASELINE_SHA256:
        raise ValueError("Baseline commit does not reproduce the C2-locked builder hash.")
    if sha256_bytes(changed_source) != EXPECTED_CURRENT_SHA256:
        raise ValueError("Topology-change commit does not reproduce the current builder hash.")
    if sha256_bytes(diff) != EXPECTED_CHANGE_DIFF_SHA256:
        raise ValueError("The reviewed builder change is not the expected topology-only diff.")
    if sha256(builder) != EXPECTED_CURRENT_SHA256:
        raise ValueError("Working-tree builder differs from its committed version.")
    dirty = subprocess.check_output(
        ["git", "-C", str(repo), "status", "--porcelain", "--", str(BUILDER_RELATIVE)], text=True
    ).strip()
    if dirty:
        raise ValueError("Do not rebind an uncommitted builder source.")

    return {
        **mismatch,
        "baseline_commit": BASELINE_COMMIT,
        "current_source_commit": TOPOLOGY_CHANGE_COMMIT,
        "change_diff_sha256": EXPECTED_CHANGE_DIFF_SHA256,
        "change_scope": "Adds only an opt-in diagnostic cooldown-topology merge guarded by diagnostic_cooldown_topology_source_path.",
        "C2_workspace_used_for_command_data": True,
        "C2_workspace_used_as_operating_state": False,
        "source_rebind_scope": "runtime input rehydration only; original C2 plan/input/execution remain unchanged",
    }


def rebind_single_source_hash(
    plan: dict[str, Any], source_path: Path, old_sha256: str, current_sha256: str
) -> None:
    matches = [
        row for row in plan.get("original_sources", [])
        if Path(row["path"]).resolve() == source_path.resolve()
    ]
    if len(matches) != 1 or matches[0]["sha256"].upper() != old_sha256.upper():
        raise ValueError("The cloned plan does not contain the single reviewed old source hash.")
    matches[0]["sha256"] = current_sha256.upper()


def prepare(
    repo: Path,
    c2_inputs_path: Path,
    c2_inputs_sha256: str,
    shadow_path: Path,
    build_record_path: Path,
    manifest_path: Path,
    output_root: Path,
    receipt_path: Path,
) -> dict[str, Any]:
    if output_root.exists() or receipt_path.exists():
        raise FileExistsError("Runtime-rebind output and receipt must both be fresh.")
    if sha256(c2_inputs_path) != c2_inputs_sha256.upper():
        raise ValueError("C2 input SHA-256 mismatch.")
    c2 = read_json(c2_inputs_path)
    program_path = Path(c2["program"]["path"])
    if sha256(program_path) != c2["program"]["sha256"].upper():
        raise ValueError("Original C2 program manifest changed.")
    program = read_json(program_path)
    plan_path = Path(program["blow_plan_path"])
    if sha256(plan_path) != program["blow_plan_sha256"].upper():
        raise ValueError("Original C2 blow plan changed.")
    plan = read_json(plan_path)
    source_exception = verify_runtime_source_change(repo, plan)

    for row in plan.get("component_dependencies", []):
        for key_path, key_sha in (("path", "sha256"), ("library_path", "library_sha256")):
            if key_path in row and sha256(Path(row[key_path])) != row[key_sha].upper():
                raise ValueError(f"Changed C2 component dependency: {row[key_path]}")
    workspace_path = Path(plan["workspace_path"])
    if sha256(workspace_path) != plan["workspace_sha256"].upper():
        raise ValueError("C2 runtime workspace changed.")
    options_path = Path(plan["source_root"]) / "CV_options.mat"
    if sha256(options_path) != plan["source_options_sha256"].upper():
        raise ValueError("C2 source options changed.")
    source_execution_path = Path(c2["source_execution"]["path"])
    if sha256(source_execution_path) != c2["source_execution"]["sha256"].upper():
        raise ValueError("C2 source execution receipt changed.")

    shadow = read_json(shadow_path)
    shadow_c2 = shadow["inputs"]["c2_inputs"]
    if Path(shadow_c2["path"]).resolve() != c2_inputs_path.resolve() or shadow_c2["sha256"].upper() != c2_inputs_sha256.upper():
        raise ValueError("Controller shadow evidence is bound to a different C2 input.")
    if not shadow.get("controller_numeric_and_command_binding_equivalent"):
        raise ValueError("Controller shadow contract did not pass.")
    if shadow.get("dynamic_controller_output_equivalence_simulated") is not False:
        raise ValueError("Unexpected dynamic-equivalence scope in shadow receipt.")
    build = read_json(build_record_path)
    manifest = read_json(manifest_path)
    if sha256(build_record_path) != shadow["inputs"]["build_receipt"]["sha256"].upper():
        raise ValueError("Build receipt differs from controller shadow evidence.")
    if sha256(manifest_path) != shadow["inputs"]["build_manifest"]["sha256"].upper():
        raise ValueError("Build manifest differs from controller shadow evidence.")
    candidate = Path(build["output_model_path"])
    if sha256(candidate) != build["output_model_sha256"].upper():
        raise ValueError("Split38 candidate model changed.")
    if candidate.resolve() != Path(shadow["inputs"]["split38_candidate_model"]["path"]).resolve():
        raise ValueError("Candidate model identity differs from controller shadow evidence.")
    if manifest["target_model"]["sha256"].upper() != build["target_model_sha256"].upper():
        raise ValueError("Structural build target is not the manifest-bound model.")
    if build.get("simulation_calls") != 0 or build.get("operating_point_imported") is not False:
        raise ValueError("The split38 source build is not state-free structural evidence.")

    expected_variable_names = set(read_json(source_execution_path).get("commands", {}))
    if expected_variable_names != set(shadow["command_variable_sha256"]):
        raise ValueError("C2 execution and controller-shadow command-hash sets differ.")
    if not shadow["command_hash_coverage"]["pass"]:
        raise ValueError("Controller shadow did not cover all command source hashes.")

    output_root.mkdir(parents=True)
    new_plan = copy.deepcopy(plan)
    rebind_single_source_hash(
        new_plan,
        Path(source_exception["path"]),
        source_exception["expected_sha256"],
        source_exception["actual_sha256"],
    )
    new_plan["diagnostic_runtime_rebind"] = {
        "schema": "ecc_sma_hydraulic_runtime_source_rebind_v1",
        "source_exception": source_exception,
        "original_plan_path": str(plan_path),
        "original_plan_sha256": sha256(plan_path),
        "not_a_C2_reexecution": True,
        "state_imported": False,
        "scientific_gates_changed": False,
    }
    cloned_plan_path = output_root / "runtime_blow_plan.json"
    cloned_plan_path.write_text(json.dumps(new_plan, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    new_program = copy.deepcopy(program)
    new_program["blow_plan_path"] = str(cloned_plan_path)
    new_program["blow_plan_sha256"] = sha256(cloned_plan_path)
    cloned_program_path = output_root / "runtime_program.json"
    cloned_program_path.write_text(json.dumps(new_program, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    new_c2 = copy.deepcopy(c2)
    new_c2["program"] = {"path": str(cloned_program_path), "sha256": sha256(cloned_program_path)}
    new_c2["runtime_context_rebind"] = {
        "schema": "ecc_sma_hydraulic_runtime_rebind_context_v1",
        "receipt_path": str(receipt_path.resolve()),
        "controller_shadow_receipt": {"path": str(shadow_path.resolve()), "sha256": sha256(shadow_path)},
        "build_receipt": {"path": str(build_record_path.resolve()), "sha256": sha256(build_record_path)},
        "candidate_model_path": str(candidate.resolve()),
        "candidate_model_sha256": build["output_model_sha256"].upper(),
        "source_exception": source_exception,
        "dynamic_controller_output_equivalence_simulated": False,
        "simulation_calls": 0,
        "state_imported": False,
    }
    cloned_inputs_path = output_root / "runtime_inputs.json"
    cloned_inputs_path.write_text(json.dumps(new_c2, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    receipt = {
        "schema": "ecc_sma_hydraulic_runtime_rebind_v1",
        "scope": "derived diagnostic command-runtime context; original C2 inputs and plan are immutable",
        "source_exception": source_exception,
        "original_c2_inputs": {"path": str(c2_inputs_path.resolve()), "sha256": sha256(c2_inputs_path)},
        "derived_inputs": {"path": str(cloned_inputs_path.resolve()), "sha256": sha256(cloned_inputs_path)},
        "derived_program": {"path": str(cloned_program_path.resolve()), "sha256": sha256(cloned_program_path)},
        "derived_plan": {"path": str(cloned_plan_path.resolve()), "sha256": sha256(cloned_plan_path)},
        "workspace": {"path": str(workspace_path), "sha256": plan["workspace_sha256"].upper()},
        "source_options": {"path": str(options_path), "sha256": plan["source_options_sha256"].upper()},
        "source_execution": {"path": str(source_execution_path), "sha256": sha256(source_execution_path)},
        "controller_shadow_receipt": {"path": str(shadow_path.resolve()), "sha256": sha256(shadow_path)},
        "build_receipt": {"path": str(build_record_path.resolve()), "sha256": sha256(build_record_path)},
        "build_manifest": {"path": str(manifest_path.resolve()), "sha256": sha256(manifest_path)},
        "candidate_model": {"path": str(candidate.resolve()), "sha256": build["output_model_sha256"].upper()},
        "command_variable_count": len(expected_variable_names),
        "command_hashes_source": "immutable C2 source_execution.commands; short runner must reproduce every hash before simulation",
        "simulation_calls": 0,
        "state_imported": False,
        "operating_point_written": False,
        "seed_authorized": False,
        "continuation_authorized": False,
        "outer_solve_authorized": False,
        "table4_authorized": False,
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    if receipt_path.exists():
        raise FileExistsError(f"Do not overwrite runtime rebind receipt: {receipt_path}")
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--c2-inputs", type=Path, required=True)
    parser.add_argument("--c2-inputs-sha256", required=True)
    parser.add_argument("--controller-shadow", type=Path, required=True)
    parser.add_argument("--build-record", type=Path, required=True)
    parser.add_argument("--build-manifest", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    receipt = prepare(
        args.repo.resolve(), args.c2_inputs.resolve(), args.c2_inputs_sha256,
        args.controller_shadow.resolve(), args.build_record.resolve(),
        args.build_manifest.resolve(), args.output_root.resolve(), args.receipt.resolve(),
    )
    print(json.dumps({
        "schema": receipt["schema"],
        "derived_inputs": receipt["derived_inputs"],
        "source_exception": receipt["source_exception"],
        "simulation_calls": 0,
        "decision": "ready_for_command_hash_shadow_check",
    }, ensure_ascii=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
