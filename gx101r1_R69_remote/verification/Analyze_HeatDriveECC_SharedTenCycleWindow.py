"""Join five measured shared-bed packets, not their OPs or large MAT files."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVTrajectories import stage_coordinates
from Analyze_HeatDriveECC_SavedControlVolume import PUBLIC_T, LIMITS, production_statistics
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def verify(path, expected):
    if sha256(Path(path)) != expected:
        raise ValueError("Changed window dependency: "+str(path))


def accumulate_drift(prior, values, summary):
    """Nine adjacent-cycle comparisons from ten cycles; no mixed-unit norm."""
    values = np.asarray(values)
    if values.ndim != 2 or values.shape[0] != 20001 or not np.isfinite(values).all():
        raise ValueError("Require a complete two-cycle common observation grid")
    chunks = []
    if prior is not None:
        if prior.shape != values[:10000].shape:
            raise ValueError("State coordinate count changed")
        chunks.append(values[:10000]-prior)
    chunks.append(values[10000:20000]-values[:10000])
    delta = np.concatenate(chunks)
    maximum = np.abs(delta).max(0)
    squares = np.square(delta).sum(0)
    if summary is None:
        summary = dict(maximum=maximum, squares=squares, samples=len(delta))
    else:
        summary["maximum"] = np.maximum(summary["maximum"], maximum)
        summary["squares"] += squares
        summary["samples"] += len(delta)
    return values[10000:20000].copy(), summary


def final_drift(summary):
    return dict(same_phase_max_abs_per_coordinate=summary["maximum"].tolist(),
        same_phase_rms_per_coordinate=np.sqrt(summary["squares"]/summary["samples"]).tolist(),
        same_phase_samples_per_coordinate=summary["samples"],
        adjacent_cycle_comparisons=summary["samples"]//10000, tolerance_imposed=False)


def analyze(root, output):
    if output.exists():
        raise FileExistsError("Never overwrite a measured ten-cycle review")
    result_path = root/"collection_result.json"
    collection = read(result_path)
    if (not collection["execution_complete"] or collection["window_s"] != [1400, 1500]
            or collection["logging_epoch_changed"] or collection["source_OP_edited"]
            or len(collection["completed_packets"]) != 5 or collection["latest_snapshot_s"] != 1500):
        raise ValueError("Not the completed same-epoch ten-cycle collection")
    verify(collection["source_OP_path"], collection["source_OP_sha256"])
    verify(collection["latest_OP_path"], collection["latest_OP_sha256"])
    verify(collection["context_path"], collection["context_sha256"])
    context = matlab_metadata(loadmat(collection["context_path"], simplify_cells=True))
    options, contract = context["options"], context["contract"]
    public_parts = {name: [] for name in PUBLIC_T}
    phase_parts, clocks, performance, inventory = [], [], [], []
    previous_end, previous_cycle, summaries, identities = {}, {}, {}, None
    checked, packet_checks, endpoint_matches = [], [], 0
    retired_bytes = 0
    for number, receipt in enumerate(collection["completed_packets"]):
        start, stop = 1400+20*number, 1420+20*number
        if receipt["window_s"] != [start, stop]:
            raise ValueError("Packet gap or overlap")
        verify(receipt["manifest_path"], receipt["manifest_sha256"])
        verify(receipt["review_path"], receipt["review_sha256"])
        execution, gate = read(receipt["manifest_path"]), read(receipt["review_path"])
        if (not gate["diagnostic_continuation_subset_pass"] or not all(gate["checks"].values())
                or gate["thresholds_changed"] or execution["context_sha256"] != collection["context_sha256"]):
            raise ValueError("Changed or failed packet gate")
        raw_path = Path(execution["observation_path"])
        verify(raw_path, execution["observation_sha256"])
        for path, digest in gate["input_sha256"].items():
            verify(path, digest)
        if number and receipt["retired_intermediate_OP_sha256"] != collection["completed_packets"][number-1]["accepted_OP_sha256"]:
            raise ValueError("Broken accepted-checkpoint succession")
        retired_bytes += receipt["retired_intermediate_OP_bytes"]
        checked.append(dict(path=str(raw_path), sha256=execution["observation_sha256"],
            manifest_sha256=receipt["manifest_sha256"], review_sha256=receipt["review_sha256"]))
        packet_checks.append(dict(window_s=[start, stop], checks=gate["checks"],
            corrected_endpoint_energy_residual_J=gate["thermal_balance"]["source_net_input_J"]
                - gate["mechanical_latent_bridge"]["native_constitutive_heat_BE_J"]
                - gate["thermal_balance"]["endpoint_energy_change_J"]
                + gate["mechanical_latent_bridge"]["solid_mL_delta_phase_J"]))
        raw = loadmat(raw_path, simplify_cells=True)
        time = np.arange(round(start*1000), round(stop*1000)+1)*.001
        groups = {}
        keys = set()
        for kind in ("native_packet", "workspace_packet", "source_packet", "state_packet"):
            groups[kind] = unpack(raw[kind])
            for key, row in groups[kind].items():
                identity = (kind, *key)
                keys.add((identity, row["unit"], row["values"].shape[1]))
                values = on_grid(row, time)
                if number:
                    if not np.array_equal(previous_end[identity], values[0]):
                        raise ValueError("Changed measured packet boundary: "+str(identity))
                    endpoint_matches += 1
                previous_end[identity] = values[-1].copy()
                if kind == "state_packet" or (kind == "native_packet" and key[1] in (
                        "T", "T_I", "stored_mass", "stored_energy")):
                    previous_cycle[identity], summaries[identity] = accumulate_drift(
                        previous_cycle.get(identity), values, summaries.get(identity))
        if identities is not None and keys != identities:
            raise ValueError("Trace identity/unit/channel contract changed")
        identities = keys
        workspace = {name: on_grid(row, time) for (_, name), row in groups["workspace_packet"].items()}
        cut = slice(1, None) if number else slice(None)
        clocks.append(time[cut])
        for name, source in PUBLIC_T.items():
            public_parts[name].append(workspace[source][cut])
        phase_parts.append(workspace["ECC_constitutive21_output"][cut, 42:84])
        model = contract["storage_paths"][0].split("/")[0]
        native = groups["native_packet"]
        for block in contract["storage_blocks"]:
            if block["mask_type"] != "Endpoint Buffer":
                continue
            path = block["block_path"]
            for offset in (0, 10000):
                end = offset+10000
                values = {v: convert(on_grid(native[path, v], time)[:, 0], native[path, v]["unit"], unit)
                          for v, unit in (("stored_mass", "kg"), ("stored_energy", "J"), ("T_I", "K"))}
                inventory.append(dict(buffer=path.rsplit("/", 1)[-1], cycle=int(time[end]/10),
                    mass_change_kg=float(values["stored_mass"][end]-values["stored_mass"][offset]),
                    energy_change_J=float(values["stored_energy"][end]-values["stored_energy"][offset]),
                    temperature_change_K=float(values["T_I"][end]-values["T_I"][offset])))
        chex = next(r["block_path"] for r in contract["hex_channel_records"] if r["tag"] == "chex")
        mdot = convert(on_grid(native[chex, "mdot_A"], time)[:, 0], native[chex, "mdot_A"]["unit"], "kg/s")
        _, stage, _ = stage_coordinates(time, options)
        cooling = (stage == 4)*mdot*options["system"]["cp_fluid_J_per_kgK"]*(
            workspace["cv_chex_b_T_K"][:, 0]-workspace["cv_chex_a_T_K"][:, 0])
        lift = workspace["cv_hhex_se_b_T_K"][:, 0]-workspace["cv_chex_b_T_K"][:, 0]
        for offset in (0, 10000):
            ix = slice(offset, offset+10001)
            q = float(np.trapezoid(cooling[ix], time[ix])/10)
            performance.append(dict(cycle=int(time[offset+10000]/10),
                eq9_lift_K=float(np.trapezoid(lift[ix], time[ix])/10), eq10_W=q,
                SCP_W_g=q/(1000*options["equilibrium"]["m_r_kg"])))
    time = np.concatenate(clocks)
    temperatures = {name: np.concatenate(parts).T for name, parts in public_parts.items()}
    phase = np.concatenate(phase_parts).T
    public = production_statistics(time, temperatures, [phase[:21], phase[21:]], 150, 10,
        {key: options["validation"][field] for key, field in LIMITS.items()})
    metadata = {key: (unit, count) for key, unit, count in identities}
    drift = [dict(kind=k[0], block_path=k[1], state_name=k[2], unit=metadata[k][0],
        channel_count=metadata[k][1], **final_drift(value)) for k, value in summaries.items()]
    metrics = {name: dict(mean=float(np.mean([r[name] for r in performance])),
        cycle_span=float(np.ptp([r[name] for r in performance])))
        for name in ("eq9_lift_K", "eq10_W", "SCP_W_g")}
    out = dict(schema="heatdrive_ecc_shared_ten_cycle_measured_review_v1", window_s=[1400, 1500],
        collection_path=str(result_path), collection_sha256=sha256(result_path), dependencies=checked,
        analysis_source_sha256=sha256(Path(__file__)), exact_common_grid_samples=len(time),
        measured_boundary_match_count=endpoint_matches, matched_trace_groups_per_boundary=len(identities),
        all_five_packet_diagnostic_subsets_pass=True, packet_checks=packet_checks,
        public_temperature_phase_periodicity=public, metrics=metrics, cycle_metrics=performance,
        native_inventory_cycles=inventory, observed_coordinate_drift=drift,
        latest_OP_path=collection["latest_OP_path"], latest_OP_sha256=collection["latest_OP_sha256"],
        retired_intermediate_checkpoint_bytes=retired_bytes,
        raw_bytes=sum(Path(r["path"]).stat().st_size for r in checked),
        all_physical_inventory_periodic_thresholds_declared=False,
        packed_solver_coordinates_have_compiled_physical_mapping=False,
        complete_hidden_state_periodicity_verified=False, all_mechanism_gates_evaluated=False,
        material_model_is_reduced_not_Qian_polycrystal_validation=True,
        production_recovery_allowed=False, outer_solve_eligible=False, table4_reproduction_claim=False,
        simulation_executed=False, physical_state_reconstructed=False,
        interpretation="Ten measured cycles and original public gates; inventories/PI reported separately without new arbitrary tolerances")
    output.mkdir(parents=True)
    (output/"shared_ten_cycle_review.json").write_text(json.dumps(out, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    r = analyze(a.root.resolve(), a.output.resolve())
    print(json.dumps({"public_periodic": r["public_temperature_phase_periodicity"]["statistics"]["periodic_steady_state"],
        "metrics": r["metrics"], "boundary_matches": r["measured_boundary_match_count"],
        "raw_bytes": r["raw_bytes"], "retired_checkpoint_bytes": r["retired_intermediate_checkpoint_bytes"]}))
