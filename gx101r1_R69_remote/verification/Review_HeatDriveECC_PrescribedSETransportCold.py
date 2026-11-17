"""Review the bounded actuator-boundary intervention, not a piston or C20 seed."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import load_case, native_value, signal, engineering_pumps
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Analyze_HeatDriveECC_SharedInventoryAblation import metadata_equal
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_SMAFlowCoordinates import liquid_wire_labels
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_CommonExpansionCold import check_actual_numerics
from Review_HeatDriveECC_CommonExpansionCost import read, compare_options, short_equation_checks
from Review_HeatDriveECC_CoupledCVPacket import on_grid, CORE_FIELDS


def block_xml(path):
    result={}
    with zipfile.ZipFile(path) as model:
        for name in model.namelist():
            if name.startswith('simulink/systems/') and name.endswith('.xml'):
                root=ET.fromstring(model.read(name))
                for b in root.iter('Block'):
                    key=(name,b.get('Name'))
                    if key in result:raise ValueError('Ambiguous persisted block identity')
                    result[key]=ET.canonicalize(ET.tostring(b,encoding='unicode'),strip_text=True)
    return result


def compare_blocks(a,b):
    targets={('simulink/systems/system_root.xml',f'SE_Stage{s}_PistonPressureSource') for s in (2,4)}
    added={('simulink/systems/system_root.xml',f'PrescribedSETransport{s}_{kind}')
        for s in (2,4) for kind in ('FromWorkspace','SimulinkPS')}
    if a.keys()-b.keys() or b.keys()-a.keys()!=added:
        raise ValueError('Unregistered block deletion/addition')
    changed={k for k in a.keys()&b.keys() if a[k]!=b[k]}
    if changed!=targets:raise ValueError('A retained solver, controller, material, geometry or accessory block changed')
    return dict(retained_blocks_bit_identical_after_XML_canonicalization=len(a)-2,
        changed_blocks=sorted(changed),added_blocks=sorted(added))


def same_nets(a,b,thermal=False):
    def partition(topology):
        if thermal:return {frozenset(r) for r in wire_nets(topology)}
        groups={}
        for key,label in liquid_wire_labels(topology).items():groups.setdefault(label,set()).add(key)
        return {frozenset(r) for r in groups.values()}
    if partition(a)!=partition(b):raise ValueError('The physical port partition changed')


def normalize(data,time):
    data['options']=matlab_metadata(data['options'])
    for group in ('native','workspace','sources'):
        data[group]={key:dict(row,time_s=time,values=on_grid(row,time)) for key,row in data[group].items()}
    data['time']=time
    return data


def analyze(root,output):
    if output.exists():raise FileExistsError('Never overwrite a transport review')
    manifest_path=root/'prescribed_transport_execution.json';e=read(manifest_path)
    if (not e['execution_complete'] or e['stop_time_s']!=5.2 or e['full_OP_loaded_or_saved']
            or e['physical_state_history_saved'] or e['long_chain_seed_eligible'] or e['production_recovery_allowed']):
        raise ValueError('Not the declared first-active-blow cold experiment')
    dependencies={str(manifest_path):sha256(manifest_path)}
    def verify(path,expected):
        path=Path(path)
        if sha256(path)!=expected:raise ValueError('Changed reviewed input: '+str(path))
        dependencies[str(path)]=expected
    for role in ('execution','review','runtime'):
        verify(e['source_'+role+'_path'],e['source_'+role+'_sha256'])
    project=Path(__file__).resolve().parents[2]
    for file,key in (('Run_HeatDriveECC_PrescribedSETransportCold.m','producer_sha256'),
            ('Apply_HeatDriveECC_PrescribedSETransport.m','applicator_sha256'),
            ('Build_HeatDriveECC_PrescribedSETransport.m','command_builder_sha256'),
            ('Capture_HeatDriveECC_CoupledCVPacket.m','capture_sha256'),
            ('Extract_HeatDriveECC_TransportBoundaryTraces.m','boundary_reader_sha256')):
        blob=subprocess.check_output(['git','-C',str(project),'show',e['execution_commit']+':gx101r1_R69_remote/verification/'+file])
        if hashlib.sha256(blob).hexdigest().upper()!=e[key]:raise ValueError('Producer code is not bound to Git')
    runtime=read(e['source_runtime_path'])
    verify(runtime['base_workspace']['path'],runtime['base_workspace']['sha256'])
    for r in runtime['loaded_project_sources']:verify(r['path'],r['sha256'])
    source=read(e['source_execution_path']);source_root=Path(e['source_execution_path']).parent
    verify(source['model_path'],source['model_sha256']);verify(e['model_path'],e['model_sha256'])
    blocks=compare_blocks(block_xml(source['model_path']),block_xml(e['model_path']))
    for role in ('native','workspace','source','options'):
        verify(e['CV_packet'][role+'_file'],e['CV_packet'][role+'_sha256'])
        verify(source['CV_packet'][role+'_file'],source['CV_packet'][role+'_sha256'])
    for role,name in (('contract','CV_contract.json'),('tl_topology','CV_tl_topology.json'),('thermal_topology','CV_thermal_topology.json')):
        verify(root/name,e['CV_packet']['contract_file_sha256'][role])
        verify(source_root/name,source['CV_packet']['contract_file_sha256'][role])
    verify(root/'boundary_change.json',e['boundary_change_sha256'])
    verify(root/'public_cold_targets.json',e['public_cold_targets_sha256'])
    verify(source_root/'cold_public_targets.json',source['cold_targets_sha256'])
    if not metadata_equal(read(root/'public_cold_targets.json'),read(source_root/'cold_public_targets.json')):
        raise ValueError('Changed public initial targets')
    data=normalize(load_case(root,dict(arm='.')),np.arange(5201)*.001)
    baseline=normalize(load_case(source_root,dict(arm='.')),data['time'])
    compare_options(baseline['options'],data['options'],'ode3','normal',5.2)
    check_actual_numerics(data['contract']['actual_execution_numerics'],e['actual_numerics_after'],e['model_path'])
    same_nets(baseline['tl'],data['tl']);same_nets(baseline['thermal'],data['thermal'],True)
    replacements=data['contract']['prescribed_SE_transport']['replacements']
    flow_paths={r['block_path'] for r in replacements}
    actual_flow={r['block_path'] for r in data['tl']['blocks'] if r['source_file']=='foundation.thermal_liquid.sources.flow_rate_source'}
    if len(flow_paths)!=2 or flow_paths!=actual_flow or not data['contract']['prescribed_SE_transport']['retained_TL_wire_partition_identical']:
        raise ValueError('Unreviewed flow-source replacement')
    if len(data['contract']['storage_paths'])!=97 or len({p for p,n in data['sources']})!=49:
        raise ValueError('Missing storage/source coverage')
    for b in data['contract']['storage_blocks']:
        if not CORE_FIELDS[b['mask_type']]<={n for p,n in data['native'] if p==b['block_path']}:
            raise ValueError('Missing a required native state/port')
    checked=short_equation_checks(data,5.2);reference=short_equation_checks(baseline,5.2)
    time=data['time'];transport=[]
    for stage in (2,4):
        path=data['model']+f'/SE_Stage{stage}_PistonPressureSource'
        def source_value(d,name,unit):
            row=d['sources'][path,name]
            if row['unit']!=unit:raise ValueError('Unexpected source unit')
            return row['values'][:,0]
        m=source_value(data,'mdot_A','kg/s');command=source_value(data,'M','kg/s')
        old=source_value(baseline,'mdot_A','kg/s')
        transport.append(dict(stage=stage,command_tracking_max_abs_kg_s=float(abs(m-command).max()),
            delivered_mass_kg=float(-np.sum(m[1:])*.001),baseline_delivered_mass_kg=float(-np.sum(old[1:])*.001),
            downstream_B_volume_m3=float(np.sum(source_value(data,'q_B','m^3/s')[1:])*.001)))
    temperatures=[]
    for row in data['contract']['storage_blocks']:
        p=row['block_path'];name='T' if row['mask_type']=='Thermal Mass' else 'T_I'
        difference=native_value(data,p,name,'K')-native_value(baseline,p,name,'K')
        temperatures.append(dict(path=p,initial_difference_K=float(difference[0]),max_abs_difference_K=float(abs(difference).max())))
    change=read(root/'boundary_change.json');commands=change['commands']
    m2,m4=[r['first_cycle_commanded_mass_kg'] for r in commands]
    result=dict(schema='heatdrive_ecc_prescribed_SE_transport_review_v1',execution_commit=e['execution_commit'],
        execution_path=str(manifest_path),execution_sha256=sha256(manifest_path),input_sha256=dependencies,
        analysis_sha256=sha256(Path(__file__)),retained_block_verification=blocks,
        retained_TL_and_thermal_wire_partitions_identical=True,public_cold_targets_unchanged=True,
        same_physics_except_declared_SE_actuator_boundary=True,actual_time_window_s=[0,5.2],
        **checked,baseline_selected_checks=reference['checks'],actual_transport=transport,
        pressure_envelope_commanded_first_cycle_mass_kg=dict(stage2=m2,stage4=m4,difference=m2-m4),
        original_pressure_envelope_is_balanced_mass_reference=bool(abs(m2-m4)<=1e-15),
        pressure_envelope_balance_is_not_a_piston_volume_gate=True,
        measured_temperature_differences=temperatures,
        phase_max_difference=float(abs(signal(data,'ECC_constitutive21_output')[:,42:84]-signal(baseline,'ECC_constitutive21_output')[:,42:84]).max()),
        hydraulic_work_boundary=engineering_pumps(data,0,5.2),timing=e['timing'],sim_call_wall_seconds=e['wall_seconds'],
        source_C2_sim_call_wall_seconds=source['wall_seconds'],speedup_causally_quantified=False,
        source_C2_and_this_run_durations_differ=True,checkpoint_or_full_state_history_saved=False,
        complete_cycle_verified=False,all_mechanism_gates_evaluated=False,periodic_steady_state=False,
        all_first_active_blow_selected_checks_pass=checked['selected_short_equations_pass'] and all(r['command_tracking_max_abs_kg_s']<=1e-15 for r in transport),
        long_chain_seed_eligible=False,production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False,
        next_decision='Do not extend this asymmetric inherited-envelope reference unchanged; separate prescribed paper flow from engineering piston kinematics and investigate the physical-network cost structurally, not PI/compile sweeps')
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(output),checks=result['checks'],transport=transport,
        inherited_command_mass_kg=result['pressure_envelope_commanded_first_cycle_mass_kg'],timing=e['timing'])))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('root','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();r=analyze(a.root.resolve(),a.output.resolve())
    if not r['all_first_active_blow_selected_checks_pass']:raise SystemExit(1)
