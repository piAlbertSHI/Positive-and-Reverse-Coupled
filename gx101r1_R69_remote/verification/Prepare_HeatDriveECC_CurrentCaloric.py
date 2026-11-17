"""Seal declared current cold parameters, never import a trajectory or OP."""
import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_SMAFlowCoordinates import liquid_wire_labels
from Audit_HeatDriveECC_TLDomainInventory import literal_vector, resolve_domains
from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid


def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def conductivity(model,block_name,temperature):
    matches=[]
    with zipfile.ZipFile(model) as archive:
        for name in archive.namelist():
            if name.startswith('simulink/systems/') and name.endswith('.xml'):
                for block in ET.fromstring(archive.read(name)).iter('Block'):
                    if block.get('Name')==block_name:matches.append(block)
    if len(matches)!=1:raise ValueError('Ambiguous settings block')
    def parameter(name):
        values=[p.text for p in matches[0].iter('P') if p.get('Name')==name]
        if len(values)!=1:raise ValueError('Missing or ambiguous saved property parameter')
        return values[0]
    if parameter('T_TLU_unit')!='K' or parameter('k_TLU_2_unit')!='mW/m/K':raise ValueError('Unreviewed conductivity units')
    if not np.array_equal(literal_vector(parameter('T_TLU')),temperature):raise ValueError('Conductivity and energy tables use different knots')
    return literal_vector(parameter('k_TLU_2'))*.001


def prepare(source_root,review_path,output):
    if output.exists():raise FileExistsError('Never overwrite a current reference construction')
    execution_path=source_root/'common_expansion_execution.json'
    if sha256(execution_path)!='8397468C165A9B1BF74AC9AC3F4787CE12CF029605FF103B705D8F18C3439051':raise ValueError('Unreviewed source execution')
    if sha256(review_path)!='30301CD300024BF769ACEF96C6D7E3E4C6F579E71DE5AC7D32B33572B9783671':raise ValueError('Unreviewed source C2')
    e=read(execution_path);design=read(e['design_file']);runtime=read(Path(design['source_epoch'])/'state_interface_roundtrip.json')
    dependencies={str(execution_path):sha256(execution_path),str(review_path):sha256(review_path)}
    def verify(path,expected):
        path=Path(path)
        if sha256(path)!=expected:raise ValueError('Changed frozen construction '+str(path))
        dependencies[str(path)]=expected
    verify(e['design_file'],e['design_sha256']);verify(e['model_path'],e['model_sha256'])
    verify(Path(design['source_epoch'])/'state_interface_roundtrip.json',design['source_runtime_sha256'])
    for row in runtime['loaded_project_sources']:verify(row['path'],row['sha256'])
    verify(source_root/'CV_options.mat',e['CV_packet']['options_sha256'])
    for role,file in (('contract','CV_contract.json'),('tl_topology','CV_tl_topology.json'),('thermal_topology','CV_thermal_topology.json')):
        verify(source_root/file,e['CV_packet']['contract_file_sha256'][role])
    verify(source_root/'cold_public_targets.json',e['cold_targets_sha256'])
    o=matlab_metadata(loadmat(source_root/'CV_options.mat',simplify_cells=True))['options']
    inventory=read(source_root/'CV_contract.json');topology=read(source_root/'CV_tl_topology.json')
    if len(inventory['storage_paths'])!=97:raise ValueError('Expected the single-compensator 97-body family')
    assignment,count=resolve_domains(topology)
    if count!=2:raise ValueError('Fluid domains not separated')
    tables={r['block_path']:energy_tables(r['parameters']) for r in inventory['settings_tables']}
    spec=read(source_root/'cold_public_targets.json');targets={r['path']:r for r in spec['targets']}
    if len(targets)!=158 or spec['has_private_data']:raise ValueError('Not the declared cold public construction')
    model=o['model_name'];by_path={r['block_path']:r for r in inventory['storage_blocks']}
    def target(path,state,unit):
        key=path[len(model)+1:]+'/'+state;r=targets[key]
        if r['source_time_s']!=0 or r['unit']!=unit:raise ValueError('Wrong cold target clock/unit')
        return r['value']
    def param(row,key,unit):
        q=row['mask_parameters'][key]
        if q['unit']!=unit:raise ValueError('Unreviewed mask units')
        return q['value']
    fluids={};fluid_rows={}
    for material,path in (('SMA',model+'/SMA/HoldPipe_001'),('SE',model+'/SE/HoldPipe_001')):
        setting=assignment[path];table=tables[setting];t=table['cp'].grid[0]
        points=np.c_[t,np.full(len(t),850000.)]
        cp=table['cp'](points);k=conductivity(e['model_path'],setting.rsplit('/',1)[1],t)
        rho=float(table['rho']([[303.15,850000.]])[0]);f=CaloricFluid(t,cp,k,rho)
        fluids[material]=f;fluid_rows[material]=f.contract()
    c=dict(current_boundary_schema='heatdrive_ecc_current_caloric_boundary_v1',nodes=21,
        geometry={k:o['geometry'][k] for k in ('L_a_m','L_r_m','S_a_m2','S_r_m2')},
        materials={},kinetics={},fluid_components={},solid_mass_kg={},
        mass_flow_kg_s=dict(SMA=o['branch']['m_dot_sma_shex_kg_per_s'],SE=o['branch']['m_dot_se_the_kg_per_s']),
        stage_durations_s=o['schedule']['stage_durations_s'],fluid_caloric_contracts=fluid_rows,
        buffer_initial_mass_kg=o['system']['endpoint_reservoir_mass_kg'],
        water_buffer_role='adiabatic_one_port_side_compensator',advection_order=1,
        bed_Nu={m:o['branch'][m.lower()+'_pipe_Nu'] for m in ('SMA','SE')},
        active_thermal_gate_G_W_K={m:o['branch'][m.lower()+'_pipe_thermal_gate_active_G_W_per_K'] for m in ('SMA','SE')})
    material_keys=('E_m_Pa','epsilon_T','T_As_K','T_Ms_K','C_A_Pa_per_K','C_M_Pa_per_K','cp_J_per_kgK','Delta_h_J_per_kg','k_W_per_mK')
    if (o['branch']['m_dot_sma_shex_kg_per_s']!=o['branch']['m_dot_sma_the_kg_per_s']
            or o['branch']['m_dot_se_the_kg_per_s']!=o['branch']['m_dot_se_chex_kg_per_s']):
        raise ValueError('This reference requires the unchanged nominal route flow contract')
    for material in ('SMA','SE'):c['materials'][material]={k:o['material'][material][k] for k in material_keys}
    for key in ('drive_width_a_Pa','drive_width_r_Pa','rate_a_to_A_1_per_s','rate_a_to_M_1_per_s','rate_r_load_1_per_s','rate_r_stage3_unload_1_per_s'):
        c['kinetics'][key]=o['constitutive'][key]
    omitted=('phase_front_smoothing_1_per_s','se_load_hardening_Pa','se_loading_assist_Pa','se_unload_assist_Pa','se_loading_work_J_per_kg','se_unloading_work_J_per_kg')
    if any(o['constitutive'][k]!=0 for k in omitted) or o['constitutive']['rate_r_stage4_unload_1_per_s']!=c['kinetics']['rate_r_stage3_unload_1_per_s']:
        raise ValueError('Reference would omit a nonzero constitutive term')
    if o['constitutive']['max_rate_1_per_s']<max(v for k,v in c['kinetics'].items() if k.startswith('rate_')):
        raise ValueError('Native rate clipping could be active')
    mapping=[];initial=dict(fluid_T_K={},solid_a_T_K=[],solid_r_T_K=[],phase_a=[1.]*21,phase_r=[0.]*21)
    def add_pipe(name,paths,material):
        rows=[by_path[p] for p in paths];area=param(rows[0],'area','m^2');length=sum(param(r,'length','m') for r in rows)
        if any(param(r,'area','m^2')!=area or r['model_modes']['dynamic_compressibility']!='false' for r in rows):raise ValueError('Nonuniform or compressible pipe needs a different adapter')
        masses=[]
        for row in rows:
            mode=row['model_modes']
            if mode['p_nominal_unit']!='MPa' or mode['T_nominal_unit']!='K':raise ValueError('Unreviewed nominal mass units')
            rho=float(tables[assignment[row['block_path']]]['rho']([[float(mode['T_nominal']),float(mode['p_nominal'])*1e6]])[0])
            masses.append(rho*area*param(row,'length','m'))
        c['fluid_components'][name]=dict(fluid=material,nodes=len(rows),area_m2=area,length_m=length,fixed_mass_kg=sum(masses))
        initial['fluid_T_K'][name]=[target(r['block_path'],'T_I','K') for r in rows]
        mapping.extend(dict(native_path=p,reference_group=name,reference_cell=j,temperature_target_K=initial['fluid_T_K'][name][j],mass_basis='saved native nominal pipe mass',mass_kg=masses[j]) for j,p in enumerate(paths))
    for material,suffix in (('SMA','a'),('SE','r')):
        add_pipe('bed_'+suffix,[f'{model}/{material}/HoldPipe_{j:03d}' for j in range(1,22)],material)
        c['fluid_components']['bed_'+suffix].update(solid_area_m2=o['geometry']['S_'+suffix+'_m2'],
            surface_m2=o['geometry']['driver_wire_count']*np.pi*o['geometry']['driver_wire_diameter_m']*o['geometry']['L_a_m'] if material=='SMA' else o['geometry']['se_wetted_area_m2'],
            Dh_m=o['branch'][material.lower()+'_pipe_hydraulic_diameter_m'])
        solids=[by_path[f'{model}/{material}/Subsystem2/NodeMass_{j:02d}'] for j in range(1,22)]
        c['solid_mass_kg'][material]=sum(param(r,'mass','kg') for r in solids)
        for j,row in enumerate(solids):
            t=target(row['block_path'],'T','K');initial['solid_'+suffix+'_T_K'].append(t)
            mapping.append(dict(native_path=row['block_path'],reference_group='solid_'+suffix,reference_cell=j,temperature_target_K=t,mass_kg=param(row,'mass','kg'),mass_basis='compiled solid mass'))
    aliases=dict(shex=('shex','SMA',0,'endpoint_UA_sma_shex_W_per_K'),hhex_a=('hhex_sma','SMA',1,'endpoint_UA_sma_the_W_per_K'),
        hhex_r=('hhex_se','SE',1,'endpoint_UA_se_the_W_per_K'),chex=('chex','SE',2,'endpoint_UA_se_chex_W_per_K'))
    channels=inventory['hex_channel_records']
    for name,(tag,material,bus,ua) in aliases.items():
        paths=[r['block_path'] for r in channels if r['tag']==tag]
        if len(paths)!=1:raise ValueError('Missing actual HEX channel')
        add_pipe(name,paths,material);c['fluid_components'][name].update(bus_index=bus,UA_W_K=o['branch'][ua])
    c['water_chambers']=[]
    for j,leaf in enumerate(('SMA_PumpInletConnectingPipeVolume','SMA_PumpOutletConnectingPipeVolume')):
        path=model+'/'+leaf;row=by_path[path];mass=target(path,'stored_mass','kg');t=target(path,'T_I','K')
        c['water_chambers'].append(dict(native_path=path,fixed_mass_kg=mass,initial_T_K=t,volume_m3=param(row,'volume','m^3')))
        mapping.append(dict(native_path=path,reference_group='water_chambers',reference_cell=j,temperature_target_K=t,mass_kg=mass,mass_basis='declared cold mass held fixed in caloric approximation'))
    wires=liquid_wire_labels(topology);common=model+'/SMACommonCompensator'
    if wires[common+':A']!=wires[model+'/SMA Pressure Source (TL):B']:raise ValueError('Common compensator is not at actual suction')
    c['buffer_initial_masses_kg']=[];c['buffer_auxiliary_capacity_J_K']=[];initial['buffer_T_K']=[]
    for j,(leaf,material) in enumerate((('SMACommonCompensator','SMA'),('HotFluidBuffer','SE'),('ColdFluidBuffer','SE'))):
        path=model+'/'+leaf;row=by_path[path];mass=target(path,'stored_mass','kg');t=target(path,'T_I','K')
        pref=param(row,'p_environment','Pa');tref=param(row,'reference_temperature','K');table=tables[assignment[path]]
        aux=float(table['rho']([[tref,pref]])[0]*table['cp']([[tref,pref]])[0]*param(row,'tank_area','m^2')*param(row,'auxiliary_depth','m'))
        c['buffer_initial_masses_kg'].append(mass);c['buffer_auxiliary_capacity_J_K'].append(aux);initial['buffer_T_K'].append(t)
        mapping.append(dict(native_path=path,reference_group='buffer_H',reference_cell=j,temperature_target_K=t,mass_kg=mass,mass_basis='declared cold extensive mass; SE varies only by prescribed transfer'))
    buses=[model+'/SHEX/HotSinkMass']
    for name,exclude in (('/HotSinkMass','/SHEX/'),('/ColdSinkMass',''),('/ColdLoadMass','')):
        hits=[p for p in by_path if p.endswith(name) and (not exclude or exclude not in p)]
        if len(hits)!=1:raise ValueError('Ambiguous thermal boundary stock')
        buses.append(hits[0])
    c['bus_capacity_J_K']=[];initial['bus_T_K']=[]
    for j,path in enumerate(buses):
        row=by_path[path];capacity=param(row,'mass','kg')*param(row,'sp_heat','J/(K*kg)');t=target(path,'T','K')
        c['bus_capacity_J_K'].append(capacity);initial['bus_T_K'].append(t)
        mapping.append(dict(native_path=path,reference_group='bus_E',reference_cell=j,temperature_target_K=t,heat_capacity_J_K=capacity))
    scalar_sources=dict(source_K=('system','Tshex_source_K'),ambient_K=('system','T0_K'),cold_load_W=('system','cold_load_heat_W'),
        source_UA_W_K=('branch','shex_source_to_sink_UA_W_per_K'),ambient_UA_W_K=('branch','hhex_to_ambient_UA_W_per_K'),
        cold_load_UA_W_K=('branch','cold_load_to_chex_UA_W_per_K'),chex_leak_UA_W_K=('branch','chex_environment_leak_UA_W_per_K'),
        se_natural_h_W_m2K=('branch','se_natural_convection_h_W_per_m2K'))
    c.update({k:o[group][key] for k,(group,key) in scalar_sources.items()});c['initial']=initial
    if len(mapping)!=97 or {r['native_path'] for r in mapping}!=set(inventory['storage_paths']):raise ValueError('Incomplete or duplicated inventory mapping')
    c['native_storage_mapping']=mapping;c['input_sha256']=dependencies
    c['source_runtime_path']=str(Path(design['source_epoch'])/'state_interface_roundtrip.json')
    c['source_runtime_sha256']=design['source_runtime_sha256']
    c['limitations']=['Constant reference-pressure caloric approximation, not compressible EOS/OP equivalence',
        'Original reduced stage-conditioned material closure retained, not identified MAS or stage-free ablation',
        'Prescribed rectangular flow, not engineering piston pressure/area/volume qualification',
        'Local Nu wall law, not native Pipe(TL) finite-NTU/turbulent inflow closure',
        'No pressure-volume/gravity work or thermal-expansion exchange with the one-port side compensator',
        'First-order donor-cell face transport, not an assertion about Qian unpublished stencil or native regularization']
    fixture=[];rng=np.random.default_rng(171126)
    for stage,time in enumerate((1.,4.,6.,9.),1):
        for case in range(8):
            ta=np.linspace(303.15,393.15,21) if case==0 else rng.uniform(303.15,393.15,21)
            tr=np.linspace(276.95,320.,21) if case==0 else rng.uniform(276.95,320.,21)
            xa=rng.uniform(0,1,21);xr=rng.uniform(0,1,21)
            u=np.r_[time,ta,tr,xa,xr,np.zeros(168)]
            fixture.append(dict(stage=stage,input=u.tolist()))
    output.mkdir(parents=True)
    for name,value in [('current_caloric_contract.json',c),('material_parity_inputs.json',dict(schema='heatdrive_ecc_current_material_fixture_v1',source_options_file=str(source_root/'CV_options.mat'),source_options_sha256=e['CV_packet']['options_sha256'],cases=fixture))]:
        (output/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(output),mapped_bodies=len(mapping),contract_sha256=sha256(output/'current_caloric_contract.json'),production_recovery_allowed=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source-root','review','output'):p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();prepare(a.source_root.resolve(),a.review.resolve(),a.output.resolve())
