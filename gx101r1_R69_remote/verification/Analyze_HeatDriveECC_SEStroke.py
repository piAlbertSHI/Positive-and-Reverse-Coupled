"""Measure complete source-face transport, without inventing a piston position."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CoupledCVPacket import on_grid


def be_integral(values, a, b, step=.001):
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or not np.isfinite(values).all() or not (0 <= a < b < len(values)):
        raise ValueError("Need a finite one-dimensional trace and two actual sample indices")
    return float(np.sum(values[a+1:b+1])*step)


def measure(root):
    read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
    execution = read(root/"common_expansion_execution.json")
    if not execution["execution_complete"] or execution["stop_time_s"] != 20:
        raise ValueError("Require the completed continuous cold C2")
    for role in ("native", "workspace", "source", "options"):
        if sha256(Path(execution["CV_packet"][role+"_file"])) != execution["CV_packet"][role+"_sha256"]:
            raise ValueError("Changed actual raw evidence")
    data = loadmat(root/"CV_options.mat", simplify_cells=True)["options"]
    if not np.array_equal(data["schedule"]["stage_end_s"], [3.5, 5., 8.5, 10.]):
        raise ValueError("Unexpected phase contract")
    geometry, material = data["geometry"], data["material"]["SE"]
    if geometry["se_utilization_definition"] != "displaced_fluid_volume_per_blow_over_bed_void_volume_Qian2017_Eq18":
        raise ValueError("Do not silently substitute the fluid/solid heat-capacity ratio")
    native, sources = load(root/"native_CV_observations.mat"), load(root/"source_CV_observations.mat")
    time = np.arange(20001)*.001
    model = data["model_name"]
    def values(group, path, name, unit):
        row = group[path, name]
        if row["unit"] != unit:
            raise ValueError("Unreviewed transport or inventory unit")
        result = on_grid(row, time)
        if result.shape != (20001, 1):
            raise ValueError("Do not flatten a spatial trace")
        return result[:, 0]
    rows, stocks, sma = [], [], []
    for cycle in (1, 2):
        start, stop = (cycle-1)*10000, cycle*10000
        for stage, a, b in ((2, start+3500, start+5000), (4, start+8500, start+10000)):
            path = model+f"/SE_Stage{stage}_PistonPressureSource"
            m = -values(sources, path, "mdot_A", "kg/s")
            q = values(sources, path, "q_B", "m^3/s")
            mb = values(sources, path, "mdot_B", "kg/s")
            rho = values(sources, path, "rho_B", "kg/m^3")
            if np.max(abs(m-mb)) > 1e-15 or np.max(abs(q*rho-mb)) > 1e-15:
                raise ValueError("Source-face transport identity failed")
            active_mass, total_mass = be_integral(m, a, b), be_integral(m, start, stop)
            active_volume, total_volume = be_integral(q, a, b), be_integral(q, start, stop)
            rows.append(dict(cycle=cycle, stage=stage, active_start_s=a*.001, active_stop_s=b*.001,
                active_mass_kg=active_mass, whole_cycle_mass_kg=total_mass,
                outside_active_mass_kg=total_mass-active_mass,
                active_B_volume_m3=active_volume, whole_cycle_B_volume_m3=total_volume,
                actual_active_displaced_volume_utilization=active_volume/geometry["se_fluid_void_volume_m3"],
                ideal_rectangular_mass_kg=.0032*1.5, geometry_declared_utilization=geometry["se_utilization"],
                volume_face="actual source B; not inferred from constant density", quadrature="1ms right endpoint BE"))
        for name in ("ColdFluidBuffer", "HotFluidBuffer"):
            path = model+"/"+name
            mass = values(native, path, "stored_mass", "kg")
            mdot = values(native, path, "mdot_A", "kg/s")
            delta = float(mass[stop]-mass[start]); integrated = be_integral(mdot, start, stop)
            stocks.append(dict(cycle=cycle, component=name, actual_delta_mass_kg=delta,
                actual_integrated_own_port_mass_kg=integrated, local_mass_residual_kg=integrated-delta))
        for stage, (a, b) in enumerate(zip([0,3500,5000,8500], [3500,5000,8500,10000]), 1):
            m = values(sources, model+"/SMA Pressure Source (TL)", "mdot_A", "kg/s")
            sl = slice(start+a+301, start+b)
            sma.append(dict(cycle=cycle, stage=stage, settled_median_mdot_A_kg_s=float(np.median(m[sl]))))
    return dict(schema="heatdrive_ecc_SE_complete_stroke_measurement_v1", source_root=str(root),
        input_sha256={str(root/"common_expansion_execution.json"):sha256(root/"common_expansion_execution.json"),
            **{str(Path(execution["CV_packet"][r+"_file"])):execution["CV_packet"][r+"_sha256"]
                for r in ("native", "workspace", "source", "options")}},
        analysis_sha256=sha256(Path(__file__)), observations=rows, buffer_own_port_mass_ledgers=stocks,
        SMA_continuous_flow_checks=sma, active_SE_mass_kg=geometry["se_mass_kg"],
        active_SE_sensible_heat_capacity_J_K=geometry["se_mass_kg"]*material["cp_J_per_kgK"],
        material_heat_capacity_ratio_is_not_Qian_utilization=True,
        actual_piston_position_area_or_force_data_available=False,
        equal_mass_transport_is_not_equal_volume_stroke=True,
        reported_ratios_are_not_new_acceptance_thresholds=True,
        observed_transport_discrepancy_explains_SCP_gap=False,
        all_mechanism_gates_evaluated=False, periodic_steady_state=False,
        production_recovery_allowed=False, Table4_reproduction_claim=False)


def analyze(root, output):
    if output.exists():
        raise FileExistsError("Never overwrite a stroke measurement")
    result = measure(root)
    output.mkdir(parents=True)
    path = output/"SE_complete_stroke_measurement.json"
    path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    with (output/"SE_actual_blow_transport.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(result["observations"][0]))
        writer.writeheader(); writer.writerows(result["observations"])
    print(json.dumps(dict(output=str(path), observations=result["observations"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(); analyze(args.root.resolve(), args.output.resolve())
