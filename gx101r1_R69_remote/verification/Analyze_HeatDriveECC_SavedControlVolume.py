"""Recover a finite native window and quantify existing cold-run evidence offline.

Never modify the original packet, load an Operating Point, or grant production
authority. Observation completeness, equation closure and stationarity differ.
"""
import argparse
import json
from pathlib import Path

import h5py
import numpy as np

from Audit_HeatDriveECC_ColdChamberCycle import source_ledger
from Audit_HeatDriveECC_ColdCoordinateSmoke import scalar_series
from Audit_HeatDriveECC_ColdPumpPressureProbes import normalized_rows
from Audit_HeatDriveECC_C201BoundaryCycle import integral_summary
from Audit_HeatDriveECC_CoupledEnergyInventory import (
    BUFFER_NAMES, ROOT, buffer_cycle_rows, latent_decomposition, system_balance)
from Audit_HeatDriveECC_ObservedStateDrift import matlab_text
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_ObservationWindow import window_indices
from HeatDriveECC_PublicPeriodicity import audit_public_statistics


GROUPS = {"exchanger_boundaries", "solid_mechanism", "buffers",
          "pipes_and_manifolds", "pumps"}
PUBLIC_T = {"SMA_T_21_K": "SMA_Tx21_internal", "SE_T_21_K": "SE_Tx21_internal",
            "SHEX_T_K": "SHEX_hot_sink_temp_out", "HHEX_T_K": "hot_sink_temp_out",
            "CHEX_T_K": "cold_sink_temp_out"}
LIMITS = {
    "periodic_endpoint_limit_K": "max_periodic_endpoint_drift_K",
    "periodic_same_phase_temperature_p99_limit_K": "max_periodic_same_phase_temperature_p99_drift_K",
    "periodic_same_phase_temperature_rms_limit_K": "max_periodic_same_phase_temperature_rms_drift_K",
    "periodic_phase_limit": "max_periodic_phase_drift",
    "periodic_same_phase_phase_p99_limit": "max_periodic_same_phase_phase_p99_drift",
    "periodic_same_phase_phase_rms_limit": "max_periodic_same_phase_phase_rms_drift",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def cell_text(file, dataset):
    return [matlab_text(file[ref]) for ref in dataset[()].ravel()]


def checked_digest(path, expected):
    actual = sha256(path)
    if not expected or actual != expected:
        raise ValueError("Changed bound evidence: " + str(path))
    return actual


def window_fields(time, numeric, start, stop):
    indices = window_indices(time, start, stop)
    time = np.asarray(time).reshape(-1)
    result = {}
    for name, values in numeric.items():
        if values.ndim != 2 or values.shape[-1] != time.size or values.shape[0] == 0:
            raise ValueError("Wrong channel/time shape: " + name)
        selected = np.asarray(values[:, indices[0]:indices[-1]+1])
        if not np.isfinite(selected).all():
            raise ValueError("Nonfinite inside the retained native window: " + name)
        result[name] = selected
    if not result:
        raise ValueError("No numeric control-volume evidence")
    return time[indices], result


def load_packet(path, start, stop):
    with h5py.File(path) as file:
        packet = file["control_volume_packet"]
        if (matlab_text(packet["schema"]) != "heatdrive_ecc_control_volume_packet_v1"
                or not bool(packet["capture_pass"][0, 0])
                or not bool(packet["diagnostic_only"][0, 0])
                or bool(packet["production_recovery_allowed"][0, 0])):
            raise ValueError("Unsupported control-volume scope")
        declared = cell_text(file, packet["field_names"])
        fields = packet["fields"]
        groups = packet["audit/groups"]
        names = cell_text(file, groups["name"])
        required = [cell_text(file, file[ref]) for ref in groups["required_fields"][()].ravel()]
        if (len(set(declared)) != len(declared) or set(fields) != set(declared)
                or len(names) != len(GROUPS) or set(names) != GROUPS
                or set().union(*(set(r) for r in required)) != set(declared)):
            raise ValueError("Missing, duplicate or changed group/field contract")
        labels = {name: cell_text(file, fields[name]) for name in declared
                  if h5py.check_dtype(ref=fields[name].dtype) is not None}
        if any(not items or not all(items) or len(set(items)) != len(items)
               for items in labels.values()):
            raise ValueError("Empty or duplicate component identity")
        numeric = {name: fields[name] for name in declared if name not in labels}
        time, selected = window_fields(packet["time_s"][()].ravel(), numeric, start, stop)
        for kind in ("buffer", "pipe", "manifold"):
            if selected[kind+"_inventory_mass_kg"].shape[0] != len(labels[kind+"_inventory_names"]):
                raise ValueError("Component labels do not match inventory columns")
        if selected["pump_pressure_port_A_MPa"].shape[0] != len(labels["pump_pressure_port_names"]):
            raise ValueError("Pump labels do not match pressure columns")
    return time, selected, labels, [dict(name=n, required_fields=r, complete=True)
                                   for n, r in zip(names, required)]


def nearest_rank(values, fraction=.99):
    values = np.sort(np.abs(np.asarray(values).ravel()))
    if values.size == 0 or not np.isfinite(values).all():
        raise ValueError("Invalid nearest-rank sample")
    return float(values[max(0, int(np.ceil(fraction*values.size))-1)])


def production_statistics(time, temperatures, phases, count, tau, limits):
    """Same endpoints, 401 phase samples and nearest-rank P99 as MATLAB."""
    time = np.asarray(time).reshape(-1)
    if count < 10 or tau != 10 or set(temperatures) != set(PUBLIC_T) or len(phases) != 2:
        raise ValueError("Require the original ten-cycle public-statistics contract")
    start, stop = (count-10)*tau, count*tau
    ix = window_indices(time, start, stop)
    cycle_index = np.minimum(np.floor(time/tau).astype(int)+1, count)
    arrays = list(temperatures.values()) + list(phases)
    if any(a.ndim != 2 or a.shape[-1] != time.size or not np.isfinite(a[:, ix]).all()
           for a in arrays):
        raise ValueError("Nonfinite or incomplete public periodicity window")
    endpoints, extrema = [], []
    for cycle in range(count-9, count+1):
        selected = np.flatnonzero(cycle_index == cycle)
        if not selected.size:
            raise ValueError("Missing public cycle")
        endpoints.append([float(a[:, selected[-1]].mean()) for a in temperatures.values()])
        extrema.append([value for a in phases for value in
                        (float(a[:, selected].mean(0).min()), float(a[:, selected].mean(0).max()))])
    def same_phase(items):
        parts = []
        for cycle in range(count-8, count+1):
            previous = (cycle-2)*tau + np.linspace(0, tau, 401)
            current = (cycle-1)*tau + np.linspace(0, tau, 401)
            for array in items:
                parts.extend(np.interp(current, time, row)-np.interp(previous, time, row)
                             for row in array)
        values = np.concatenate(parts)
        return float(np.max(np.abs(values))), nearest_rank(values), float(np.sqrt(np.mean(values**2)))
    tmax, tp99, trms = same_phase(temperatures.values())
    pmax, pp99, prms = same_phase(phases)
    result = dict(periodic_window_cycles=10,
        last_cycle_endpoint_drift_K=float(np.max(np.abs(np.diff(endpoints, axis=0)))),
        last_cycle_phase_drift=float(np.max(np.abs(np.diff(extrema, axis=0)))),
        last_cycle_same_phase_temperature_drift_K=tmax,
        last_cycle_same_phase_temperature_p99_drift_K=tp99,
        last_cycle_same_phase_temperature_rms_drift_K=trms,
        last_cycle_same_phase_phase_drift=pmax,
        last_cycle_same_phase_phase_p99_drift=pp99,
        last_cycle_same_phase_phase_rms_drift=prms, **limits)
    from HeatDriveECC_PublicPeriodicity import PUBLIC_PREDICATES
    result["periodic_steady_state"] = all(result[value] <= result[limit]
        for _, value, limit in PUBLIC_PREDICATES)
    return dict(window_s=[start, stop], statistics=result,
                predicate_review=audit_public_statistics(result),
                scope="Public temperature/phase only; not complete internal-state periodicity")


def arm_analysis(root, arm, row, start, stop, destination):
    folder = root/arm
    time, fields, labels, groups = load_packet(folder/"control_volume_observations.mat", start, stop)
    with h5py.File(folder/"configuration.mat") as config, h5py.File(folder/"observations.mat") as raw:
        options = config["options"]
        scalar = lambda name: float(options[name][0, 0])
        if scalar("schedule/tau_cycle_s") != 10:
            raise ValueError("Changed cycle duration")
        coeff = np.array([scalar("equilibrium/"+m)*scalar("material/"+s+"/Delta_h_J_per_kg")
                          for m, s in (("m_a_kg", "SMA"), ("m_r_kg", "SE"))])
        phase = np.vstack((fields["xM_SMA_21"].mean(0), fields["xM_SE_21"].mean(0)))
        command = fields["Q_SMA_constitutive_21_W"].sum(0)+fields["Q_SE_constitutive_21_W"].sum(0)
        latent = latent_decomposition(time, command, phase, coeff)
        rates, sources, pumps = source_ledger(raw, read(folder/"thermal_connectivity.json"),
                                             time, allow_leading_warmup=True)
        if len(sources)+len(pumps) != row["source_count"] or row["storage_count"] != 119:
            raise ValueError("Incomplete modeled boundary/inventory coverage")
        source = {n: integral_summary(v, time)["BE_energy_J"] for n, v in rates.items()}
        if set(source) != set(row["source_ledger"]) or any(
                abs(v-row["source_ledger"][n]["BE_energy_J"]) > 1e-8 for n, v in source.items()):
            raise ValueError("Raw source ledger differs from hash-bound analysis")
        components = row["components"]
        if len(components) != 119 or len({c["block_path"] for c in components}) != 119:
            raise ValueError("Missing or duplicate inventory component")
        stock = sum(c["energy_endpoint_change_J"]+c.get("pressure_volume_work_J", 0) for c in components)
        balance = system_balance(source, stock, latent)
        native = normalized_rows(raw, "native", start, stop, True)
        buffers = {name: {field: scalar_series(native[ROOT+name, key], unit)
                   for field, key, unit in (("mass", "stored_mass", "kg"), ("energy", "stored_energy", "J"),
                                           ("temperature", "T_I", "K"), ("mass_flow", "mdot_A", "kg/s"))}
                   for name in BUFFER_NAMES}
        buffer_cycles = buffer_cycle_rows(time, buffers)
        public = {n: raw["signals/"+signal+"/values"][()] for n, signal in PUBLIC_T.items()}
        phase_row = raw["signals/ECC_constitutive21_output"]
        clock = phase_row["time_s"][()].ravel()
        for name in PUBLIC_T.values():
            if not np.array_equal(raw["signals/"+name+"/time_s"][()].ravel(), clock):
                raise ValueError("Public clocks differ")
        limits = {key: scalar("validation/"+value) for key, value in LIMITS.items()}
        public_periodic = production_statistics(clock, public,
            [phase_row["values"][42:63, :], phase_row["values"][63:84, :]],
            int(scalar("cycle_count")), 10, limits)
    destination.mkdir(parents=True)
    compact = destination/"control_volume_window.h5"
    with h5py.File(compact, "x") as out:
        out.attrs["schema"] = "heatdrive_ecc_saved_control_volume_window_v1"
        out.attrs["axis_order"] = "channel,time"
        out.create_dataset("time_s", data=time)
        for name, values in fields.items():
            out.create_dataset("fields/"+name, data=values, compression="gzip", shuffle=True)
        for name, values in labels.items():
            out.create_dataset("labels/"+name, data=np.asarray(values, dtype=h5py.string_dtype()))
    dominant = sorted((dict(block=c["block_path"], energy_change_J=c["energy_endpoint_change_J"])
                       for c in components), key=lambda c: abs(c["energy_change_J"]), reverse=True)[:12]
    return dict(arm=arm, window_s=[start, stop], sample_count=len(time), groups=groups,
        complete_control_volume_window=True, raw_source_contract_recomputed=True,
        compact_path=str(compact), compact_sha256=sha256(compact), compact_bytes=compact.stat().st_size,
        latent_decomposition=latent, modeled_energy_balance=balance,
        buffer_cycles=buffer_cycles, largest_storage_changes=dominant,
        public_temperature_phase_periodicity=public_periodic,
        native_inventory_periodic_window_cycles=(stop-start)/10,
        complete_internal_state_periodicity_verified=False,
        full_device_first_law_verified=False, production_recovery_allowed=False,
        engineering_pump_proxy_is_not_native_thermal_input=True,
        energy_claim_boundary="Modeled thermal plus latent equations only; real pump/electrical work is not verified")


def analyze(root, ledger_path, output):
    root, ledger_path, output = root.resolve(), ledger_path.resolve(), output.resolve()
    if output.exists() or output.is_relative_to(root):
        raise FileExistsError("Use a new analysis directory outside the immutable experiment")
    execution, ledger = read(root/"cold_chamber_execution.json"), read(ledger_path)
    if (not execution["requested_arm_collection_pass"] or execution["error_message"]
            or ledger["execution_commit"] != execution["execution_commit"]
            or not ledger["evidence_audit_pass"]):
        raise ValueError("Require completed, bound diagnostic evidence")
    start, stop = execution["simscape_log_window_start_s"], execution["stop_time_s"]
    if stop-start != 20 or ledger["logged_window_start_s"] != start or ledger["logged_window_stop_s"] != stop:
        raise ValueError("Require the actual two-cycle native window")
    repo = Path(__file__).resolve().parents[1]
    expected = {key.replace("\\", "/"): value for key, value in ledger["input_sha256"].items()}
    arms = [r["arm"] for r in ledger["arms"]]
    hashes = {"ledger": sha256(ledger_path)}
    paths = [root/"cold_chamber_execution.json"]
    for arm in arms:
        paths.extend(root/arm/name for name in ("configuration.mat", "observations.mat",
                     "control_volume_observations.mat", "thermal_connectivity.json"))
    for path in paths:
        key = path.relative_to(repo).as_posix()
        hashes[key] = checked_digest(path, expected.get(key))
    results = [arm_analysis(root, r["arm"], r, start, stop, output/r["arm"])
               for r in ledger["arms"]]
    unchanged = all(sha256(p) == hashes[p.relative_to(repo).as_posix()] for p in paths)
    if not unchanged:
        raise ValueError("Source evidence changed during offline analysis")
    result = dict(schema="heatdrive_ecc_saved_control_volume_analysis_v1", experiment_root=str(root),
        execution_commit=execution["execution_commit"], analysis_source_sha256=sha256(Path(__file__)),
        input_sha256=hashes, arms=results, simulation_executed=False,
        operating_point_loaded=False, source_state_edited=False, original_packet_overwritten=False,
        source_hashes_rechecked_after_analysis=unchanged,
        thresholds_changed=False, outer_solve_eligible=False, paired_table4_eligible=False,
        production_recovery_allowed=False, table4_reproduction_claim=False)
    target = output/"saved_control_volume_analysis.json"
    target.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment-root", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.experiment_root, args.ledger, args.output)
    print(json.dumps({"output": str(args.output), "simulation_executed": False,
        "arms": [{"arm": r["arm"], "control_volume_complete": r["complete_control_volume_window"],
                  "modeled_energy_closure_pass": r["modeled_energy_balance"]["model_equation_energy_closure_pass"],
                  "public_periodic": r["public_temperature_phase_periodicity"]["statistics"]["periodic_steady_state"],
                  "compact_bytes": r["compact_bytes"]} for r in result["arms"]]}))
