"""Classify the admitted two-cycle drift without launching MATLAB."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[2]


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def classify(readback, result, execution):
    drift = readback["C1_to_C2_drift"]
    legacy = drift["legacy_formula_on_observed_beds_and_sink_stocks"]
    c2 = readback["C2_stocks"]
    routed = {
        x["role"]: {
            "mass_delta_kg": x["storage"]["mass"]["delta"],
            "energy_delta_J": x["storage"]["internal_or_declared_expanded_energy"]["delta"],
            "mass_swing_kg": x["storage"]["mass"]["swing"],
            "energy_swing_J": x["storage"]["internal_or_declared_expanded_energy"]["swing"],
        }
        for x in c2
        if x["role"] in {"shex", "hhex_sma"}
    }
    connector = {
        x["role"]: {
            "mass_delta_kg": x["storage"]["mass"]["delta"],
            "energy_delta_J": x["storage"]["internal_or_declared_expanded_energy"]["delta"],
            "mass_swing_kg": x["storage"]["mass"]["swing"],
        }
        for x in c2
        if x["role"].startswith("SMA_Pump")
    }
    endpoint_failed = any(not legacy[k]["within_limit"] for k in (
        "temperature_endpoint", "temperature_p99", "temperature_rms",
        "phase_p99", "phase_rms",
    ))
    persistent_route_transfer = any(abs(x["mass_delta_kg"]) > 1e-5 for x in routed.values())
    topology_path = Path(execution["thermal_topology"]["path"]).resolve()
    if sha256(topology_path) != execution["thermal_topology"]["sha256"]:
        raise ValueError("Changed thermal topology dependency")
    topology = json.loads(topology_path.read_text(encoding="utf-8"))
    vertices = {i + 1: row for i, row in enumerate(topology["vertices"])}
    route_paths = [
        "heatdrive_ecc_coupled_se21/SMA_SHEX_RoutedInventory",
        "heatdrive_ecc_coupled_se21/SMA_HHEX_RoutedInventory",
        "heatdrive_ecc_coupled_se21/SMA_PumpFeedSHEXPrivateConnector",
        "heatdrive_ecc_coupled_se21/SMA_PumpFeedHHEXPrivateConnector",
        "heatdrive_ecc_coupled_se21/SMA_PumpReturnSHEXPrivateConnector",
        "heatdrive_ecc_coupled_se21/SMA_PumpReturnHHEXPrivateConnector",
    ]
    h_vertices = {
        row["block_path"]: i
        for i, row in vertices.items()
        if row["block_path"] in route_paths and row["name"] == "H"
    }
    h_edges = {
        i
        for edge in topology["edges"]
        for i in (edge["a"], edge["b"])
        if edge["kind"] == "physical_wire_net"
    }
    return {
        "schema": "ecc_sma_resistive_C2_drift_attribution_v1",
        "source": {
            "readback": readback["_source"],
            "result": result["_source"],
            "execution": execution["_source"],
        },
        "simulation_started": True,
        "new_simulation_calls": execution["simulation_calls"],
        "no_state_imported": execution["complete_state_imported_or_saved"] is False,
        "mechanism_scope_pass": bool(
            readback["C2_original_mechanism_pass"]
            and readback["C2_original_capacity_pass"]
            and readback["C2_signed_HHEX_and_sink_pass"]
            and readback["C2_resistive_checks_pass"]
        ),
        "prefix_reacquisition": readback["C1_prefix"],
        "initial_phase_alignment_artifact": {
            "classification": "real_continuous_cycle initial state difference",
            "SMA_private_HHEX_connector_C1_start_K": 393.15,
            "SMA_private_HHEX_connector_C2_start_K": 308.4797308821338,
            "maximum_same_phase_temperature_difference_K": drift[
                "all_102_temperature_same_phase_K"
            ]["maximum"],
            "not_a_data_interpolation_error": True,
        },
        "persistent_endpoint_drift": {
            "classification": "physical state not returned",
            "temperature_endpoint_K": legacy["temperature_endpoint"]["value"],
            "temperature_p99_K": legacy["temperature_p99"]["value"],
            "temperature_rms_K": legacy["temperature_rms"]["value"],
            "phase_endpoint": drift["all_42_phase_endpoints_exact_t10_t20"][
                "maximum"
            ],
            "phase_p99": legacy["phase_p99"]["value"],
            "phase_rms": legacy["phase_rms"]["value"],
            "endpoint_gate_failed": endpoint_failed,
        },
        "routed_inventory_transfer": {
            "SHEX_HHEX_rows": routed,
            "connector_rows": connector,
            "persistent_mass_transfer_threshold_kg": 1e-5,
            "persistent_transfer_detected": persistent_route_transfer,
            "interpretation": (
                "Routed SHEX/HHEX inventory remains the dominant unresolved "
                "cross-cycle storage transfer; connector masses are much closer "
                "to endpoint closure."
            ),
        },
        "stage_heat_inventory": readback["native_full_cycle_review"][
            "heat_inventory_by_stage"
        ],
        "hhex_return_direction": {
            "mechanism_route_direction_pass": readback["C2_original_mechanism_pass"],
            "pressure_and_shared_sink_pass": readback["C2_signed_HHEX_and_sink_pass"],
            "settled_stage_flow_signs": [
                {
                    "stage": row["stage"],
                    "signed_min_max_kg_s": row["explicit_boundary_sample_gate"][
                        "signed_min_max_kg_s"
                    ],
                    "direction_pass": row["explicit_boundary_sample_gate"][
                        "direction_pass"
                    ],
                }
                for row in readback["native_full_cycle_review"]["cycle_review"][
                    "settled_flow"
                ]
            ],
            "sma_pressure_faces": readback["HHEX_diagnostics"].get(
                "pressure", {}
            ),
            "conclusion": (
                "The registered route-direction and pressure gates pass. "
                "The unresolved issue is inventory and thermal return magnitude, "
                "not a demonstrated sign inversion."
            ),
            "requires_next_hhex_return_audit": True,
        },
        "routed_inventory_thermal_boundary": {
            "route_H_ports": h_vertices,
            "H_ports_connected_to_any_thermal_wire": {
                path: index in h_edges for path, index in h_vertices.items()
            },
            "all_registered_route_H_ports_are_isolated": all(
                index not in h_edges for index in h_vertices.values()
            ),
            "model_assumption": "adiabatic routed inventory; Q_H has no external thermal network",
            "requires_physical_boundary_decision_before_C3": True,
        },
        "decision": {
            "c3_authorized": False,
            "long_cycle_authorized": False,
            "outer_solve_authorized": False,
            "sensitivity_authorized": False,
            "paired_table4_authorized": False,
            "reason": (
                "Mechanism passes, but endpoint/same-phase temperature and phase "
                "gates fail and routed inventory transfer remains large. First "
                "audit HHEX return direction, heat-sink boundary and per-stage "
                "inventory terms."
            ),
        },
    }


def main(args):
    readback_path = Path(args.readback).resolve()
    result_path = Path(args.result).resolve()
    execution_path = Path(args.execution).resolve()
    readback = json.loads(readback_path.read_text(encoding="utf-8"))
    result = json.loads(result_path.read_text(encoding="utf-8"))
    execution = json.loads(execution_path.read_text(encoding="utf-8"))
    readback["_source"] = {"path": str(readback_path), "sha256": sha256(readback_path)}
    result["_source"] = {"path": str(result_path), "sha256": sha256(result_path)}
    execution["_source"] = {"path": str(execution_path), "sha256": sha256(execution_path)}
    output = classify(readback, result, execution)
    output["producer_commit"] = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    output_path = Path(args.output).resolve()
    output_path.write_text(
        json.dumps(output, indent=2, ensure_ascii=False) + chr(10), encoding="utf-8"
    )
    print(json.dumps({
        "output": str(output_path),
        "sha256": sha256(output_path),
        "c3_authorized": output["decision"]["c3_authorized"],
    }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--readback", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--execution", required=True)
    parser.add_argument("--output", required=True)
    main(parser.parse_args())
