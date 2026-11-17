"""Figures and stage budgets for a bounded, nonperiodic common-boundary C2."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import load_case, native_value
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_CoupledCVPacket import on_grid


SMA = ("SMACommonCompensator", "SMA_PumpInletConnectingPipeVolume", "SMA_PumpOutletConnectingPipeVolume")
SE = ("ColdFluidBuffer", "HotFluidBuffer")
LABELS = ("Common compensator", "Chamber 1", "Chamber 2", "CHEX buffer", "HHEX buffer")
COLORS = ("#0072B2", "#D55E00", "#009E73")


def stage_indices(ends, cycle=2):
    ends = np.asarray(ends, dtype=float)
    if (ends.shape != (4,) or not np.isfinite(ends).all() or np.any(np.diff(ends) <= 0)
            or ends[-1] != 10 or cycle not in (1, 2)):
        raise ValueError("Need the unchanged four-stage ten-second cycle")
    times = np.r_[0, ends]+(cycle-1)*10
    indices = np.rint(times*1000).astype(int)
    if np.max(abs(indices*.001-times)) > 1e-12:
        raise ValueError("Stage boundary is not a native observation sample")
    return indices


def analyze(root, review_path, output):
    if output.exists():
        raise FileExistsError("Never overwrite a common-boundary interpretation")
    read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
    review, execution = read(review_path), read(root/"common_expansion_execution.json")
    if not review["bounded_diagnostic_C2_pass"] or review["long_chain_seed_eligible"]:
        raise ValueError("Require the reviewed bounded two-cycle diagnostic, not a seed")
    for path, digest in review["input_sha256"].items():
        if sha256(Path(path)) != digest:
            raise ValueError("Reviewed raw or construction changed")
    data = load_case(root, dict(arm="."))
    data["options"] = matlab_metadata(data["options"])
    time = np.arange(20001)*.001
    data["native"] = {key:dict(row,time_s=time,values=on_grid(row,time)) for key,row in data["native"].items()}
    data["time"] = time
    indices = stage_indices(data["options"]["schedule"]["stage_end_s"])
    masses, energies, budgets, inactive = {}, {}, [], []
    for name in SMA+SE:
        path = data["model"]+"/"+name
        masses[name] = native_value(data,path,"stored_mass","kg")
        energies[name] = native_value(data,path,"stored_energy","J")
        for stage, (a,b) in enumerate(zip(indices[:-1],indices[1:]),1):
            budgets.append(dict(component=name,cycle=2,stage=stage,start_s=float(time[a]),stop_s=float(time[b]),
                delta_mass_mg=float((masses[name][b]-masses[name][a])*1e6),
                delta_expanded_energy_J=float(energies[name][b]-energies[name][a])))
    for stage in (1,3):
        a,b = indices[stage-1]+301,indices[stage]-1
        for name in SE:
            flow = native_value(data,data["model"]+"/"+name,"mdot_A","kg/s")[a:b+1]
            inactive.append(dict(component=name,stage=stage,settled_start_s=float(time[a]),settled_stop_s=float(time[b]),
                median_mdot_mg_s=float(np.median(flow)*1e6),min_mdot_mg_s=float(flow.min()*1e6),
                max_mdot_mg_s=float(flow.max()*1e6),
                measured_integrated_mass_mg=float((masses[name][b]-masses[name][a])*1e6),
                scheduled_SE_active_route=False,zero_flow_or_closed_valve_claim=False))
    output.mkdir(parents=True)
    files = []
    def register(path):
        files.append(dict(path=str(path),bytes=path.stat().st_size,sha256=sha256(path)))
    def write_rows(name, rows):
        path = output/name
        with path.open("w",encoding="ascii",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        register(path)
    write_rows("C2_four_stage_inventory_budgets.csv",budgets)
    write_rows("C2_SE_scheduled_inactive_windows.csv",inactive)
    path=output/"actual_mass_and_energy_1ms.csv"
    with path.open("w",encoding="ascii",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["time_s"]+[n+suffix for n in SMA+SE for suffix in ("_mass_kg","_expanded_energy_J")])
        writer.writerows(zip(time,*(v for n in SMA+SE for v in (masses[n],energies[n]))))
    register(path)
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":9,"axes.labelsize":9,
        "axes.titlesize":10,"axes.spines.top":False,"axes.spines.right":False,
        "savefig.facecolor":"white","svg.fonttype":"none"})
    def save(fig,name):
        for extension in ("png","svg"):
            path=output/(name+"."+extension);fig.savefig(path,dpi=300);register(path)
        plt.close(fig)
    fig,axes=plt.subplots(2,1,figsize=(8.3,6.6))
    fig.subplots_adjust(left=.11,right=.97,bottom=.09,top=.81,hspace=.80)
    axes[0].plot(time,(masses[SMA[0]]-masses[SMA[0]][0])*1e6,lw=1.1,color=COLORS[0],label=LABELS[0])
    chamber_mass=masses[SMA[1]]+masses[SMA[2]]
    axes[0].plot(time,(chamber_mass-chamber_mass[0])*1e6,lw=1.1,color=COLORS[2],ls="--",label="Two chambers (sum)")
    for i,name in enumerate(SE):
        axes[1].plot(time,(masses[name]-masses[name][0])*1e3,lw=1.1,color=COLORS[i],label=LABELS[i+3])
    for ax,title,unit in zip(axes,("(a) SMA: one compensator and two real-EOS chambers","(b) SE: two existing buffers remain"),("mg","g")):
        ax.set(xlabel="Cold-start elapsed time (s)",ylabel=f"Mass change from t = 0 ({unit})",xlim=(0,20),xticks=[0,5,10,15,20])
        ax.set_title(title,y=1.17,loc="left")
        ax.axhline(0,color="#777777",lw=.5);ax.axvline(10,color="#777777",lw=.7,ls=":")
        ax.grid(axis="y",alpha=.18);ax.legend(loc="lower left",bbox_to_anchor=(0,1.01),frameon=False,ncol=2,fontsize=8)
        ax.ticklabel_format(axis="y",style="plain",useOffset=False)
    fig.suptitle("Full-EOS common-boundary candidate | two transient cycles, not steady",y=.97,fontsize=11)
    save(fig,"Fig01_separate_loop_actual_inventory_histories")
    fig,axes=plt.subplots(1,2,figsize=(8.6,4.2))
    fig.subplots_adjust(left=.10,right=.98,bottom=.20,top=.78,wspace=.34)
    for ax,names,labels,title in ((axes[0],SMA,LABELS[:3],"(a) SMA closed variable inventory"),
                                (axes[1],SE,LABELS[3:],"(b) SE net transfer persists")):
        values=[(masses[n][-1]-masses[n][10000])*1e6 for n in names]
        ax.bar(np.arange(len(names)),values,color=COLORS[:len(names)],width=.55)
        for i,value in enumerate(values):
            ax.annotate(f"{value:+.4f}",(i,value),xytext=(0,5 if value>=0 else -5),textcoords="offset points",
                ha="center",va="bottom" if value>=0 else "top",fontsize=8)
        ax.axhline(0,color="#555555",lw=.7)
        display_labels=[label.replace(" ","\n",1) if label=="Common compensator" else label for label in labels]
        ax.set(title=title,ylabel="Cycle 2 net mass change (mg)",xticks=np.arange(len(names)),xticklabels=display_labels)
        ax.margins(y=.28);ax.grid(axis="y",alpha=.15)
    fig.suptitle("Cycle 2 endpoint budget | independent scales for SMA and SE",y=.97,fontsize=11)
    save(fig,"Fig02_C2_separate_loop_net_mass_budgets")
    summary=dict(schema="heatdrive_ecc_common_expansion_C2_interpretation_v1",source_root=str(root),
        review_path=str(review_path),review_sha256=sha256(review_path),analysis_source_sha256=sha256(Path(__file__)),
        plotted_component_labels=dict(zip(SMA+SE,LABELS)),
        execution_manifest_sha256=sha256(root/"common_expansion_execution.json"),files=files,
        cycle2_stage_inventory_budgets=budgets,SE_scheduled_inactive_windows=inactive,
        C2_common_compensator_net_mass_change_mg=float((masses[SMA[0]][-1]-masses[SMA[0]][10000])*1e6),
        C2_SE_cold_net_mass_change_mg=float((masses[SE[0]][-1]-masses[SE[0]][10000])*1e6),
        integration_and_capture_wall_seconds=execution["wall_seconds"],cpu_seconds=execution["cpu_seconds"],
        native_leaf_access_total_seconds=execution["CV_packet"]["native_leaf_profile"]["totals_s"]["total_s"],
        performance_window=review["outlet_metrics"],bounded_diagnostic_only=True,
        previous_two_buffer_comparison_is_not_one_factor_causal="Topology, initialization priority, local consistency profile and actual global solver changed; do not attribute every difference solely to the compensator",
        original_strict_cold_specification_pass=review["strict_initial_coordinate_requirements_pass"],
        periodic_steady_state=False,all_mechanism_gates_evaluated=False,long_chain_seed_eligible=False,
        production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False)
    path=output/"C2_interpretation.json";path.write_text(json.dumps(summary,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps(dict(output=str(output),C2_common_net_mg=summary["C2_common_compensator_net_mass_change_mg"],
        C2_SE_cold_net_mg=summary["C2_SE_cold_net_mass_change_mg"],inactive_SE_windows=inactive)))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("root","review","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args();analyze(args.root.resolve(),args.review.resolve(),args.output.resolve())
