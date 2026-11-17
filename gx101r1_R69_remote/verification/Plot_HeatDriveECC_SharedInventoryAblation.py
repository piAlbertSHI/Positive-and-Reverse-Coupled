"""Plot measured cold inventory-law intervention without performance claims."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CoupledCVPacket import on_grid


NAMES = ("SHEXFluidBuffer", "SMAHotFluidBuffer", "ColdFluidBuffer", "HotFluidBuffer")
LABELS = ("SMA: SHEX buffer", "SMA: HHEX buffer", "SE: CHEX buffer", "SE: HHEX buffer")
COLORS = ("#0072B2", "#D55E00")


def plot(root, review_path, output):
    if output.exists():
        raise FileExistsError("Never overwrite reviewed figures")
    review = json.loads(review_path.read_text(encoding="utf-8-sig"))
    execution = root/"inventory_ablation_execution.json"
    manifest = json.loads(execution.read_text(encoding="utf-8-sig"))
    if (sha256(execution) != review["source_manifest_sha256"]
            or not review["C2_selected_mechanism_and_equation_subset_pass"]):
        raise ValueError("Need the completed, reviewed paired cold experiment")
    time = np.arange(20001)*.001
    traces = []
    dependencies = {str(review_path): sha256(review_path), str(execution): sha256(execution)}
    for case in manifest["cases"]:
        source = Path(case["CV_packet"]["native_file"])
        if sha256(source) != case["CV_packet"]["native_sha256"]:
            raise ValueError("Raw plotted evidence changed")
        dependencies[str(source)] = sha256(source)
        rows = load(source)
        values = {}
        for name in NAMES:
            selected = [row for (path, variable), row in rows.items()
                        if path.rsplit("/", 1)[-1] == name and variable == "stored_mass"]
            if len(selected) != 1 or selected[0]["unit"] != "kg":
                raise ValueError("Need unique actual mass-state observations")
            mass = on_grid(selected[0], time)[:, 0]
            values[name] = (mass-mass[0])*1e6
        traces.append(values)
    output.mkdir(parents=True)
    data_path = output/"measured_inventory_1ms.csv"
    with data_path.open("w", newline="", encoding="ascii") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s"]+[law+"_"+name+"_delta_mg" for law in ("full_EOS", "pressure_only") for name in NAMES])
        writer.writerows(zip(time, *(traces[arm][name] for arm in range(2) for name in NAMES)))
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.labelsize": 9,
        "axes.titlesize": 10, "axes.spines.top": False, "axes.spines.right": False,
        "savefig.facecolor": "white", "svg.fonttype": "none"})
    records = []
    def save(fig, name):
        for extension in ("png", "svg"):
            path = output/(name+"."+extension)
            fig.savefig(path, dpi=300)
            records.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(path)))
        plt.close(fig)
    handles = [Line2D([], [], color=COLORS[i], lw=1.3, ls=("-", "--")[i]) for i in range(2)]
    labels = ["Full EOS inventory (baseline)", "Thermal inventory term suppressed (diagnostic only)"]
    fig, axes = plt.subplots(2, 2, figsize=(8.6, 6.4))
    fig.subplots_adjust(top=.85, bottom=.09, left=.10, right=.98, hspace=.42, wspace=.29)
    for index, (ax, name, label) in enumerate(zip(axes.flat, NAMES, LABELS)):
        for arm in range(2):
            ax.plot(time, traces[arm][name], color=COLORS[arm], ls=("-", "--")[arm], lw=1.1)
        ax.axhline(0, color="#777777", lw=.5)
        ax.axvline(10, color="#999999", ls=":", lw=.8)
        ax.set(title=f"({chr(97+index)}) {label}", xlabel="Elapsed cold-start time (s)",
               ylabel="Mass change from initial state (mg)", xlim=(0, 20), xticks=[0, 5, 10, 15, 20])
        ax.ticklabel_format(axis="y", style="plain", useOffset=False)
        ax.grid(axis="y", alpha=.18)
    fig.suptitle("Matched-cold shared-bed intervention | two transient cycles", fontsize=11, y=.98)
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5, .943), frameon=False, fontsize=9)
    save(fig, "Fig01_actual_buffer_mass_histories")

    fig, axes = plt.subplots(1, 2, figsize=(8.4, 4.3))
    fig.subplots_adjust(top=.74, bottom=.17, left=.09, right=.98, wspace=.34)
    comparison = {row["component"]: row for row in review["cycle_comparison"]}
    for ax, indices, title in ((axes[0], (0, 1), "(a) SMA loop: transfer strongly suppressed"),
                               (axes[1], (2, 3), "(b) SE loop: transfer persists")):
        for arm, key in enumerate(("C2_baseline_mass_change_kg", "C2_pressure_only_mass_change_kg")):
            values = [comparison[NAMES[i]][key]*1e6 for i in indices]
            locations = np.arange(2)+(arm-.5)*.31
            ax.bar(locations, values, width=.28, color=COLORS[arm])
            for x, value in zip(locations, values):
                label = f"{value:.4f}" if abs(value) < .1 else f"{value:.3f}"
                ax.annotate(label, (x, value), xytext=(0, 4 if value >= 0 else -4),
                    textcoords="offset points", ha="center", va="bottom" if value >= 0 else "top", fontsize=8)
        ax.axhline(0, color="#555555", lw=.7)
        ax.set(title=title, ylabel="Net mass change in cycle 2 (mg)",
               xticks=[0, 1], xticklabels=[LABELS[i].split(": ")[1] for i in indices])
        ax.margins(y=.23);ax.grid(axis="y", alpha=.15)
    fig.suptitle("Cycle 2 inventory budget | local conservation passes in both arms", fontsize=11, y=.98)
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(.5, .94), frameon=False, fontsize=9)
    save(fig, "Fig02_cycle2_separate_loop_mass_budgets")
    records.append(dict(path=str(data_path), bytes=data_path.stat().st_size, sha256=sha256(data_path)))
    summary = dict(schema="heatdrive_ecc_shared_inventory_ablation_figures_v1", input_sha256=dependencies,
        plot_source_sha256=sha256(Path(__file__)), files=records, exact_plotted_time_step_s=.001,
        physically_equivalent_EOS_or_Table4_claim=False, simulated_cold_transient_cycles=2)
    (output/"figure_manifest.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(dict(figures=4, full_resolution_csv=str(data_path), output=str(output))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "review", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    plot(args.root.resolve(), args.review.resolve(), args.output.resolve())
