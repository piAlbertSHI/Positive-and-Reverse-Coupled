"""Attribute observed inventory transport to actual chamber EOS coordinates.

The frozen-temperature/pressure split is an algebraic identity on the saved
trajectory, not a new coupled counterfactual or a fitted heat correction.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import density_table, resolve_domains
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid


def density_partition(table, volume, t0, p0, t1, p1):
    if volume <= 0 or not np.isfinite([volume, t0, p0, t1, p1]).all():
        raise ValueError("Invalid fixed-volume EOS coordinates")
    rho = table(np.array([[t0, p0], [t1, p0], [t1, p1]]))
    return dict(temperature_contribution_kg=float(volume*(rho[1]-rho[0])),
                pressure_contribution_kg=float(volume*(rho[2]-rho[1])),
                total_EOS_change_kg=float(volume*(rho[2]-rho[0])))


def analyze(root, review_path, output):
    if output.exists():
        raise FileExistsError("Never overwrite a structural attribution")
    review = json.loads(review_path.read_text(encoding="utf-8-sig"))
    collection = json.loads((root/"collection_result.json").read_text(encoding="utf-8-sig"))
    if sha256(root/"collection_result.json") != review["collection_sha256"]:
        raise ValueError("Collection identity changed")
    context_path = Path(collection["context_path"])
    if sha256(context_path) != collection["context_sha256"]:
        raise ValueError("Changed context")
    context = matlab_metadata(loadmat(context_path, simplify_cells=True))
    contract = context["contract"]
    assignment, count = resolve_domains(contract["tl_topology"])
    if count != 2:
        raise ValueError("Changed fluid-domain count")
    tables = {r["block_path"]: density_table(r["parameters"]) for r in contract["settings_tables"]}
    blocks = [b for b in contract["storage_blocks"] if b["mask_type"] in ("Endpoint Buffer", "Endpoint Chamber")]
    if len(blocks) != 6:
        raise ValueError("Need four buffers and two switched chambers")
    chambers, stages, cycles = [], [], []
    for dependency, receipt in zip(review["dependencies"], collection["completed_packets"]):
        source = Path(dependency["path"])
        if sha256(source) != dependency["sha256"]:
            raise ValueError("Changed native trajectory")
        native = unpack(loadmat(source, simplify_cells=True, variable_names=["native_packet"])["native_packet"])
        start, stop = receipt["window_s"]
        time = np.arange(start*1000, stop*1000+1)*.001
        data = {}
        for block in blocks:
            path = block["block_path"]
            def get(name, unit):
                row = native[path, name]
                return convert(on_grid(row, time)[:, 0], row["unit"], unit)
            m, temp, pressure = get("stored_mass", "kg"), get("T_I", "K"), get("p_I", "Pa")
            mdot = get("mdot_A", "kg/s")
            if block["mask_type"] == "Endpoint Chamber":
                mdot = mdot+get("mdot_B", "kg/s")
            data[path] = dict(m=m, temp=temp, pressure=pressure)
            for offset in (0, 10000):
                end = offset+10000
                cycle = int(time[end]/10)
                boundaries = np.array([offset, offset+3500, offset+5000, offset+8500, end])
                for stage, (a, b) in enumerate(zip(boundaries[:-1], boundaries[1:]), 1):
                    flux = float(np.dot(mdot[a+1:b+1], np.diff(time[a:b+1])))
                    change = float(m[b]-m[a])
                    if abs(flux-change) > 1e-15:
                        raise ValueError("Saved component mass equation does not close")
                    stages.append(dict(cycle=cycle, stage=stage, component=path, kind=block["mask_type"],
                        mass_change_kg=change, transported_mass_BE_kg=flux, residual_kg=flux-change))
                if block["mask_type"] == "Endpoint Chamber":
                    parameter = block["mask_parameters"]["volume"]
                    volume = float(convert(parameter["value"], parameter["unit"], "m^3"))
                    middle = offset+5000
                    parts = density_partition(tables[assignment[path]], volume,
                        temp[offset], pressure[offset], temp[middle], pressure[middle])
                    observed = float(m[middle]-m[offset])
                    if abs(parts["total_EOS_change_kg"]-observed) > 1e-15:
                        raise ValueError("EOS split does not reproduce actual chamber inventory")
                    chambers.append(dict(cycle=cycle, component=path, volume_m3=volume,
                        hot_half_observed_mass_change_kg=observed, **parts,
                        full_cycle_mass_change_kg=float(m[end]-m[offset])))
        for offset in (0, 10000):
            end = offset+10000;cycle = int(time[end]/10)
            hot = sum(r["hot_half_observed_mass_change_kg"] for r in chambers if r["cycle"] == cycle)
            term_T = sum(r["temperature_contribution_kg"] for r in chambers if r["cycle"] == cycle)
            term_P = sum(r["pressure_contribution_kg"] for r in chambers if r["cycle"] == cycle)
            shex = next(d for p, d in data.items() if p.endswith("/SHEXFluidBuffer"))
            dm = float(shex["m"][end]-shex["m"][offset])
            cycles.append(dict(cycle=cycle, SHEX_buffer_full_cycle_mass_gain_kg=dm,
                two_chambers_hot_half_mass_release_kg=-hot,
                release_from_temperature_kg=-term_T, release_from_pressure_kg=-term_P,
                difference_kg=dm+hot,
                ratio_buffer_gain_to_chamber_release=dm/(-hot)))
    result = dict(schema="heatdrive_ecc_shared_inventory_transfer_attribution_v1",
        review_path=str(review_path), review_sha256=sha256(review_path),
        source_sha256=sha256(Path(__file__)), window_s=[1400, 1500],
        chamber_density_decomposition=chambers, component_stage_mass_budgets=stages,
        cycle_comparison=cycles, all_local_mass_equations_rechecked=True,
        chamber_EOS_identity_rechecked=True, coupled_counterfactual_executed=False,
        parameter_causality_proven=False, asymptotic_nonconvergence_proven=False,
        physical_model_changed=False, periodic_thresholds_added=False,
        production_recovery_allowed=False, outer_solve_eligible=False,
        interpretation="Near-constant inventory exchange is observed despite public thermal periodicity. "
            "Chamber EOS changes explain the switched storage scale; test a declared structural counterfactual before more long warmup or PI tuning.")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--review", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    r = analyze(a.root.resolve(), a.review.resolve(), a.output.resolve())
    print(json.dumps(r["cycle_comparison"][-1]))
