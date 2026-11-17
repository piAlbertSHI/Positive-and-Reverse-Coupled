"""Read a same-physics numerical cost matrix without granting performance gates."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import load_case, storage, sources, balance_window, mechanical_bridge, native_value, signal
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Analyze_HeatDriveECC_SharedInventoryAblation import metadata_equal, pressure_faces
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_CoupledCVPacket import CORE_FIELDS, on_grid


CHANGED_NETWORK_PARAMETERS = {"ConsistencyTolSource", "ConsistencyAbsTol", "ConsistencyRelTol", "ResidualTolerance"}
PROFILES = {"ode3_tight":("ode3","local_tight"), "ode3_inherited":("ode3","inherited"),
            "ode23t_inherited":("ode23t","inherited"), "ode23t_tight":("ode23t","local_tight")}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def physical_xml_signature(model_path):
    """All system blocks/wires must match after only declared solver fields."""
    result = {}
    with zipfile.ZipFile(model_path) as model:
        for name in model.namelist():
            if not name.startswith("simulink/systems/") or not name.endswith(".xml"):
                continue
            root = ET.fromstring(model.read(name))
            for block in root.iter("Block"):
                if block.get("Name") == "Solver\nConfiguration":
                    for p in block.iter("P"):
                        if p.get("Name") in CHANGED_NETWORK_PARAMETERS:
                            p.text = "REGISTERED_NUMERICAL_FACTOR"
            normalized = ET.canonicalize(ET.tostring(root,encoding="unicode"),strip_text=True)
            result[name] = hashlib.sha256(normalized.encode("utf-8")).hexdigest().upper()
    if not result:
        raise ValueError("No persisted system XML")
    return result


def check_numerics(case, model_path, execution_mode="normal"):
    before, after = case["actual_numerics_before"], case["actual_numerics_after"]
    if before != after:
        raise ValueError("Numerical settings changed during execution")
    solver, consistency = PROFILES[case["profile"]["name"]]
    if (case["profile"]["solver"] != solver or case["profile"]["consistency"] != consistency
            or before["global_Solver"] != solver or before["global_SimulationMode"] != execution_mode
            or before["global_SolverType"] != ("Fixed-step" if solver=="ode3" else "Variable-step")
            or before["UseLocalSolver"] != "on" or before["LocalSolverChoice"] != "NE_BACKWARD_EULER_ADVANCER"
            or float(before["LocalSolverSampleTime"]) != .001 or before["DoFixedCost"] != "off"):
        raise ValueError("Actual numerical factor or integration family mismatch")
    expected = dict(ConsistencyTolSource="GLOBAL",ConsistencyAbsTol="0.001",ConsistencyRelTol="0.001",ResidualTolerance="0.001")
    if consistency == "local_tight":
        expected = dict(ConsistencyTolSource="LOCAL",ConsistencyAbsTol="1e-12",ConsistencyRelTol="1e-9",ResidualTolerance="1e-12")
    if any(before[k] != v for k,v in expected.items()):
        raise ValueError("The registered consistency factor was not executed")
    with zipfile.ZipFile(model_path) as model:
        tree = ET.fromstring(model.read("simulink/configSet0.xml"))
        names = [p.text for p in tree.iter("P") if p.get("Name")=="SolverName"]
    if names != [solver]:
        raise ValueError("Persisted global solver is not the reported solver")


def compare_options(a, b, solver, execution_mode="normal", duration=.2):
    a,b = copy.deepcopy(a),copy.deepcopy(b)
    for row in (a,b):
        for name in ("model_path","outputs_dir","report_path"):
            row.pop(name)
    if b["simulation"]["solver"] != solver or b["simulation"]["mode"] != execution_mode:
        raise ValueError("Options do not describe the registered executable mode")
    a["simulation"]["solver"] = solver;a["simulation"]["mode"] = execution_mode
    if "stop_time_s" in a["simulation"]:
        a["simulation"]["stop_time_s"] = duration
    if not metadata_equal(a,b):
        raise ValueError("A non-factor physical/control option changed")


def short_equation_checks(data, duration):
    components,boundary=storage(data),sources(data)
    balance=balance_window(data,components,boundary,0,duration);bridge=mechanical_bridge(data,boundary,0,duration)
    corrected=balance["source_net_input_J"]-bridge["native_constitutive_heat_BE_J"]-balance["endpoint_energy_change_J"]+bridge["solid_mL_delta_phase_J"]
    local=[]
    for component in components:
        if component["kind"] in ("Endpoint Buffer","Endpoint Chamber"):
            local.append(dict(path=component["path"],**ledger(data["time"],component["M"],component["U"],component["mdot"],component["power"])))
    pressures=pressure_faces(data);phase=signal(data,"ECC_constitutive21_output")[:,42:84]
    checks=dict(local_mass_energy=all(r["mass_closure_pass"] and r["energy_closure_pass"] for r in local),
        corrected_expanded_thermal_endpoint=abs(corrected)<=1e-8,
        closed_mass_ports=balance["closed_fluid_port_mass_sum_max_abs_kg_s"]<=1e-15,
        source_port_identity=balance["source_component_identity_max_abs_W"]<=1e-8,
        force_and_displacement=bridge["force_and_displacement_checks_pass"],
        all_six_pressure_faces=all(r["pass_"] for r in pressures),phase_bounds=bool(np.all((phase>=-1e-9)&(phase<=1+1e-9))))
    return dict(checks=checks,selected_short_equations_pass=all(checks.values()),local_mass_energy=local,
        corrected_energy_residual_J=float(corrected),measured_pressure_faces=pressures)


def analyze(root, output):
    if output.exists():
        raise FileExistsError("Never overwrite a cost review")
    execution_path = root/"cost_probe_execution.json";execution = read(execution_path)
    if (not execution["execution_complete"] or execution["stop_time_s"] != .2
            or execution["old_complete_OP_loaded"] or execution["physical_or_controller_parameters_changed"]
            or execution["checkpoint_or_full_state_history_saved"] or execution["production_recovery_allowed"]):
        raise ValueError("Wrong bounded factorial probe scope")
    if len(execution["cases"]) != 4 or {r["profile"]["name"] for r in execution["cases"]} != PROFILES.keys():
        raise ValueError("Missing a factorial cell")
    project = Path(__file__).resolve().parents[2]
    producer = subprocess.check_output(["git","-C",str(project),"show",execution["execution_commit"]+
        ":gx101r1_R69_remote/verification/Profile_HeatDriveECC_CommonExpansionCost.m"])
    if hashlib.sha256(producer).hexdigest().upper() != execution["producer_sha256"]:
        raise ValueError("Execution producer not bound to Git")
    source_execution = read(execution["source_execution_path"])
    source_root = Path(execution["source_execution_path"]).parent
    for role in ("execution","review","runtime"):
        if sha256(Path(execution["source_"+role+"_path"])) != execution["source_"+role+"_sha256"]:
            raise ValueError("Probe prerequisite changed")
    source_model = Path(source_execution["model_path"])
    if sha256(source_model) != source_execution["model_sha256"]:
        raise ValueError("Frozen source topology changed")
    signature = physical_xml_signature(source_model)
    target_spec = read(source_root/"cold_public_targets.json")
    source_options = matlab_metadata(loadmat(source_root/"CV_options.mat",simplify_cells=True))["options"]
    summaries,data_sets = [],{}
    time = np.arange(201)*.001
    dependencies = {str(execution_path):sha256(execution_path)}
    for case in execution["cases"]:
        name=case["profile"]["name"];folder=root/name
        model=Path(case["model_path"])
        if sha256(model) != case["model_sha256"] or physical_xml_signature(model) != signature:
            raise ValueError("An undeclared system block, wire or physical parameter changed")
        check_numerics(case,model)
        for role in ("native","workspace","source","options"):
            p=Path(case["CV_packet"][role+"_file"])
            if sha256(p) != case["CV_packet"][role+"_sha256"]:
                raise ValueError("Cost probe raw changed")
            dependencies[str(p)]=sha256(p)
        for role,file in (("contract","CV_contract.json"),("tl_topology","CV_tl_topology.json"),("thermal_topology","CV_thermal_topology.json")):
            if sha256(folder/file) != case["CV_packet"]["contract_file_sha256"][role]:
                raise ValueError("Physical observation metadata changed")
        if sha256(folder/"public_cold_targets.json") != case["public_cold_targets_sha256"] or not metadata_equal(read(folder/"public_cold_targets.json"),target_spec):
            raise ValueError("The original public cold targets changed")
        data=load_case(root,dict(arm=name));data["options"]=matlab_metadata(data["options"])
        compare_options(source_options,data["options"],case["profile"]["solver"])
        for group in ("native","workspace","sources"):
            data[group]={key:dict(row,time_s=time,values=on_grid(row,time)) for key,row in data[group].items()}
        data["time"]=time
        if len(data["contract"]["storage_paths"]) != 97 or len({p for p,n in data["sources"]}) != 49:
            raise ValueError("Incomplete measured model coverage")
        for row in data["contract"]["storage_blocks"]:
            if not CORE_FIELDS[row["mask_type"]] <= {n for p,n in data["native"] if p==row["block_path"]}:
                raise ValueError("A required native coordinate is absent")
        summary=dict(name=name,actual_numerics=case["actual_numerics_after"],timing=case["timing"],
            unchanged_physical_system_XML=True,public_cold_targets_unchanged=True,**short_equation_checks(data,.2),
            not_a_settled_flow_or_complete_cycle_gate=True)
        summaries.append(summary);data_sets[name]=data
    reference=data_sets["ode3_tight"];comparisons=[]
    for name,data in data_sets.items():
        temperatures=[];masses=[];energies=[]
        for row in data["contract"]["storage_blocks"]:
            p=row["block_path"];variable="T" if row["mask_type"]=="Thermal Mass" else "T_I"
            temperatures.append(float(abs(native_value(data,p,variable,"K")-native_value(reference,p,variable,"K")).max()))
            if row["mask_type"] in ("Endpoint Buffer","Endpoint Chamber"):
                masses.append(float(abs(native_value(data,p,"stored_mass","kg")-native_value(reference,p,"stored_mass","kg")).max()))
                energies.append(float(abs(native_value(data,p,"stored_energy","J")-native_value(reference,p,"stored_energy","J")).max()))
        comparisons.append(dict(name=name,temperature_max_abs_K=max(temperatures),mass_state_max_abs_kg=max(masses),
            expanded_energy_state_max_abs_J=max(energies),constitutive_phase_max_abs=float(abs(signal(data,"ECC_constitutive21_output")[:,42:84]-signal(reference,"ECC_constitutive21_output")[:,42:84]).max()),
            comparison_is_not_full_cycle_numerical_convergence=True))
    result=dict(schema="heatdrive_ecc_common_expansion_cost_review_v1",execution_sha256=sha256(execution_path),
        analysis_sha256=sha256(Path(__file__)),input_sha256=dependencies,cases=summaries,trajectory_comparisons_to_ode3_tight=comparisons,
        all_four_selected_equation_subsets_pass=all(r["selected_short_equations_pass"] for r in summaries),
        physical_system_XML_signature=signature,full_cycles=0,all_mechanism_gates_evaluated=False,
        long_chain_configuration_selected=False,production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps(dict(cases=[dict(name=r["name"],timing=r["timing"],checks=r["checks"]) for r in summaries],trajectory_comparisons=comparisons)))
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True);parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args();result=analyze(args.root.resolve(),args.output.resolve())
    if not result["all_four_selected_equation_subsets_pass"]:
        raise SystemExit(1)
