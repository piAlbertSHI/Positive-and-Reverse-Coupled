"""Review a new full-EOS single-point SMA compensation topology, not Table 4."""
import argparse
import copy
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import (
    load_case, storage, sources, balance_window, mechanical_bridge,
    engineering_pumps, exchanger_metrics, native_value)
from Analyze_HeatDriveECC_EndpointInventoryProbe import cycle_diagnostics, initial_target_value
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Analyze_HeatDriveECC_SharedInventoryAblation import metadata_equal, pressure_faces, same_options
from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_SMAFlowCoordinates import liquid_wire_labels
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_CoupledCVPacket import CORE_FIELDS, on_grid
from Prepare_HeatDriveECC_CommonExpansionBoundary import initialization_budget


STRICT_INITIAL_CHECKS = {"original_SMA_cold_temperature", "all_temperature_primary_initial_values",
                         "new_cold_extensive_mass", "new_mixed_body_temperature"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def restricted_partition(labels, removed_paths):
    groups = defaultdict(set)
    for key, label in labels.items():
        if key.rsplit(":", 1)[0] not in removed_paths:
            groups[label].add(key)
    return {frozenset(group) for group in groups.values() if group}


def thermal_labels(topology):
    return {key: i for i, group in enumerate(wire_nets(topology)) for key in group}


def topology_change(old, new, retired, added, suction_key, thermal=False):
    labels = [thermal_labels(t) if thermal else liquid_wire_labels(t) for t in (old, new)]
    blocks = [{r["block_path"]: r for r in t["blocks"]} for t in (old, new)]
    if set(blocks[1]) != (set(blocks[0])-set(retired))|{added}:
        raise ValueError("Unregistered physical component deletion/addition")
    for path in set(blocks[0])-set(retired):
        if blocks[0][path]["source_file"] != blocks[1][path]["source_file"]:
            raise ValueError("An undeclared physical equation source changed")
    if blocks[1][added]["source_file"] != "ecc_buffer_coupled_offset.conservative_buffer":
        raise ValueError("The compensator is not the full-EOS conservative buffer")
    if restricted_partition(labels[0], retired) != restricted_partition(labels[1], {added}):
        raise ValueError("A retained physical wire net split or merged")
    if thermal:
        if [key for key, label in labels[1].items() if label == labels[1][added+":H"]] != [added+":H"]:
            raise ValueError("The compensator gained an undeclared thermal boundary")
    elif labels[1][added+":A"] != labels[1][suction_key]:
        raise ValueError("Compensator is not at the measured physical suction face")
    return dict(retained_wire_partition_identical=True, exact_new_body_source_verified=True)


def mechanism_checks(diagnostics, balance, bridge, pressure):
    flows = diagnostics["settled_flow_original_thresholds"]
    if len(flows) != 2 or len(diagnostics["all_fluid_pressure_temperature_domains"]) != 51:
        raise ValueError("Require exactly the new 97-body two-cycle topology")
    return dict(original_flow_and_direction_gates=all(
        r[name]["direction_pass"] and r[name]["instantaneous_target_pass"] and r[name].get("RMS_target_pass", True)
        for r in flows for name in ("SMA", "SE_stage2", "SE_stage4")),
        phase_bounds=diagnostics["phase_bounds_pass"],
        all_fluid_domains=all(r["within_actual_property_interpolation_domain"]
            for r in diagnostics["all_fluid_pressure_temperature_domains"]),
        force_and_displacement=bridge["force_and_displacement_checks_pass"],
        all_pressure_faces=all(r["pass_"] for r in pressure),
        source_port_identity=balance["source_component_identity_max_abs_W"] <= 1e-8,
        closed_mass_ports=balance["closed_fluid_port_mass_sum_max_abs_kg_s"] <= 1e-15)


def expected_retained_targets(construction, design):
    expected = {}
    for original in construction["public_targets"]:
        if original["block_path"] in design["original_SMA_buffer_paths"]:
            continue
        row = copy.deepcopy(original)
        if row["block_path"] in design["temperature_primary_pipe_paths"]:
            row["priority"] = "None" if row["state_name"] == "u_I" else "High"
        elif row["block_path"] in design["temperature_primary_chamber_paths"]:
            if row["state_name"] == "T_I":
                row["priority"] = "High"
            elif row["state_name"] in ("stored_mass", "stored_energy"):
                row["priority"] = "None"
        expected[row["path"]] = row
    return expected


def check_numerical_profile(record):
    expected = dict(ConsistencyTolSource="LOCAL", ConsistencyAbsTol="1e-12", ConsistencyRelTol="1e-9", ResidualTolerance="1e-12")
    if record["profile"] != "local_tight" or set(record["changed_parameters"]) != set(expected):
        raise ValueError("Unregistered consistency profile")
    before, after = record["before"], record["after"]
    if any(after[k] != v for k, v in expected.items()):
        raise ValueError("The consistency solver was not tightened as preregistered")
    if (after["UseLocalSolver"] != "on" or after["LocalSolverChoice"] != "NE_BACKWARD_EULER_ADVANCER"
            or float(after["LocalSolverSampleTime"]) != .001
            or any(before[k] != after[k] for k in before if k not in expected)):
        raise ValueError("Integration, fixed step or another numerical setting changed")


def check_actual_numerics(record, after_execution, model_path):
    expected = dict(Solver="ode3", SolverType="Fixed-step", FixedStep="0.001", SimulationMode="normal")
    if (any(record["after"][k] != v for k, v in expected.items())
            or not metadata_equal(record["after"], after_execution)
            or record["old_complete_OP_or_frozen_SLX_modified"]):
        raise ValueError("Actual executable solver or execution mode violates the declared contract")
    with zipfile.ZipFile(model_path) as model:
        config = ET.fromstring(model.read("simulink/configSet0.xml"))
        diagram = ET.fromstring(model.read("simulink/blockdiagram.xml"))
    def one(root, name):
        values = [q.text for q in root.iter("P") if q.get("Name") == name]
        if len(values) != 1:
            raise ValueError("Ambiguous persisted executable numerical setting")
        return values[0]
    if (one(config, "SolverName") != "ode3" or float(one(config, "FixedStep")) != .001
            or one(diagram, "SimulationMode") != "normal"):
        raise ValueError("Saved SLX and reported execution numerics disagree")


def bounded_initial_review(initial, design, actual_energy):
    budget = design["initialization_admission"]
    temperatures = [r for r in initial if r["unit"] == "K"]
    if len(temperatures) != 97 or budget["authorizes_long_chain_seed"]:
        raise ValueError("Incorrect cold temperature coverage or expanded admission scope")
    p = design["compensator"]
    mass = next(r for r in initial if r["path"] == p["block_name"]+"/stored_mass")
    energy_error = float(abs(actual_energy-p["initial_extended_energy_J"]))
    checks = dict(all_97_initial_temperatures=max(r["abs_error"] for r in temperatures) <= budget["temperature_budget_K"],
        common_mass_within_thermal_resolution=mass["abs_error"] <= budget["common_mass_budget_kg"],
        common_expanded_energy_within_thermal_resolution=energy_error <= budget["common_expanded_energy_budget_J"])
    return dict(budget=budget, checks=checks, pass_=all(checks.values()),
        maximum_initial_temperature_error_K=max(r["abs_error"] for r in temperatures),
        common_initial_mass_error_kg=mass["abs_error"], common_initial_expanded_energy_error_J=energy_error,
        actual_common_initial_mass_kg=mass["actual"], actual_common_initial_expanded_energy_J=actual_energy,
        not_strict_coordinate_equivalence=True, not_a_long_chain_seed=True)


def analyze(root, output):
    if output.exists():
        raise FileExistsError("Never overwrite a cold boundary decision")
    execution_path = root/"common_expansion_execution.json"
    execution = read(execution_path)
    if (not execution["execution_complete"] or execution["complete_OP_imported"]
            or execution["controls_modified"]
            or execution["real_fluid_chamber_EOS_changed"] or execution["production_recovery_allowed"]):
        raise ValueError("Not a new completed cold physical-boundary experiment")
    stop = execution["stop_time_s"]
    if stop not in (.2, 20):
        raise ValueError("Unexpected experiment duration")
    if execution["checkpoint_saved"] or execution["long_chain_seed_eligible"]:
        raise ValueError("A bounded diagnostic must not save or authorize a continuation checkpoint")
    dependencies = {str(execution_path): sha256(execution_path)}
    for path, expected in ((Path(execution["design_file"]), execution["design_sha256"]),
                           (Path(execution["model_path"]), execution["model_sha256"])):
        if sha256(path) != expected:
            raise ValueError("Changed cold design or isolated model")
        dependencies[str(path)] = expected
    for name, key in (("cold_public_targets.json", "cold_targets_sha256"),
                      ("commands.json", "commands_sha256"), ("boundary_change.json", "boundary_change_sha256")):
        if sha256(root/name) != execution[key]:
            raise ValueError("Changed runtime construction evidence")
    capture = execution["CV_packet"]
    for role in ("native", "workspace", "source", "options"):
        path = Path(capture[role+"_file"])
        if sha256(path) != capture[role+"_sha256"]:
            raise ValueError("Captured evidence changed")
        dependencies[str(path)] = capture[role+"_sha256"]
    for key, file in (("contract", "CV_contract.json"), ("tl_topology", "CV_tl_topology.json"),
                      ("thermal_topology", "CV_thermal_topology.json")):
        if sha256(root/file) != capture["contract_file_sha256"][key]:
            raise ValueError("Runtime CV contract changed")
    project = Path(__file__).resolve().parents[2]
    producer = subprocess.check_output(["git", "-C", str(project), "show", execution["execution_commit"]+
        ":gx101r1_R69_remote/verification/Run_HeatDriveECC_CommonExpansionCold.m"])
    if hashlib.sha256(producer).hexdigest().upper() != execution["runner_source_sha256"]:
        raise ValueError("Actual model runner differs from its recorded Git source")
    numerical_producer = subprocess.check_output(["git", "-C", str(project), "show", execution["execution_commit"]+
        ":gx101r1_R69_remote/verification/Configure_HeatDriveECC_ActualExecutionNumerics.m"])
    if hashlib.sha256(numerical_producer).hexdigest().upper() != execution["actual_numerics_source_sha256"]:
        raise ValueError("Actual numerical configurator differs from its recorded Git source")
    design = read(execution["design_file"])
    if design["initialization_protocol"] != "temperature_primary_SMA_full_EOS":
        raise ValueError("The obsolete pressure-dependent-energy cold protocol is not admissible")
    runtime_file = Path(design["source_epoch"])/"state_interface_roundtrip.json"
    if sha256(runtime_file) != design["source_runtime_sha256"]:
        raise ValueError("Changed source runtime recipe")
    runtime = read(runtime_file)
    for p, expected in ((runtime["saved_runtime_model_path"], runtime["saved_runtime_model_sha256"]),
                        (runtime["interface_contract_path"], runtime["interface_contract_sha256"]),
                        (runtime["base_workspace"]["path"], runtime["base_workspace"]["sha256"])):
        if sha256(Path(p)) != expected:
            raise ValueError("Frozen construction input changed")
    for row in runtime["loaded_project_sources"]:
        if sha256(Path(row["path"])) != row["sha256"]:
            raise ValueError("A frozen physical or execution source changed")
    if sha256(Path(design["causal_review_path"])) != design["causal_review_sha256"]:
        raise ValueError("Physical orientation source review changed")
    if sha256(Path(design["construction_path"])) != design["construction_sha256"]:
        raise ValueError("Cold extensive-quantity construction changed")
    source_review = read(design["causal_review_path"])
    source_root = next(Path(p).parent for p in source_review["cases"][0]["dependencies"]
                       if Path(p).name == "native_CV_observations.mat")
    source_execution_path = source_root.parent/"inventory_ablation_execution.json"
    if sha256(source_execution_path) != source_review["source_manifest_sha256"]:
        raise ValueError("Source paired experiment changed")
    source_case = next(r for r in read(source_execution_path)["cases"] if r["law"] == "full_EOS")
    for key, file in (("contract", "CV_contract.json"), ("tl_topology", "CV_tl_topology.json"),
                      ("thermal_topology", "CV_thermal_topology.json")):
        if sha256(source_root/file) != source_case["CV_packet"]["contract_file_sha256"][key]:
            raise ValueError("Comparison construction metadata changed")
    for role in ("options", "native", "workspace", "source"):
        if sha256(Path(source_case["CV_packet"][role+"_file"])) != source_case["CV_packet"][role+"_sha256"]:
            raise ValueError("Source paired observation changed")
    old_contract = read(source_root/"CV_contract.json")
    data = load_case(root, {"arm": "."})
    data["options"] = matlab_metadata(data["options"])
    baseline = dict(tl=read(source_root/"CV_tl_topology.json"), thermal=read(source_root/"CV_thermal_topology.json"),
                    options=matlab_metadata(loadmat(source_root/"CV_options.mat", simplify_cells=True))["options"])
    same_options(baseline["options"], data["options"])
    if read(root/"commands.json") != read(source_root/"commands.json"):
        raise ValueError("Command arrays changed with the boundary topology")
    c = data["contract"]
    if sha256(root/"numerical_solver_contract.json") != execution["numerical_solver_contract_sha256"]:
        raise ValueError("Numerical construction evidence changed")
    numerical = read(root/"numerical_solver_contract.json")
    if not metadata_equal(numerical, c["numerical_solver_contract"]):
        raise ValueError("CV contract does not describe its actual solver")
    check_numerical_profile(numerical)
    if sha256(root/"actual_execution_numerics.json") != execution["actual_execution_numerics_sha256"]:
        raise ValueError("Actual execution numerical evidence changed")
    actual_numerics = read(root/"actual_execution_numerics.json")
    if (not metadata_equal(actual_numerics, c["actual_execution_numerics"])
            or execution["SimulationInput_model_parameter_overrides"] != ["CaptureErrors=on"]
            or numerical["after"]["global_Solver"] != "ode3"
            or float(numerical["after"]["global_FixedStep"]) != .001):
        raise ValueError("Executable numerical configuration is not the actual run contract")
    check_actual_numerics(actual_numerics, execution["actual_execution_numerics_after"], execution["model_path"])
    if (data["options"]["simscape"]["local_solver_sample_time_s"] != .001
            or data["options"]["simscape"]["local_solver_choice"] != "NE_BACKWARD_EULER_ADVANCER"
            or not set(c["required_workspace_variables"]) <= {name for _, name in data["workspace"]}):
        raise ValueError("Numerical solver or required measured output coverage changed")
    expected = {"Pipe (TL)": 46, "Endpoint Buffer": 3, "Endpoint Chamber": 2, "Thermal Mass": 46}
    if (c["storage_formulation"] != "endpoint_inventory_common_SMA_compensator"
            or Counter(r["mask_type"] for r in c["storage_blocks"]) != expected
            or c["type_counts"] != [46, 3, 2, 46] or len(c["storage_paths"]) != 97
            or {p for p, _ in data["native"]} != set(c["storage_paths"])):
        raise ValueError("Wrong explicit new storage coverage")
    model = data["model"];added = model+"/"+design["compensator"]["block_name"]
    retired = set(design["original_SMA_buffer_paths"])
    suction = model+"/"+design["common_connection_block"]+":"+design["common_connection_face"]
    graphs = dict(liquid=topology_change(baseline["tl"], data["tl"], retired, added, suction),
        thermal=topology_change(baseline["thermal"], data["thermal"], retired, added, suction, True))
    old_rows = {r["block_path"]: r for r in old_contract["storage_blocks"]}
    for row in c["storage_blocks"]:
        if row["block_path"] != added and not metadata_equal(old_rows[row["block_path"]], row):
            raise ValueError("A retained storage parameter changed")
    new_row = next(r for r in c["storage_blocks"] if r["block_path"] == added)
    fields = dict(tank_area=("tank_area_m2", "m^2"), port_area=("port_area_m2", "m^2"),
        p_environment=("p_environment_Pa", "Pa"), gravity=("gravity_m_s2", "m/s^2"),
        reference_temperature=("reference_temperature_K", "K"), auxiliary_depth=("auxiliary_depth_m", "m"),
        initial_stored_mass=("initial_mass_kg", "kg"))
    if set(new_row["mask_parameters"]) != set(fields):
        raise ValueError("Compensator parameters are incomplete")
    for key, (field, unit) in fields.items():
        value = new_row["mask_parameters"][key]
        if value["unit"] != unit or value["value"] != design["compensator"][field]:
            raise ValueError("A derived compensator parameter was altered")
    time = np.arange(round(stop*1000)+1)*.001
    for rows in (data["native"], data["workspace"], data["sources"]):
        for row in rows.values():
            on_grid(row, time)
    data["native"] = {key: dict(row, time_s=time, values=on_grid(row, time)) for key, row in data["native"].items()}
    data["time"] = time
    for row in c["storage_blocks"]:
        if not CORE_FIELDS[row["mask_type"]] <= {n for p, n in data["native"] if p == row["block_path"]}:
            raise ValueError("Missing a native state or flux")
    if len({p for p, n in data["sources"]}) != 49:
        raise ValueError("Missing a constitutive, pump or external source")
    target = read(root/"cold_public_targets.json")
    if target["has_private_data"] or target["source_time_s"] != 0 or len(target["targets"]) != 158:
        raise ValueError("Not the new 158-coordinate public cold construction")
    construction = read(design["construction_path"])
    untouched = expected_retained_targets(construction, design)
    current = {r["path"]: r for r in target["targets"] if r["block_path"] != added}
    if not metadata_equal(untouched, current) or sum(r["priority"] == "High" for r in target["targets"]) != 100:
        raise ValueError("Unchanged cold targets or exact new priority coverage changed")
    initial = [dict(path=r["path"], unit=r["unit"], priority=r["priority"],
        **compare_initial(initial_target_value(data, r), r["value"])) for r in target["targets"]]
    components, boundary = storage(data), sources(data)
    balance = balance_window(data, components, boundary, 0, stop)
    bridge = mechanical_bridge(data, boundary, 0, stop)
    corrected = (balance["source_net_input_J"]-bridge["native_constitutive_heat_BE_J"]
        -balance["endpoint_energy_change_J"]+bridge["solid_mL_delta_phase_J"])
    pressure = pressure_faces(data)
    local, budgets, EOS, definitions = [], [], [], []
    sma_mass = np.zeros_like(time)
    for row in c["storage_blocks"]:
        if row["mask_type"] not in ("Endpoint Buffer", "Endpoint Chamber"):
            continue
        path = row["block_path"]
        get = lambda name, unit: native_value(data, path, name, unit)
        m, U = get("stored_mass", "kg"), get("stored_energy", "J")
        component = next(r for r in components if r["path"] == path)
        local.append(dict(path=path, **ledger(time, m, U, component["mdot"], component["power"])))
        if row["mask_type"] == "Endpoint Buffer":
            extended = sum((get(n, "J") for n in ("fluid_internal_energy", "environment_pv_energy",
                "gravitational_energy", "auxiliary_energy")), np.zeros_like(U))
            mass_residual = m-row["mask_parameters"]["initial_stored_mass"]["value"]-get("mass_offset", "kg")
        else:
            extended = m*get("u_I", "J/kg")
            mass_residual = m-row["mask_parameters"]["volume"]["value"]*get("rho_I", "kg/m^3")
        definitions.append(dict(path=path, energy_alias_error_J=float(abs(U-extended).max()),
            mass_state_alias_error_kg=float(abs(mass_residual).max()),
            pass_=bool(abs(U-extended).max() <= 1e-8 and abs(mass_residual).max() <= 1e-15)))
        T, P = get("T_I", "K"), get("p_I", "Pa")
        table = data["tables"][data["assignment"][path]]
        coordinates = np.column_stack((T, P))
        error_rho = float(abs(table["rho"](coordinates)-get("rho_I", "kg/m^3")).max())
        error_u = float(abs(table["u"](coordinates)-get("u_I", "J/kg")).max())
        EOS.append(dict(path=path, density_error_kg_m3=error_rho, u_error_J_kg=error_u,
                        pass_=error_rho <= 1e-7 and error_u <= 1e-6))
        if path == added or row["mask_type"] == "Endpoint Chamber":
            sma_mass += m
        if stop == 20:
            for a in (0, 10000):
                b = a+10000
                budgets.append(dict(component=path.rsplit("/", 1)[-1], cycle=b//10000,
                    mass_change_kg=float(m[b]-m[a]), energy_change_J=float(U[b]-U[a])))
    original_sma = [r for r in initial if r["unit"] == "K" and r["path"].startswith("SMA/HoldPipe_")]
    if len(original_sma) != 21:
        raise ValueError("Missing original SMA initial-temperature coordinates")
    new_mass = next(r for r in initial if r["path"] == design["compensator"]["block_name"]+"/stored_mass")
    new_temp = next(r for r in initial if r["path"] == design["compensator"]["block_name"]+"/T_I")
    primary_paths = set(design["temperature_primary_pipe_paths"]+design["temperature_primary_chamber_paths"])
    primary_temperatures = [r for r in initial if r["unit"] == "K" and model+"/"+r["path"].rsplit("/",1)[0] in primary_paths]
    if len(primary_temperatures) != 25:
        raise ValueError("Missing the declared 23 SMA fluid and two chamber temperatures")
    table = data["tables"][data["assignment"][added]]
    expected_budget = initialization_budget(design["compensator"], table, data["options"]["validation"])
    if not metadata_equal(expected_budget, design["initialization_admission"]):
        raise ValueError("Initial diagnostic budget is not derived from the unchanged resolution and full EOS")
    bounded_initial = bounded_initial_review(initial, design, native_value(data, added, "stored_energy", "J")[0])
    checks = dict(original_SMA_cold_temperature=all(r["abs_error"] <= 1e-6 for r in original_sma),
        all_temperature_primary_initial_values=all(r["abs_error"] <= 1e-6 for r in primary_temperatures),
        new_cold_extensive_mass=new_mass["within_strict_comparison"], new_mixed_body_temperature=new_temp["abs_error"] <= 1e-6,
        full_EOS_properties=all(r["pass_"] for r in EOS),
        local_mass_energy=all(r["mass_closure_pass"] and r["energy_closure_pass"] for r in local),
        explicit_expanded_state_definitions=all(r["pass_"] for r in definitions),
        global_expanded_thermal_endpoint=abs(corrected) <= 1e-8,
        closed_mass_ports=balance["closed_fluid_port_mass_sum_max_abs_kg_s"] <= 1e-15,
        SMA_total_variable_stock_conserved=bool(abs(sma_mass-sma_mass[0]).max() <= 1e-15),
        source_port_identity=balance["source_component_identity_max_abs_W"] <= 1e-8,
        force_displacement=bridge["force_and_displacement_checks_pass"],
        all_six_absolute_pressure_faces=all(r["pass_"] for r in pressure))
    diagnostics = cycle_diagnostics(data, stop)
    if stop == 20:
        checks.update(mechanism_checks(diagnostics, balance, bridge, pressure))
    selected = all(checks.values())
    diagnostic = bounded_initial["pass_"] and all(v for k, v in checks.items() if k not in STRICT_INITIAL_CHECKS)
    result = dict(schema="heatdrive_ecc_common_expansion_cold_review_v1", root=str(root), stop_time_s=stop,
        runner_source_sha256=execution["runner_source_sha256"], design_sha256=execution["design_sha256"],
        analysis_source_sha256=sha256(Path(__file__)), input_sha256=dependencies,
        checks=checks, failed_checks=[k for k, v in checks.items() if not v],
        cold_short_scope_pass=stop == .2 and selected, cold_C2_scope_pass=stop == 20 and selected,
        bounded_diagnostic_admission_pass=stop == .2 and diagnostic,
        bounded_diagnostic_C2_pass=stop == 20 and diagnostic,
        bounded_initialization_review=bounded_initial,
        strict_initial_coordinate_requirements_pass=all(checks[k] for k in STRICT_INITIAL_CHECKS),
        long_chain_seed_eligible=False,
        topology_review=graphs, initial_coordinates=initial, full_EOS_comparisons=EOS,
        numerical_consistency_profile=numerical,
        actual_execution_numerics=actual_numerics,
        local_mass_energy=local, expanded_state_definitions=definitions,
        modeled_thermal_balance=balance, mechanical_latent_bridge=bridge,
        corrected_expanded_energy_residual_J=corrected, pressure_faces=pressure,
        SMA_stock_max_change_kg=float(abs(sma_mass-sma_mass[0]).max()), cycle_budgets=budgets,
        cycle_diagnostics=diagnostics, engineering_pumps=engineering_pumps(data, 0, stop),
        outlet_metrics=exchanger_metrics(data, 10, 20) if stop == 20 else None,
        all_mechanism_gates_evaluated=False, complete_hidden_state_periodicity_verified=False,
        actual_Qian_hardware_equivalence=False, legacy_cold_recipe_not_paper_all_ambient=True,
        production_recovery_allowed=False, outer_solve_eligible=False, Table4_reproduction_claim=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True);p.add_argument("--output", type=Path, required=True)
    a = p.parse_args();r = analyze(a.root.resolve(), a.output.resolve())
    print(json.dumps({k: r[k] for k in ("stop_time_s", "cold_short_scope_pass", "cold_C2_scope_pass",
        "bounded_diagnostic_admission_pass", "bounded_diagnostic_C2_pass", "long_chain_seed_eligible", "failed_checks", "cycle_budgets")}))
    if not (r["bounded_diagnostic_admission_pass"] or r["bounded_diagnostic_C2_pass"]):
        raise SystemExit(1)
