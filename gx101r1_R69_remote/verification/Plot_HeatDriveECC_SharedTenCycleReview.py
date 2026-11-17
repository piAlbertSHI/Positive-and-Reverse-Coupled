"""Separated, reproducible figures for the measured C141-C150 diagnostic."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator, StrMethodFormatter
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256


def plot(review_path, attribution_path, output):
    if output.exists():
        raise FileExistsError("Do not overwrite reviewed figures")
    review = json.loads(review_path.read_text())
    attribution = json.loads(attribution_path.read_text())
    if attribution["review_sha256"] != sha256(review_path):
        raise ValueError("Figure inputs do not share a measured window")
    output.mkdir(parents=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9,
        "axes.labelsize": 9, "axes.titlesize": 10, "axes.spines.top": False,
        "axes.spines.right": False, "savefig.facecolor": "white"})
    records = []
    def save(fig, name):
        for suffix in ("png", "pdf"):
            path = output/(name+"."+suffix)
            fig.savefig(path, dpi=300)
            records.append(dict(path=str(path), sha256=sha256(path)))
        plt.close(fig)
    cycles = [r["cycle"] for r in review["cycle_metrics"]]
    fig, axes = plt.subplots(1, 2, figsize=(8.2, 3.5), layout="constrained")
    for ax, key, title, label, fmt in zip(axes,
            ("eq9_lift_K", "SCP_W_g"), ("(a) Temperature lift", "(b) Specific cooling power"),
            ("Eq. 9 downstream-port mean (K)", "Eq. 10 / active SE mass (W/g)"),
            ("{x:.4f}", "{x:.6f}")):
        ax.plot(cycles, [r[key] for r in review["cycle_metrics"]], "o-", color="#0072B2", lw=1.2, ms=3)
        ax.set(title=title, xlabel="Completed cycle", ylabel=label)
        ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=5))
        ax.yaxis.set_major_formatter(StrMethodFormatter(fmt))
        ax.grid(axis="y", alpha=.2)
    fig.suptitle("Shared-bed C141-C150 | finite-window predictions, not Table 4 reproduction", fontsize=10)
    save(fig, "Fig01_cycle_performance")

    rows = review["public_temperature_phase_periodicity"]["predicate_review"]["predicates"]
    fig, ax = plt.subplots(figsize=(7.0, 3.3), layout="constrained")
    ratios = [r["value"]/r["limit"] for r in rows]
    ax.barh(np.arange(6), ratios, color="#009E73", height=.58)
    ax.set_yticks(np.arange(6), [r["label"] for r in rows])
    ax.invert_yaxis();ax.axvline(1, color="#555555", ls="--", lw=1)
    for index, ratio in enumerate(ratios):
        ax.text(max(.025, ratio+.025), index, f"{ratio:.3f}", va="center", fontsize=8)
    ax.set(xlim=(0, 1.14), xlabel="Observed drift / original limit (pass at or below 1)",
           title="Original six public periodic gates | not all internal-state periodicity")
    save(fig, "Fig02_public_periodic_gates")

    fig, axes = plt.subplots(2, 2, figsize=(9.0, 6.2), layout="constrained")
    for ax, names, title in ((axes[0, 0], ("SHEXFluidBuffer", "SMAHotFluidBuffer"), "(a) SMA-side cumulative inventory"),
                              (axes[0, 1], ("ColdFluidBuffer", "HotFluidBuffer"), "(b) SE-side cumulative inventory")):
        for name, color, marker in zip(names, ("#0072B2", "#D55E00"), ("o", "s")):
            values = sorted([r for r in review["native_inventory_cycles"] if r["buffer"] == name], key=lambda r:r["cycle"])
            ax.plot([140]+cycles, np.r_[0, np.cumsum([r["mass_change_kg"] for r in values])*1e6],
                    marker+"-", color=color, lw=1.1, ms=3, label=name.replace("FluidBuffer", " buffer"))
        ax.axhline(0, color="#888888", lw=.6)
        ax.set(title=title, ylabel="Mass change since C140 (mg)")
        ax.legend(frameon=False, fontsize=8, loc="best")
    comparison = attribution["cycle_comparison"]
    ax = axes[1, 0]
    for key, label, color, marker in (
            ("SHEX_buffer_full_cycle_mass_gain_kg", "SHEX full-cycle gain", "#0072B2", "o"),
            ("two_chambers_hot_half_mass_release_kg", "Two chambers: hot-half release", "#D55E00", "s")):
        ax.plot(cycles, [r[key]*1e6 for r in comparison], marker+"-", color=color, lw=1.1, ms=3, label=label)
    ax.set(title="(c) Observed transfer scales", ylabel="Mass per cycle (mg)")
    ax.yaxis.set_major_formatter(StrMethodFormatter("{x:.3f}"))
    ax.legend(frameon=False, fontsize=8)
    axes[1, 1].plot(cycles, [r["difference_kg"]*1e6 for r in comparison], "o-", color="#009E73", lw=1.1, ms=3)
    axes[1, 1].set(title="(d) Difference, not an energy residual", ylabel="SHEX gain - chamber release (mg)")
    axes[1, 1].yaxis.set_major_formatter(StrMethodFormatter("{x:.4f}"))
    for ax in axes.flat:
        ax.set_xlabel("Completed cycle")
        ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=5))
        ax.grid(axis="y", alpha=.2)
    fig.suptitle("Measured inventory drift | no structural counterfactual has been run", fontsize=10)
    save(fig, "Fig03_inventory_transfer")
    record = dict(review_sha256=sha256(review_path), attribution_sha256=sha256(attribution_path),
        plot_source_sha256=sha256(Path(__file__)), files=records, table4_reproduction_claim=False)
    (output/"figure_manifest.json").write_text(json.dumps(record, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(dict(figures=len(records), output=str(output))))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--review", type=Path, required=True)
    p.add_argument("--attribution", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args();plot(a.review, a.attribution, a.output)
