"""Evaluate a same-epoch shared-bed packet before diagnostic continuation.

These are scoped flow/domain/force/thermal-equation checks, not complete
material validation, periodicity or Table 4 admission.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import (
    storage, sources, balance_window, mechanical_bridge, engineering_pumps,
    exchanger_metrics, energy_tables, resolve_domains, signal)
from Analyze_HeatDriveECC_EndpointInventoryProbe import cycle_diagnostics
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata, actual_native_window
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid


def subset_checks(diagnostics, balance, bridge, pressure_pass):
    flows = diagnostics["settled_flow_original_thresholds"]
    if len(flows) != 2 or len(diagnostics["all_fluid_pressure_temperature_domains"]) != 52:
        raise ValueError("Not a two-cycle 98-component shared-bed packet")
    return dict(
        all_six_flow_direction_and_original_tracking_gates=all(
            row[name]["direction_pass"] and row[name]["instantaneous_target_pass"]
            and row[name].get("RMS_target_pass", True)
            for row in flows for name in ("SMA", "SE_stage2", "SE_stage4")),
        phase_bounds=diagnostics["phase_bounds_pass"],
        all_fluid_property_domains=all(r["within_actual_property_interpolation_domain"]
            for r in diagnostics["all_fluid_pressure_temperature_domains"]),
        original_force_displacement_gates=bridge["force_and_displacement_checks_pass"],
        source_port_sum=balance["source_component_identity_max_abs_W"] <= 1e-8,
        closed_mass_ports=balance["closed_fluid_port_mass_sum_max_abs_kg_s"] <= 1e-15,
        modeled_thermal_latent_endpoint_equation=abs(balance["source_net_input_J"]
            - bridge["native_constitutive_heat_BE_J"] - balance["endpoint_energy_change_J"]
            + bridge["solid_mL_delta_phase_J"]) <= 1e-8,
        all_six_pump_pressure_faces_in_property_domain=bool(pressure_pass))


def analyze(context_path, observation_path, start, stop, output, execution_path):
    if output.exists():
        raise FileExistsError("Never overwrite a packet gate")
    if stop-start != 20 or start < 0 or start % 10:
        raise ValueError("Require two complete absolute-time cycles")
    before = {str(p.resolve()): sha256(p) for p in (context_path, observation_path, execution_path)}
    execution = json.loads(execution_path.read_text(encoding="utf-8-sig"))
    if (not execution["execution_complete"] or execution["production_recovery_allowed"]
            or execution["source_OP_edited"] or execution["state_projection_or_reset_used"]
            or execution["checksum_policy"] != "error/error"
            or execution["context_sha256"] != before[str(context_path.resolve())]
            or execution["observation_sha256"] != before[str(observation_path.resolve())]
            or execution["actual_tout_last_s"] != stop):
        raise ValueError("Incomplete or changed full-state execution contract")
    context = matlab_metadata(loadmat(context_path, simplify_cells=True))
    contract, options = context["contract"], context["options"]
    horizon = execution["fixed_command_horizon_s"]
    if horizon > options["schedule"]["total_time_s"]:
        extension = execution["command_horizon_contract"]
        if (not extension["past_command_prefix_preserved"] or extension["physical_parameters_changed"]
                or extension["resampling_used"] or extension["source_state_edited"]
                or extension["new_horizon_s"] != horizon):
            raise ValueError("Changed command-only extension scope")
    if (len(contract["storage_blocks"]) != 98 or horizon < stop or horizon % 10
            or options["simscape"]["local_solver_sample_time_s"] != .001
            or options["simscape"]["local_solver_choice"] != "NE_BACKWARD_EULER_ADVANCER"):
        raise ValueError("Changed shared-bed state/sampling contract")
    options = dict(options, cycle_count=int(horizon/10),
                   schedule=dict(options["schedule"], total_time_s=horizon))
    raw = loadmat(observation_path, simplify_cells=True)
    native = actual_native_window(unpack(raw["native_packet"]), start, stop)
    time = next(iter(native.values()))["time_s"]
    tl, thermal = contract["tl_topology"], contract["thermal_topology"]
    assignment, domains = resolve_domains(tl)
    if domains != 2:
        raise ValueError("Changed hydraulic topology")
    parameters = {r["block_path"]: r["parameters"] for r in contract["settings_tables"]}
    data = dict(contract=contract, options=options, tl=tl, thermal=thermal,
        parameters=parameters, tables={k: energy_tables(p) for k, p in parameters.items()},
        assignment=assignment, native=native, workspace=unpack(raw["workspace_packet"]),
        sources=unpack(raw["source_packet"]), boundary=context["boundary"],
        model=contract["storage_paths"][0].split("/")[0], time=time)
    components, boundary = storage(data), sources(data)
    if len(components) != 98 or len(boundary) != 49:
        raise ValueError("Incomplete component/source coverage")
    for name in ("workspace_packet", "source_packet", "state_packet"):
        rows = unpack(raw[name])
        for row in rows.values():
            on_grid(row, time)
    diagnostics = cycle_diagnostics(data, stop)
    balance = balance_window(data, components, boundary, start, stop)
    bridge = mechanical_bridge(data, boundary, start, stop)
    pressure = []
    for probe in contract["pump_pressure_contract"]["probes"]:
        path = data["model"]+"/"+probe["source_block"]
        values = signal(data, probe["workspace_variable"])[:, 0]
        values = values*1e6 if probe["unit"] == "MPa" else values
        if probe["unit"] not in ("MPa", "Pa"):
            raise ValueError("Unreviewed absolute-pressure unit")
        limits = data["tables"][assignment[path]]["u"].grid[1]
        pressure.append(dict(source=path, face=probe["source_port_name"],
            min_Pa=float(values.min()), max_Pa=float(values.max()),
            pass_=bool(values.min() >= limits[0] and values.max() <= limits[-1])))
    if len(pressure) != 6 or len({(p["source"], p["face"]) for p in pressure}) != 6:
        raise ValueError("Missing or duplicate pump pressure faces")
    checks = subset_checks(diagnostics, balance, bridge, all(p["pass_"] for p in pressure))
    if any(sha256(Path(p)) != value for p, value in before.items()):
        raise ValueError("Source changed during review")
    result = dict(schema="heatdrive_ecc_shared_window_packet_review_v1", window_s=[start, stop],
        input_sha256=before, reader_sha256=sha256(Path(__file__)), checks=checks,
        diagnostic_continuation_subset_pass=all(checks.values()),
        failed_checks=[k for k, value in checks.items() if not value],
        cycle_diagnostics=diagnostics, thermal_balance=balance, mechanical_latent_bridge=bridge,
        pump_pressure=pressure, engineering_pumps=engineering_pumps(data, start, stop),
        outlet_metrics=exchanger_metrics(data, start, stop),
        all_mechanism_gates_evaluated=False, complete_material_law_verified=False,
        complete_hidden_state_periodicity_verified=False, periodic_steady_state=False,
        production_recovery_allowed=False, outer_solve_eligible=False, table4_reproduction_claim=False,
        thresholds_changed=False,
        claim_boundary="Only same-epoch diagnostic transport; not production or paper endpoint admission")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--observation", type=Path, required=True)
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--stop", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execution", type=Path, required=True)
    args = parser.parse_args()
    r = analyze(args.context, args.observation, args.start, args.stop, args.output, args.execution)
    print(json.dumps({"window_s": r["window_s"], "diagnostic_continuation_subset_pass":
        r["diagnostic_continuation_subset_pass"], "failed_checks": r["failed_checks"]}))
    if not r["diagnostic_continuation_subset_pass"]:
        raise SystemExit(1)
