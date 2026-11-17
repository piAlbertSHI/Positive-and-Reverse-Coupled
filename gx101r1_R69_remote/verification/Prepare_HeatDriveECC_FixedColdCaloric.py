"""Check the actual source-to-stock constraint before creating a new cold arm."""
import argparse
import json
from pathlib import Path
from scipy.io import loadmat
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets


def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def prepare(contract_path,source_root,output):
    if output.exists():raise FileExistsError('Never overwrite a fixed-boundary construction')
    c=read(contract_path);e=read(source_root/'common_expansion_execution.json')
    if sha256(contract_path)!='79E749B0F845D6205A241B51F431FE2A222D75B2B140651024E99A1FEF8D4B58':raise ValueError('Unreviewed common inventory contract')
    for path,digest in c['input_sha256'].items():
        if sha256(Path(path))!=digest:raise ValueError('Changed frozen construction')
    boundary=loadmat(source_root/'source_CV_observations.mat',simplify_cells=True,variable_names=['boundary'])['boundary']
    if sha256(source_root/'source_CV_observations.mat')!=e['CV_packet']['source_sha256']:raise ValueError('Changed source type/parameter witness')
    temps=[r for r in boundary['blocks'] if r['source_file']=='foundation.thermal.sources.temperature']
    if len(temps)!=3:raise ValueError('Require all three actual thermal temperature sources')
    topology=read(source_root/'CV_thermal_topology.json');nets=wire_nets(topology)
    target=next(r['native_path'] for r in c['native_storage_mapping'] if r['reference_group']=='bus_E' and r['reference_cell']==2)
    hit=[];rows=[]
    for source in temps:
        groups=[g for g in nets if source['block_path']+':A' in g]
        if len(groups)!=1:raise ValueError('Missing actual source A thermal net')
        row=dict(source_path=source['block_path'],source_file=source['source_file'],same_net_keys=groups[0],parameters=source['parameters'])
        rows.append(row)
        if target+':M' in groups[0]:hit.append(source)
    if len(hit)!=1:raise ValueError('No unique ideal temperature source on the actual cold sink stock')
    options=loadmat(source_root/'CV_options.mat',simplify_cells=True)['options']
    if options['system']['cold_boundary_mode']!='fixed_reservoir_temperature':raise ValueError('Unexpected physical cold boundary mode')
    c['cold_boundary_mode']='fixed_reservoir_temperature';c['cold_reservoir_K']=float(options['system']['Tchex_K'])
    c['temperature_source_mapping']=rows
    c['boundary_correction']=dict(earlier_contract_sha256=sha256(contract_path),source_heat_constraint_was_omitted=True,
        actual_clamped_stock=target,actual_temperature_source=hit[0]['block_path'],state_values_reset=False,
        reaction_heat_in_new_external_ledger=True,old_free_boundary_result_is_not_a_fixed_Tc_result=True)
    c['limitations'].append('Fixed Tc reaction heat is now explicit; remaining caloric/Pipe/material/hydraulic limitations are unchanged')
    output.mkdir(parents=True)
    path=output/'fixed_cold_caloric_contract.json';path.write_text(json.dumps(c,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(path),sha256=sha256(path),cold_reservoir_K=c['cold_reservoir_K'],actual_source=hit[0]['block_path'],production_recovery_allowed=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('contract','source-root','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();prepare(a.contract.resolve(),a.source_root.resolve(),a.output.resolve())
