"""Compare a new matched-cold shared-bed inventory-law intervention.

Do not pass this variant through verifiers that require the original EOS.
Keep flux conservation, initial conditions, observation scope and model
qualification separate.
"""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import (
    storage, sources, balance_window, mechanical_bridge, engineering_pumps,
    exchanger_metrics, energy_tables, native_value, signal)
from Analyze_HeatDriveECC_EndpointInventoryProbe import cycle_diagnostics, initial_target_value
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_ColdChamberRejection import edges
from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import density_table, resolve_domains
from Audit_HeatDriveECC_SMAFlowCoordinates import liquid_wire_labels
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CoupledCVPacket import on_grid, CORE_FIELDS
from Review_HeatDriveECC_SharedWindowPacket import subset_checks


CHAMBERS = {"SMA_PumpInletConnectingPipeVolume", "SMA_PumpOutletConnectingPipeVolume"}
MAP_FIELDS = {"inventory_reference_temperature", "inventory_pressure_grid", "inventory_density_grid"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def metadata_equal(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(metadata_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(metadata_equal(x, y) for x, y in zip(a, b))
    # Unused legacy parameter slots contain NaN. Equality of those slots is
    # construction identity only, never evidence that a material law is valid.
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def same_options(a, b):
    a, b = copy.deepcopy(a), copy.deepcopy(b)
    for obj in (a, b):
        for name in ("model_path", "outputs_dir", "report_path"):
            obj.pop(name)
    if not metadata_equal(a, b):
        raise ValueError("Physical, numerical or controller options changed")


def check_graphs(a, b, thermal=False):
    domain = "foundation.thermal.thermal" if thermal else "foundation.thermal_liquid.thermal_liquid"
    if a["domain"] != domain or b["domain"] != domain:
        raise ValueError("Wrong typed graph domain")
    if edges(a) != edges(b):
        raise ValueError("Physical wire/hierarchy graph changed")
    left, right = ({r["block_path"]: r for r in x["blocks"]} for x in (a, b))
    if set(left) != set(right):
        raise ValueError("Physical block set changed")
    changed = []
    for path in left:
        old, new = left[path]["source_file"], right[path]["source_file"]
        if old == new:
            continue
        if (path.rsplit("/", 1)[-1] not in CHAMBERS
                or old != "ecc_inventory_endpoint.conservative_chamber"
                or new != "ecc_inventory_pressure_only.conservative_chamber"):
            raise ValueError("A component beyond the declared chambers changed")
        changed.append(path)
    if len(changed) != 2:
        raise ValueError("Need exactly two declared component changes")
    return changed


def check_storage_parameters(a, b):
    left, right = ({r["block_path"]: copy.deepcopy(r) for r in x["storage_blocks"]} for x in (a, b))
    if set(left) != set(right):
        raise ValueError("Storage ownership changed")
    for path in left:
        old, new = left[path], right[path]
        if path.rsplit("/", 1)[-1] in CHAMBERS:
            if not MAP_FIELDS <= set(new["mask_parameters"]):
                raise ValueError("Missing pressure-only density map")
            for name in MAP_FIELDS:
                new["mask_parameters"].pop(name)
            for name in ("source_file", "reference_block"):
                old.pop(name);new.pop(name)
        if not metadata_equal(old, new):
            raise ValueError("A storage parameter outside the inventory map changed: "+path)


def verify_provenance(root, manifest):
    for path_name, hash_name in (("runtime_recipe_path", "runtime_recipe_sha256"),
                                ("pressure_only_library_path", "pressure_only_library_sha256"),
                                ("cold_reference_native_path", "cold_reference_native_sha256"),
                                ("initialization_construction_path", "initialization_construction_sha256")):
        if sha256(Path(manifest[path_name])) != manifest[hash_name]:
            raise ValueError("Changed frozen recipe or experiment construction")
    runtime = read(manifest["runtime_recipe_path"])
    for path_name, hash_name in (("saved_runtime_model_path", "saved_runtime_model_sha256"),
                                ("interface_contract_path", "interface_contract_sha256")):
        if sha256(Path(runtime[path_name])) != runtime[hash_name]:
            raise ValueError("Changed frozen runtime recipe")
    if sha256(Path(runtime["base_workspace"]["path"])) != runtime["base_workspace"]["sha256"]:
        raise ValueError("Changed pre-first-simulation workspace")
    for row in runtime["loaded_project_sources"]:
        if sha256(Path(row["path"])) != row["sha256"]:
            raise ValueError("A frozen runtime source changed")
    files = {"runner": "Run_HeatDriveECC_SharedInventoryAblation.m",
             "density_map": "Configure_HeatDriveECC_PressureOnlyInventoryMap.m",
             "pressure_only_component": "simscape_inventory_pressure_only/+ecc_inventory_pressure_only/conservative_chamber.ssc"}
    project = Path(__file__).resolve().parents[2]
    for key, name in files.items():
        relative = "gx101r1_R69_remote/verification/"+name
        blob = subprocess.check_output(["git", "-C", str(project), "show",
                                        manifest["execution_commit"]+":"+relative])
        if hashlib.sha256(blob).hexdigest().upper() != manifest["runner_source_sha256"][key]:
            raise ValueError("Runtime source is not bound to its recorded Git commit")


def pressure_faces(data):
    rows = []
    wires = liquid_wire_labels(data["tl"])
    for probe in data["contract"]["pump_pressure_contract"]["probes"]:
        path = data["model"]+"/"+probe["source_block"]
        sensor = data["model"]+"/"+probe["sensor_block"]
        if wires[path+":"+probe["source_port_name"]] != wires[sensor+":A"]:
            raise ValueError("Absolute pressure probe moved to another pump face")
        values = convert(signal(data, probe["workspace_variable"])[:, 0], probe["unit"], "Pa")
        limits = data["tables"][data["assignment"][path]]["u"].grid[1]
        rows.append(dict(source=path, face=probe["source_port_name"], min_Pa=float(values.min()),
            max_Pa=float(values.max()), pass_=bool(values.min() >= limits[0] and values.max() <= limits[-1])))
    if len(rows) != 6 or len({(r["source"], r["face"]) for r in rows}) != 6:
        raise ValueError("Missing or duplicate pressure faces")
    return rows


def initial_check(actual, target):
    result = compare_initial(actual, target["value"])
    # Low-priority temperature targets are initialization hints, not extra
    # state constraints. Retain their numerical difference and the existing
    # independent cold temperature tolerance rather than inventing a gate.
    physical_limit = 1e-6 if target["unit"] == "K" else result["limit"]
    return dict(result, path=target["path"], priority=target["priority"], unit=target["unit"],
                selected_limit=physical_limit,
                selected_initial_match=abs(actual-target["value"]) <= physical_limit)


def matched_initial_states(left, right):
    a, b = ({r["path"]: r for r in case["initial_coordinates"]} for case in (left, right))
    if a.keys() != b.keys():
        raise ValueError("Different cold coordinate coverage")
    rows = []
    for path in a:
        x, y = a[path], b[path]
        if x["unit"] != y["unit"] or x["priority"] != y["priority"]:
            raise ValueError("Changed initial target unit/priority")
        checked = compare_initial(x["actual"], y["actual"])
        selected = x["priority"] == "High" or x["unit"] == "K"
        limit = 1e-6 if x["unit"] == "K" else checked["limit"]
        rows.append(dict(path=path, unit=x["unit"], priority=x["priority"], **checked,
            selected_independent_state_or_temperature=selected, selected_limit=limit,
            selected_match_pass=bool(abs(x["actual"]-y["actual"]) <= limit) if selected else None))
    return dict(coordinates=rows,
        independent_state_and_temperature_match_pass=all(r["selected_match_pass"] for r in rows
                                                        if r["selected_independent_state_or_temperature"]),
        low_pressure_and_level_are_dependent_diagnostic_values_not_independent_constraints=True)


def analyze_case(folder, case, stop):
    if sha256(Path(case["model_path"])) != case["model_sha256"]:
        raise ValueError("Changed isolated experiment model")
    capture = case["CV_packet"]
    dependencies = {}
    for key in ("native", "workspace", "source", "options"):
        path = Path(capture[key+"_file"])
        if sha256(path) != capture[key+"_sha256"]:
            raise ValueError("Changed captured file: "+str(path))
        dependencies[str(path)] = sha256(path)
    for key, name in (("contract", "CV_contract.json"), ("tl_topology", "CV_tl_topology.json"),
                      ("thermal_topology", "CV_thermal_topology.json")):
        if sha256(folder/name) != capture["contract_file_sha256"][key]:
            raise ValueError("Changed construction contract")
    if (sha256(folder/"cold_public_targets.json") != case["target_sha256"]
            or sha256(folder/"commands.json") != case["commands_sha256"]):
        raise ValueError("Changed initialization/commands")
    contract = read(folder/"CV_contract.json")
    options = matlab_metadata(loadmat(capture["options_file"], simplify_cells=True))["options"]
    tl, thermal = read(folder/"CV_tl_topology.json"), read(folder/"CV_thermal_topology.json")
    assignment, domains = resolve_domains(tl)
    if (domains != 2 or len(contract["storage_paths"]) != 98 or contract["type_counts"] != [46, 4, 2, 46]
            or options["simscape"]["local_solver_sample_time_s"] != .001
            or options["simscape"]["local_solver_choice"] != "NE_BACKWARD_EULER_ADVANCER"):
        raise ValueError("Changed topology or numerical rule")
    native, workspace, source = (load(capture[k+"_file"]) for k in ("native", "workspace", "source"))
    paths = set(contract["storage_paths"])
    if ({p for p, _ in native} != paths or len({p for p, _ in source}) != 49
            or not set(contract["required_workspace_variables"]) <= {n for _, n in workspace}):
        raise ValueError("Incomplete storage, source or measured signal coverage")
    for block in contract["storage_blocks"]:
        fields = {n for p, n in native if p == block["block_path"]}
        if not CORE_FIELDS[block["mask_type"]] <= fields:
            raise ValueError("A required native state/port is absent")
    time = np.arange(round(stop*1000)+1)*.001
    for rows in (native, workspace, source):
        for row in rows.values():
            on_grid(row, time)
    native = {key: dict(row, time_s=time, values=on_grid(row, time)) for key, row in native.items()}
    boundary = matlab_metadata(loadmat(capture["source_file"], simplify_cells=True))["boundary"]
    parameters = {r["block_path"]: r["parameters"] for r in contract["settings_tables"]}
    data = dict(contract=contract, options=options, tl=tl, thermal=thermal, time=time,
        parameters=parameters, tables={k: energy_tables(p) for k, p in parameters.items()},
        assignment=assignment, native=native, workspace=workspace, sources=source, boundary=boundary,
        model=contract["storage_paths"][0].split("/")[0])
    targets = read(folder/"cold_public_targets.json")
    if targets["has_private_data"] or targets["source_time_s"] != 0 or len(targets["targets"]) != 162:
        raise ValueError("Not the declared public cold initialization")
    initial = []
    for target in targets["targets"]:
        actual = initial_target_value(data, target)
        initial.append(initial_check(float(actual), target))
    components, boundary_sources = storage(data), sources(data)
    balance = balance_window(data, components, boundary_sources, 0, stop)
    bridge = mechanical_bridge(data, boundary_sources, 0, stop)
    corrected = (balance["source_net_input_J"]-bridge["native_constitutive_heat_BE_J"]
                 - balance["endpoint_energy_change_J"]+bridge["solid_mL_delta_phase_J"])
    local = []
    density_checks = []
    definitions = []
    pressure_only = case["law"] == "pressure_only"
    budgets = []
    for block in contract["storage_blocks"]:
        if block["mask_type"] not in ("Endpoint Buffer", "Endpoint Chamber"):
            continue
        path = block["block_path"]
        get = lambda variable, unit: native_value(data, path, variable, unit)
        component = next(row for row in components if row["path"] == path)
        m, energy = get("stored_mass", "kg"), get("stored_energy", "J")
        checked = ledger(time, m, energy, component["mdot"], component["power"])
        local.append(dict(component=path, **checked))
        specific = get("u_I", "J/kg")
        if block["mask_type"] == "Endpoint Buffer":
            extended = sum((get(n, "J") for n in ("fluid_internal_energy", "environment_pv_energy",
                           "gravitational_energy", "auxiliary_energy")), np.zeros_like(energy))
            derived_mass_alias = m-get("rho_I", "kg/m^3")*get("volume", "m^3")
            initial_mass = block["mask_parameters"]["initial_stored_mass"]
            initial_mass = float(convert(initial_mass["value"], initial_mass["unit"], "kg"))
            mass_alias = m-initial_mass-get("mass_offset", "kg")
            mass_definition = "stored_mass = initial_stored_mass + mass_offset"
        else:
            extended = m*specific
            volume = block["mask_parameters"]["volume"]
            volume = float(convert(volume["value"], volume["unit"], "m^3"))
            mass_alias = m-get("rho_I", "kg/m^3")*volume
            derived_mass_alias = mass_alias
            mass_definition = "stored_mass = volume * inventory_density"
        definitions.append(dict(component=path, max_energy_alias_error_J=float(abs(energy-extended).max()),
            max_mass_alias_error_kg=float(abs(mass_alias).max()),
            tested_mass_state_definition=mass_definition,
            derived_M_minus_rhoV_max_abs_kg=float(abs(derived_mass_alias).max()),
            derived_buffer_volume_identity_is_not_the_mass_conservation_ledger=True,
            pass_=bool(abs(energy-extended).max() <= 1e-8 and abs(mass_alias).max() <= 1e-15)))
        if block["mask_type"] == "Endpoint Chamber":
            temp, pressure = get("T_I", "K"), get("p_I", "Pa")
            expected_temp = temp
            if pressure_only:
                ref = block["mask_parameters"]["inventory_reference_temperature"]
                if ref["unit"] != "K" or abs(temp[0]-ref["value"]) > 1e-6:
                    raise ValueError("Inventory density reference is not its actual cold temperature")
                expected_temp = np.full_like(temp, ref["value"])
            density = density_table(parameters[assignment[path]])(np.column_stack((expected_temp, pressure)))
            volume = block["mask_parameters"]["volume"]
            volume = float(convert(volume["value"], volume["unit"], "m^3"))
            error = float(abs(density-get("rho_I", "kg/m^3")).max())
            alias_error = float(abs(m-density*volume).max())
            density_checks.append(dict(component=path, max_density_error_kg_m3=error,
                max_mass_alias_error_kg=alias_error, pass_=error <= 1e-7 and alias_error <= 1e-15,
                transport_EOS_is_not_claimed_equal_to_inventory_density=pressure_only))
        if stop == 20:
            for offset in (0, 10000):
                end = offset+10000
                budgets.append(dict(component=path.rsplit("/", 1)[-1], kind=block["mask_type"],
                    cycle=int(time[end]/10), mass_change_kg=float(m[end]-m[offset]),
                    energy_change_J=float(energy[end]-energy[offset])))
    sma_initial = [r for r in initial if r["unit"] == "K" and r["path"].startswith("SMA/HoldPipe_")]
    if len(sma_initial) != 21:
        raise ValueError("Incomplete original SMA cold-temperature scope")
    checks = dict(original_SMA_cold_temperature_1e6_gate=all(r["selected_initial_match"] for r in sma_initial),
        original_local_mass_energy_equations=all(r["mass_closure_pass"] and r["energy_closure_pass"] for r in local),
        declared_inventory_density_definitions=all(r["pass_"] for r in density_checks),
        explicit_inventory_state_definitions=all(r["pass_"] for r in definitions),
        source_ports=balance["source_component_identity_max_abs_W"] <= 1e-8,
        closed_mass_ports=balance["closed_fluid_port_mass_sum_max_abs_kg_s"] <= 1e-15,
        thermal_latent_endpoint_equation=abs(corrected) <= 1e-8,
        force_displacement=bridge["force_and_displacement_checks_pass"])
    pressure = pressure_faces(data)
    checks["all_six_pump_pressure_faces_in_property_domain"] = all(r["pass_"] for r in pressure)
    diagnostics = cycle_diagnostics(data, stop)
    if stop == 20:
        checks.update(subset_checks(diagnostics, balance, bridge, all(r["pass_"] for r in pressure)))
    return dict(law=case["law"], checks=checks, selected_checks_pass=all(checks.values()),
        all_requested_high_targets_numerically_exact=all(r["within_strict_comparison"] for r in initial
                                                       if r["priority"] == "High"),
        initial_target_deviation_is_retained_not_claimed_zero=True,
        initial_coordinates=initial, local_mass_energy=local, density_definitions=density_checks,
        explicit_state_definitions=definitions, pump_pressure_faces=pressure,
        corrected_endpoint_energy_residual_J=corrected, cycle_diagnostics=diagnostics,
        component_cycle_budgets=budgets, engineering_pumps=engineering_pumps(data, 0, stop),
        outlet_metrics=exchanger_metrics(data, 10, 20) if stop == 20 else None,
        dependencies=dependencies), contract, options, tl, thermal, targets["targets"]


def analyze(root, output):
    if output.exists():
        raise FileExistsError("Never overwrite an ablation decision")
    manifest = read(root/"inventory_ablation_execution.json")
    if (not manifest["execution_complete"] or manifest["full_operating_point_loaded"]
            or manifest["checkpoint_saved"] or manifest["production_recovery_allowed"]
            or [r["law"] for r in manifest["cases"]] != ["full_EOS", "pressure_only"]):
        raise ValueError("Incomplete or non-cold intervention")
    stop = manifest["stop_time_s"]
    if stop not in (.2, 20):
        raise ValueError("Not a declared smoke or C2 experiment")
    verify_provenance(root, manifest)
    cases = [analyze_case(root/case["law"], case, stop) for case in manifest["cases"]]
    same_options(cases[0][2], cases[1][2])
    if (not metadata_equal(cases[0][1]["settings_tables"], cases[1][1]["settings_tables"])
            or not metadata_equal(cases[0][5], cases[1][5])
            or read(root/"full_EOS/commands.json") != read(root/"pressure_only/commands.json")):
        raise ValueError("Fluid tables, declared initial coordinates or command arrays differ")
    changes = check_graphs(cases[0][3], cases[1][3])
    check_graphs(cases[0][4], cases[1][4], thermal=True)
    check_storage_parameters(cases[0][1], cases[1][1])
    summaries = [case[0] for case in cases]
    initial_pair = matched_initial_states(*summaries)
    pair_pass = initial_pair["independent_state_and_temperature_match_pass"]
    comparison = []
    if stop == 20:
        for name in ("SHEXFluidBuffer", "SMAHotFluidBuffer", "ColdFluidBuffer", "HotFluidBuffer"):
            values = [next(r["mass_change_kg"] for r in case["component_cycle_budgets"]
                           if r["component"] == name and r["cycle"] == 2) for case in summaries]
            comparison.append(dict(component=name, C2_baseline_mass_change_kg=values[0],
                C2_pressure_only_mass_change_kg=values[1],
                C2_mass_change_ratio=values[1]/values[0] if abs(values[0]) > 1e-15 else None))
    record = dict(schema="heatdrive_ecc_shared_inventory_ablation_review_v2", stop_time_s=stop,
        runner_source_sha256=manifest["runner_source_sha256"], source_manifest_sha256=sha256(root/"inventory_ablation_execution.json"),
        analysis_source_sha256=sha256(Path(__file__)), changed_component_paths=changes,
        declared_initial_coordinates_and_commands_identical=True, fluid_property_tables_identical=True,
        cases=summaries, actual_cold_pair=initial_pair, cycle_comparison=comparison,
        smoke_initialization_and_local_equations_pass=stop == .2 and pair_pass and all(c["selected_checks_pass"] for c in summaries),
        C2_selected_mechanism_and_equation_subset_pass=stop == 20 and pair_pass and all(c["selected_checks_pass"] for c in summaries),
        audit_scope_correction="Actual independent states and temperatures must match between arms; requested high/low targets are retained separately, not falsely treated as exact solver constraints",
        target_initialization_reference="https://www.mathworks.com/help/simscape/ug/block-level-variable-initialization.html",
        full_material_or_physical_EOS_equivalence_claim=False, periodic_steady_state=False,
        production_recovery_allowed=False, outer_solve_eligible=False, table4_reproduction_claim=False,
        primary_paper_all_ambient_initialization_not_tested=True,
        claim_boundary="Matched legacy cold recipe, not an implementation of all Qian assumptions; this is a structural causality test only")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return record


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args();r = analyze(a.root.resolve(), a.output.resolve())
    print(json.dumps({"stop_time_s": r["stop_time_s"], "smoke_pass": r["smoke_initialization_and_local_equations_pass"],
        "C2_subset_pass": r["C2_selected_mechanism_and_equation_subset_pass"], "comparison": r["cycle_comparison"],
        "failed_checks": {case["law"]: [name for name, passed in case["checks"].items() if not passed] for case in r["cases"]}}))
    if not (r["smoke_initialization_and_local_equations_pass"] or r["C2_selected_mechanism_and_equation_subset_pass"]):
        raise SystemExit(1)
