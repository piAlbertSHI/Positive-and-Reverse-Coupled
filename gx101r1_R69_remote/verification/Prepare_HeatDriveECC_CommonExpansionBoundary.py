"""Conservative cold design for one SMA pressure/expansion reference.

This is a constant-load compensator design, not a sealed-gas accumulator
or a claim to recover Qian's unspecified accessory hardware.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat
from scipy.optimize import brentq

from Analyze_HeatDriveECC_CoupledCVBalance import energy_tables
from Analyze_HeatDriveECC_CoupledCVTrajectories import stage_coordinates
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import resolve_domains
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CoupledCVPacket import on_grid


OLD_NAMES = {"SHEXFluidBuffer", "SMAHotFluidBuffer"}
NEW_NAME = "SMACommonCompensator"


def initialization_budget(compensator, table, validation):
    """Resolution budget for a bounded diagnostic, never an exact-IC claim."""
    names = ("max_periodic_endpoint_drift_K", "max_periodic_same_phase_temperature_drift_K",
             "max_periodic_same_phase_temperature_p99_drift_K", "max_periodic_same_phase_temperature_rms_drift_K")
    resolution = min(float(validation[n]) for n in names)
    if not np.isfinite(resolution) or resolution <= 0:
        raise ValueError("Invalid existing temperature resolution")
    dT = .01*resolution
    p = compensator
    T, P, M, A = p["initial_temperature_K"], p["p_environment_Pa"], p["initial_mass_kg"], p["tank_area_m2"]
    query = np.array([[T-.01, P], [T+.01, P]])
    rho, u = np.asarray(table["rho"](query)), np.asarray(table["u"](query))
    derivative_rho = float((rho[1]-rho[0])/.02)
    volume = M/rho
    E = (M*u+P*volume+M*p["gravity_m_s2"]*volume/(2*A)
         +p["preserved_reference_auxiliary_capacity_J_K"]*(query[:, 0]-p["reference_temperature_K"]))
    capacity = float((E[1]-E[0])/.02)
    if capacity <= 0 or not np.isfinite([capacity, derivative_rho]).all():
        raise ValueError("Invalid full-EOS cold perturbation scales")
    return dict(schema="heatdrive_ecc_bounded_initial_resolution_v1", temperature_budget_K=dT,
        fraction_of_smallest_existing_periodic_temperature_resolution=.01,
        existing_temperature_resolution_K=resolution,
        common_mass_budget_kg=max(1e-10+1e-11*M, abs(derivative_rho)*p["initial_volume_m3"]*dT),
        common_expanded_energy_budget_J=capacity*dT,
        local_density_temperature_slope_kg_m3_K=derivative_rho,
        expanded_thermal_capacity_J_K=capacity,
        finite_difference_half_width_K=.01,
        original_strict_coordinate_gate_preserved=True, actual_initial_states_must_be_reported=True,
        local_mass_energy_and_mechanism_thresholds_unchanged=True,
        authorizes_only_two_cycle_diagnostic=True, authorizes_long_chain_seed=False,
        production_recovery_allowed=False, Table4_reproduction_claim=False)


def aggregate(buffers, table, port_area):
    if len(buffers) != 2 or {r["block_path"].rsplit("/", 1)[-1] for r in buffers} != OLD_NAMES:
        raise ValueError("Need the two named SMA buffers, not SE inventories")
    pressures = {r["p_environment_Pa"] for r in buffers}
    gravities = {r["gravity_m_s2"] for r in buffers}
    if len(pressures) != 1 or len(gravities) != 1:
        raise ValueError("Cannot consolidate incompatible external loads")
    pressure, gravity = pressures.pop(), gravities.pop()
    area = sum(r["tank_area_m2"] for r in buffers)
    mass = sum(r["initial_mass_kg"] for r in buffers)
    energy = sum(r["initial_extended_energy_J"] for r in buffers)
    temperatures = [r["reference_temperature_K"] for r in buffers]
    if not (0 < port_area <= area and mass > 0 and area > 0 and gravity >= 0):
        raise ValueError("Invalid physical area, mass or gravity")
    lookup = lambda name, T: float(table[name]([[T, pressure]])[0])
    capacities = [r["tank_area_m2"]*r["auxiliary_depth_m"]
        *lookup("rho", r["reference_temperature_K"])*lookup("cp", r["reference_temperature_K"]) for r in buffers]
    capacity = sum(capacities)
    reference_T = sum(c*r["reference_temperature_K"] for c, r in zip(capacities, buffers))/capacity
    def extended(T):
        density = lookup("rho", T)
        volume = mass/density
        return (mass*lookup("u", T)+pressure*volume+mass*gravity*volume/(2*area)
                +capacity*(T-reference_T))
    lo, hi = min(temperatures), max(temperatures)
    if lo == hi:
        temperature = lo
        if abs(extended(temperature)-energy) > 1e-8:
            raise ValueError("Equal-temperature stocks have incompatible total energy")
    else:
        temperature = brentq(lambda T: extended(T)-energy, lo, hi, xtol=1e-12)
    new_density = lookup("rho", temperature)
    depth = capacity/(area*lookup("rho", reference_T)*lookup("cp", reference_T))
    residual = extended(temperature)-energy
    if abs(residual) > 1e-8:
        raise ValueError("New cold thermal state does not conserve the declared expanded energy")
    return dict(block_name=NEW_NAME, initial_mass_kg=mass, initial_extended_energy_J=energy,
        initial_temperature_K=temperature, reference_temperature_K=reference_T, initial_volume_m3=mass/new_density,
        initial_level_m=mass/(new_density*area), tank_area_m2=area, port_area_m2=port_area,
        p_environment_Pa=pressure, gravity_m_s2=gravity, auxiliary_depth_m=depth,
        preserved_reference_auxiliary_capacity_J_K=capacity,
        preserved_auxiliary_reference_energy_J=capacity*reference_T,
        auxiliary_reference_conserves_initial_wall_energy=True,
        initial_energy_reconstruction_residual_J=residual,
        original_total_volume_m3=sum(r["initial_volume_m3"] for r in buffers),
        EOS_mixing_volume_change_m3=mass/new_density-sum(r["initial_volume_m3"] for r in buffers),
        spatial_temperature_history_preserved=False,
        initialization_basis="New cold design preserves total mass, expanded energy, tank area and reference auxiliary capacity; the reservoirs are now one mixed physical body")


def pump_orientation(root, contract, options):
    native = load(root/"source_CV_observations.mat")
    measured = load(root/"workspace_CV_observations.mat")
    model = contract["storage_paths"][0].split("/")[0]
    pump = model+"/SMA Pressure Source (TL)"
    time = np.arange(20001)*.001
    cycle, stage, elapsed = stage_coordinates(time, options)
    flow = on_grid(native[pump, "q_A"], time)[:, 0]
    if native[pump, "q_A"]["unit"] != "m^3/s":
        raise ValueError("Unreviewed pump flow unit")
    probes = {r["source_port_name"]: r for r in contract["pump_pressure_contract"]["probes"]
              if r["source_block"] == "SMA Pressure Source (TL)"}
    if set(probes) != {"A", "B"}:
        raise ValueError("Missing physical pump faces")
    records = []
    for number in (1, 3):
        mask = (cycle == 2) & (stage == number) & (elapsed >= 1) & (elapsed < 3.2)
        if not mask.any() or not np.all(flow[mask] < 0):
            raise ValueError("The preregistered common suction point requires actual B-to-A pump flow")
        row = dict(stage=number, q_A_median_m3_s=float(np.median(flow[mask])))
        for face, probe in probes.items():
            if probe["unit"] != "MPa":
                raise ValueError("Unreviewed absolute pressure probe unit")
            row["median_p_"+face+"_Pa"] = float(np.median(on_grid(measured[model, probe["workspace_variable"]], time)[mask, 0])*1e6)
        if row["median_p_A_Pa"] <= row["median_p_B_Pa"]:
            raise ValueError("Recorded pump orientation is not a positive-work B-to-A circulator")
        records.append(row)
    return records


def prepare(epoch, paired_root, review_path, output):
    if output.exists():
        raise FileExistsError("Never overwrite a cold design contract")
    read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
    review, execution = read(review_path), read(paired_root/"inventory_ablation_execution.json")
    if (not review["C2_selected_mechanism_and_equation_subset_pass"]
            or sha256(paired_root/"inventory_ablation_execution.json") != review["source_manifest_sha256"]):
        raise ValueError("Need the reviewed paired C2 evidence, not a stale failure")
    baseline = next(r for r in execution["cases"] if r["law"] == "full_EOS")
    arm = paired_root/"full_EOS"
    for role in ("options", "native", "workspace", "source"):
        record = baseline["CV_packet"]
        if sha256(Path(record[role+"_file"])) != record[role+"_sha256"]:
            raise ValueError("Changed source used to determine the physical design")
    for role, name in (("contract", "CV_contract.json"), ("tl_topology", "CV_tl_topology.json"),
                       ("thermal_topology", "CV_thermal_topology.json")):
        if sha256(arm/name) != baseline["CV_packet"]["contract_file_sha256"][role]:
            raise ValueError("Changed source construction metadata")
    contract = read(arm/"CV_contract.json")
    options = matlab_metadata(loadmat(arm/"CV_options.mat", simplify_cells=True))["options"]
    construction_path = epoch/"endpoint_inventory_construction.json"
    construction = read(construction_path)
    buffers = [r for r in construction["buffers"] if r["block_path"].rsplit("/", 1)[-1] in OLD_NAMES]
    settings = options["validation"]["dual_fluid_domain_audit"]["sma_settings_path"]
    parameters = next(r["parameters"] for r in contract["settings_tables"] if r["block_path"] == settings)
    assignment, domains = resolve_domains(read(arm/"CV_tl_topology.json"))
    primary_pipes = sorted(r["block_path"] for r in contract["storage_blocks"]
        if r["mask_type"] == "Pipe (TL)" and assignment[r["block_path"]] == settings)
    if domains != 2 or len(primary_pipes) != 23:
        raise ValueError("Require the exact shared SMA 21 bed cells and two exchanger fluid cells")
    table = energy_tables(parameters)
    dimensions = aggregate(buffers, table, options["branch"]["connecting_pipe_flow_area_m2"])
    record = dict(schema="heatdrive_ecc_common_expansion_cold_design_v1", model_family="full_EOS_single_SMA_constant_load_compensator",
        preparation_source_sha256=sha256(Path(__file__)),
        source_epoch=str(epoch), source_runtime_sha256=sha256(epoch/"state_interface_roundtrip.json"),
        construction_path=str(construction_path), construction_sha256=sha256(construction_path),
        causal_review_path=str(review_path), causal_review_sha256=sha256(review_path),
        actual_pump_orientation=pump_orientation(arm, contract, options),
        common_connection_block="SMA Pressure Source (TL)", common_connection_face="B",
        common_connection_reason="Actual q_A is negative in both SMA routes, so B is the physical pump suction, regardless of legacy component names",
        original_SMA_buffer_paths=[r["block_path"] for r in buffers], original_buffers=buffers,
        compensator=dimensions, expected_storage_count=97, expected_type_counts=[46, 3, 2, 46],
        expected_public_target_count=158, expected_high_target_count=100,
        initialization_protocol="temperature_primary_SMA_full_EOS",
        execution_numerics="persisted_global_ode3_local_BE_1ms",
        initialization_admission=initialization_budget(dimensions, table, options["validation"]),
        numerical_consistency_profile="local_tight",
        numerical_profile_reason="Retain the executed local-tight numerical profile. Historical and current zero-time evidence rejects a claim that tightening it repairs initial-target differences. Persist and independently verify the actual global solver separately.",
        temperature_primary_pipe_paths=primary_pipes,
        temperature_primary_chamber_paths=contract["endpoint_chamber_paths"],
        dependent_SMA_u_and_chamber_mass_energy_targets="None, initial guesses only; full EOS and new pressure boundary determine actual values",
        all_fluid_property_tables_and_chamber_EOS_preserved=True,
        mechanical_load_approximation="Constant external pressure plus hydrostatic head; expanded energy includes external-load pV, gravity and inherited auxiliary capacity. No sealed-gas compliance is claimed.",
        source_for_connection_principle="https://www.xylem.com/siteassets/brand/bell-amp-gossett/resources/manual/a01500k.pdf",
        source_is_not_Qian_hardware_or_dimension_evidence=True, controls_or_constitutive_parameters_modified=False,
        retired_capacities_dropped=False, hidden_mass_return_or_state_reset=False,
        unchanged_SE_two_buffer_boundary=True, legacy_cold_recipe_not_paper_all_ambient=True,
        complete_OP_imported=False, simulation_executed=False, production_recovery_allowed=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps(dict(output=str(output), compensator=dimensions, suction_face="B", expected_storage_count=97)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("epoch", "paired-root", "review", "output"):
        p.add_argument("--"+key, type=Path, required=True)
    a = p.parse_args()
    prepare(a.epoch.resolve(), a.paired_root.resolve(), a.review.resolve(), a.output.resolve())
