"""Verify passive profiling or acceleration on the actual shared short window."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import load_case
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Analyze_HeatDriveECC_SharedInventoryAblation import metadata_equal
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_CommonExpansionCost import read, physical_xml_signature, check_numerics, compare_options, short_equation_checks, PROFILES
from Review_HeatDriveECC_CoupledCVPacket import on_grid, CORE_FIELDS


def verify_run(root):
    execution_path=root/"cost_probe_execution.json";execution=read(execution_path)
    if (not execution["execution_complete"] or execution["old_complete_OP_loaded"]
            or execution["checkpoint_or_full_state_history_saved"] or execution["production_recovery_allowed"]
            or execution["physical_or_controller_parameters_changed"] or len(execution["cases"])!=1
            or execution["mode"] not in ("block_profile","accelerator_check","classic_accelerator_check") or execution["stop_time_s"]!=.35):
        raise ValueError("Unexpected bounded profiling/acceleration experiment")
    project=Path(__file__).resolve().parents[2]
    producer=subprocess.check_output(["git","-C",str(project),"show",execution["execution_commit"]+
        ":gx101r1_R69_remote/verification/Profile_HeatDriveECC_CommonExpansionCost.m"])
    if hashlib.sha256(producer).hexdigest().upper()!=execution["producer_sha256"]:
        raise ValueError("Unbound execution producer")
    for role in ("execution","review","runtime"):
        if sha256(Path(execution["source_"+role+"_path"]))!=execution["source_"+role+"_sha256"]:
            raise ValueError("Changed source recipe or decision")
    source=read(execution["source_execution_path"]);source_root=Path(execution["source_execution_path"]).parent
    if sha256(Path(source["model_path"]))!=source["model_sha256"]:
        raise ValueError("Changed physical source SLX")
    case=execution["cases"][0];folder=root/case["profile"]["name"]
    mode="normal" if execution["mode"]=="block_profile" else "accelerator"
    model=Path(case["model_path"])
    if sha256(model)!=case["model_sha256"] or physical_xml_signature(model)!=physical_xml_signature(source["model_path"]):
        raise ValueError("Profiling or acceleration changed a physical block or wire")
    check_numerics(case,model,mode)
    if execution["mode"]=="classic_accelerator_check":
        environment=execution["classic_environment"]
        if (environment["GlobalUseClassicAccelMode_during"]!="on"
                or environment["GlobalUseClassicAccelMode_after"]!=environment["GlobalUseClassicAccelMode_before"]
                or case["actual_numerics_after"]["global_SimCompilerOptimization"]!="on"
                or not case["compiled_MEX_artifacts"]):
            raise ValueError("Classic compiled execution or process-local restoration not evidenced")
        for artifact in case["compiled_MEX_artifacts"]:
            if sha256(Path(artifact["path"]))!=artifact["sha256"]:
                raise ValueError("Compiled acceleration artifact changed")
    for role in ("native","workspace","source","options"):
        if sha256(Path(case["CV_packet"][role+"_file"]))!=case["CV_packet"][role+"_sha256"]:
            raise ValueError("Changed captured evidence")
    for role,file in (("contract","CV_contract.json"),("tl_topology","CV_tl_topology.json"),("thermal_topology","CV_thermal_topology.json")):
        if sha256(folder/file)!=case["CV_packet"]["contract_file_sha256"][role]:
            raise ValueError("Changed physical observation contract")
    if sha256(folder/"public_cold_targets.json")!=case["public_cold_targets_sha256"] or not metadata_equal(read(folder/"public_cold_targets.json"),read(source_root/"cold_public_targets.json")):
        raise ValueError("Changed public t=0 conditions")
    data=load_case(root,dict(arm=case["profile"]["name"]));data["options"]=matlab_metadata(data["options"])
    source_options=matlab_metadata(loadmat(source_root/"CV_options.mat",simplify_cells=True))["options"]
    compare_options(source_options,data["options"],"ode3",mode,.35)
    time=np.arange(351)*.001
    for group in ("native","workspace","sources"):
        data[group]={k:dict(r,time_s=time,values=on_grid(r,time)) for k,r in data[group].items()}
    data["time"]=time
    if len(data["contract"]["storage_paths"])!=97 or len({p for p,n in data["sources"]})!=49:
        raise ValueError("Incomplete measured topology")
    for row in data["contract"]["storage_blocks"]:
        if not CORE_FIELDS[row["mask_type"]]<={n for p,n in data["native"] if p==row["block_path"]}:
            raise ValueError("Incomplete native state/port coverage")
    return execution,case,folder,data


def compare_traces(folder,reference,stop):
    time=np.arange(round(stop*1000)+1)*.001;groups=[]
    for name in ("native","workspace","source"):
        a,b=load(folder/(name+"_CV_observations.mat")),load(reference/(name+"_CV_observations.mat"))
        if a.keys()!=b.keys():
            raise ValueError("Different observed physical/constitutive coordinate coverage")
        differences=[]
        for key,row in a.items():
            if row["unit"]!=b[key]["unit"]:
                raise ValueError("Changed coordinate unit")
            x,y=on_grid(row,time),on_grid(b[key],time)
            if not np.array_equal(x,y):
                differences.append(dict(path=key[0],variable=key[1],unit=row["unit"],max_abs=float(abs(x-y).max())))
        groups.append(dict(group=name,traces=len(a),compared_samples=len(time),different_traces=differences))
    return dict(groups=groups,all_observed_values_bit_identical=all(not r["different_traces"] for r in groups),
        interpolation_or_state_reconstruction_used=False,stop_s=stop)


def analyze(root,reference_root,output):
    if output.exists():raise FileExistsError("Never overwrite a block/acceleration review")
    execution,case,folder,data=verify_run(root)
    reference_case=read(reference_root/"cost_probe_execution.json")
    if not reference_case["execution_complete"]:raise ValueError("Reference incomplete")
    reference_mode=reference_case.get("mode")
    if (reference_mode is None and reference_case["stop_time_s"]==.2
            and {r["profile"]["name"] for r in reference_case["cases"]}==PROFILES.keys()):
        reference_mode="factorial"
    if reference_case["source_execution_sha256"]!=execution["source_execution_sha256"]:
        raise ValueError("Not the same frozen physical family")
    reference_row=next(r for r in reference_case["cases"] if r["profile"]["name"]=="ode3_inherited")
    if sha256(Path(reference_row["model_path"]))!=reference_row["model_sha256"]:
        raise ValueError("Reference model changed")
    check_numerics(reference_row,reference_row["model_path"])
    if physical_xml_signature(case["model_path"])!=physical_xml_signature(reference_row["model_path"]):
        raise ValueError("Reference physical system differs")
    for role in ("native","workspace","source","options"):
        if sha256(Path(reference_row["CV_packet"][role+"_file"]))!=reference_row["CV_packet"][role+"_sha256"]:
            raise ValueError("Reference raw changed")
    reference=reference_root/"ode3_inherited"
    if execution["mode"]=="block_profile":
        if reference_mode!="factorial":raise ValueError("Profiling reference must be the measured unprofiled matrix case")
        compared=compare_traces(folder,reference,.2)
        profile_file=folder/"block_cost_profile.json"
        if sha256(profile_file)!=case["block_cost_profile_sha256"]:raise ValueError("Changed public block profile")
        profile=read(profile_file)
        rows=profile["execution_rows"]
        simulation=next(r for r in rows if r["depth"]==1 and r["location"]=="simulationPhase")
        major=sorted((r for r in rows if r["location"].endswith("Outputs.Major")),key=lambda r:r["self_time_s"],reverse=True)
        attribution=dict(simulation_phase_s=simulation["total_time_s"],major_self_time_ranking=major[:12],
            dominant_major_share_of_simulation=major[0]["self_time_s"]/simulation["total_time_s"],
            profiled_timing_is_not_a_direct_unprofiled_speedup_measurement=True)
    else:
        if reference_mode!="block_profile":raise ValueError("Acceleration needs the measured normal-mode active window")
        verify_run(reference_root)
        compared=compare_traces(folder,reference,.35)
        attribution=None
    checks=short_equation_checks(data,.35)
    result=dict(schema="heatdrive_ecc_common_block_or_acceleration_review_v1",mode=execution["mode"],
        execution_path=str(root/"cost_probe_execution.json"),execution_sha256=sha256(root/"cost_probe_execution.json"),
        reference_execution_sha256=sha256(reference_root/"cost_probe_execution.json"),analysis_sha256=sha256(Path(__file__)),
        unchanged_physical_system_XML=True,public_initial_targets_unchanged=True,timing=case["timing"],
        trace_comparison=compared,attribution=attribution,**checks,
        short_observed_equivalence_and_equations_pass=compared["all_observed_values_bit_identical"] and checks["selected_short_equations_pass"],
        complete_cycle_or_state_transport_verified=False,all_mechanism_gates_evaluated=False,
        long_chain_configuration_selected=False,production_recovery_allowed=False,Table4_reproduction_claim=False)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps(dict(mode=result["mode"],bit_identical=compared["all_observed_values_bit_identical"],
        selected_checks=result["checks"],timing=case["timing"],attribution=attribution)))
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("root","reference-root","output"):p.add_argument("--"+name,type=Path,required=True)
    a=p.parse_args();r=analyze(a.root.resolve(),a.reference_root.resolve(),a.output.resolve())
    if not r["short_observed_equivalence_and_equations_pass"]:raise SystemExit(1)
