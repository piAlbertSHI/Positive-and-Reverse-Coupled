"""Read bounded fixed-horizon warmup evidence; never grant full device validation."""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import (
    storage, sources, balance_window, mechanical_bridge, exchanger_metrics,
    engineering_pumps, energy_tables, resolve_domains, native_value, signal)
from Analyze_HeatDriveECC_EndpointInventoryProbe import cycle_diagnostics
from Analyze_HeatDriveECC_CoupledCVTrajectories import difference_stats
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid
from Run_HeatDriveECC_ConservativeTransport import write_json


def matlab_metadata(value):
    """Normalize scipy's MATLAB metadata arrays, never observation values."""
    if isinstance(value,dict):return {k:matlab_metadata(v) for k,v in value.items()}
    if isinstance(value,np.ndarray):
        if value.size==0 and value.dtype.kind in 'US':return ''
        return matlab_metadata(value.tolist())
    if isinstance(value,(list,tuple)):return [matlab_metadata(v) for v in value]
    if isinstance(value,np.generic):return value.item()
    return value


def resolve_runtime_metadata(root,read):
    """Follow only recorded parent links until the frozen cold epoch is found."""
    root=Path(root)
    # C120 diagnostics legitimately traverse C100 -> C80 -> C60 -> C40
    # before reaching the sealed cold runtime. Keep the chain bounded.
    for _ in range(8):
        state=root/'state_interface_roundtrip.json'
        if state.is_file():return read(state),root
        record=root/'new_process_restore.json'
        if not record.is_file():raise ValueError('Missing recorded warmup parent: '+str(root))
        root=Path(read(record)['source_root'])
    raise ValueError('Warmup parent chain is too deep')


def actual_native_window(rows, start, stop):
    clock=np.arange(round(start*1000),round(stop*1000)+1)*.001
    return {k:dict(r,time_s=clock,values=on_grid(r,clock)) for k,r in rows.items()}


def periodic_screens(d,v):
    t=d['all_native_temperature_C2_drift_K'];p=d['phase_C2_drift']
    return dict(temperature_endpoint=t['endpoint_max_abs']<=v['max_periodic_endpoint_drift_K'],
        temperature_max=t['same_phase_max_abs']<=v['max_periodic_same_phase_temperature_drift_K'],
        temperature_p99=t['same_phase_p99_abs']<=v['max_periodic_same_phase_temperature_p99_drift_K'],
        temperature_RMS=t['same_phase_RMS']<=v['max_periodic_same_phase_temperature_rms_drift_K'],
        phase_endpoint=p['endpoint_max_abs']<=v['max_periodic_phase_drift'],
        phase_p99=p['same_phase_p99_abs']<=v['max_periodic_same_phase_phase_p99_drift'],
        phase_RMS=p['same_phase_RMS']<=v['max_periodic_same_phase_phase_rms_drift'])


def control_volume_evidence(data, window_diagnostics):
    """Summarize the endpoint diagnostic inventory without granting production gates."""
    blocks=data['contract']['storage_blocks']
    native_paths={key[0] for key in data['native']}
    workspace_names={key[1] for key in data['workspace']}
    source_paths={key[0] for key in data['sources']}
    types=Counter(row['mask_type'] for row in blocks)
    endpoint_paths=set(data['contract'].get('endpoint_chamber_paths', [])) | set(
        data['contract'].get('endpoint_buffer_paths', []))
    pipe_rows=[row for row in blocks if row['mask_type']=='Pipe (TL)']
    buffer_rows=[row for row in blocks if row['mask_type']=='Endpoint Buffer']
    chamber_rows=[row for row in blocks if row['mask_type']=='Endpoint Chamber']
    pump_names=sorted(name for name in workspace_names if name.startswith('pump_pressure_'))
    table=[]
    table.append(dict(control_volume='CHEX/SHEX/HHEX boundary sources',
                      observed=bool(source_paths),
                      evidence=dict(source_trace_count=len(data['sources']),
                                    boundary_paths=len(source_paths)),
                      role='source and exchanger boundary traces'))
    table.append(dict(control_volume='SMA and SE solid beds',
                      observed=all(name in workspace_names for name in (
                          'ECC_constitutive21_output',)),
                      evidence=dict(constitutive_workspace_channels=252,
                                    native_storage_components=types.get('Thermal Mass', 0)),
                      role='temperature, phase fraction and constitutive source'))
    table.append(dict(control_volume='Endpoint buffers',
                      observed=bool(buffer_rows) and all(row['block_path'] in native_paths for row in buffer_rows),
                      evidence=dict(declared_components=len(buffer_rows),
                                    observed_paths=sum(row['block_path'] in native_paths for row in buffer_rows)),
                      role='mass, stored energy and endpoint continuity'))
    table.append(dict(control_volume='Endpoint chambers',
                      observed=bool(chamber_rows) and all(row['block_path'] in native_paths for row in chamber_rows),
                      evidence=dict(declared_components=len(chamber_rows),
                                    observed_paths=sum(row['block_path'] in native_paths for row in chamber_rows)),
                      role='manifold/chamber inventory'))
    table.append(dict(control_volume='Finite pipes and manifolds',
                      observed=bool(pipe_rows) and all(row['block_path'] in native_paths for row in pipe_rows),
                      evidence=dict(declared_pipe_components=len(pipe_rows),
                                    observed_pipe_paths=sum(row['block_path'] in native_paths for row in pipe_rows)),
                      role='pipe inventory and port ledger'))
    table.append(dict(control_volume='Pump pressure A/B probes',
                      observed=len(pump_names)>=6,
                      evidence=dict(observed_signal_count=len(pump_names),
                                    signal_names=pump_names),
                      role='hydraulic power cross-check'))
    return dict(schema='heatdrive_ecc_endpoint_control_volume_evidence_v1',
                diagnostic_only=True,
                storage_component_count=len(blocks),
                observed_native_component_count=len(native_paths),
                native_trace_count=len(data['native']),
                storage_type_counts=dict(types),
                source_trace_count=len(data['sources']),
                workspace_signal_count=len(workspace_names),
                control_volume_table=table,
                endpoint_inventory_observed=(len(native_paths)>=len(blocks)),
                pump_pressure_probe_contract_observed=len(pump_names)>=6,
                window_metrics=dict(eq9_eq10=window_diagnostics),
                complete_device_first_law_verified=False,
                periodic_steady_state=False,
                outer_solve_eligible=False,
                paired_table4_eligible=False,
                claim_boundary='Endpoint diagnostic evidence only; no production recovery or Table 4 claim.')


def plot(data,out,total_cycles):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    time=data['time'];T=[]
    for b in data['contract']['storage_blocks']:
        T.append(native_value(data,b['block_path'],'T' if b['mask_type']=='Thermal Mass' else 'T_I','K'))
    phase=signal(data,'ECC_constitutive21_output')[:,42:84]
    fig,axes=plt.subplots(2,1,figsize=(8,5.5),layout='constrained',sharex=True)
    for ax,x,label,limit in ((axes[0],np.column_stack(T),'Max same-phase temperature difference (K)',.05),
                              (axes[1],phase,'Max same-phase phase-fraction difference',None)):
        ax.plot(time[10000:]-time[10000],abs(x[10000:]-x[:10001]).max(1),color='#007A78',lw=1)
        if limit is not None:ax.axhline(limit,color='#666666',ls=':',lw=1,label='Maximum-temperature screen')
        ax.set(ylabel=label,xlim=(0,10));ax.spines[['top','right']].set_visible(False)
    axes[0].set_title(f'Cycles {total_cycles} minus {total_cycles-1}: retained actual physical coordinates')
    axes[0].legend(frameon=False,loc='upper left',bbox_to_anchor=(1.01,1.))
    axes[1].set_xlabel('Cycle phase time (s)')
    fig.savefig(out/'last_cycle_pair_differences.png',dpi=200);plt.close(fig)


def analyze(root,out,total_cycles,window_start,window_stop):
    read=lambda p:json.loads(p.read_text(encoding='utf-8'))
    rp=root/'new_process_restore.json';r=read(rp)
    expected_profile='warmup_C40' if total_cycles==40 else f'warmup_C{total_cycles}_from_C{total_cycles-20}'
    command_horizon=float(r.get('fixed_command_horizon_s',1000))
    if (not r['execution_complete'] or r['production_recovery_allowed'] or r['source_OP_edited']
            or r['observation_profile']!=expected_profile or r['actual_tout_first_s']>=window_start
            or r['actual_tout_last_s']!=window_stop or command_horizon!=total_cycles*10):
        raise ValueError('Not the proven-epoch fixed-horizon warmup')
    extension=None
    if r.get('command_horizon_extended',False):
        extension_path=root/'command_horizon_extension.json'
        if not extension_path.is_file():raise ValueError('Missing command-horizon extension evidence')
        extension=read(extension_path)
        if extension!=r.get('command_horizon_contract'):
            raise ValueError('Command-horizon extension evidence differs from execution record')
        if (not extension.get('past_command_prefix_preserved',False) or
                extension.get('physical_parameters_changed',True) or extension.get('resampling_used',True) or
                extension.get('new_horizon_s')!=command_horizon):
            raise ValueError('Command-horizon extension contract is not strict')
    for role in ('context','observation','terminal_OP'):
        if sha256(Path(r[role+'_path']))!=r[role+'_sha256']:raise ValueError('Warmup dependency changed: '+role)
    parent,runtime_root=resolve_runtime_metadata(r['source_root'],read)
    dependencies=[(parent[k+'_path'],parent[k+'_sha256'])
                  for k in ('saved_runtime_model','operating_point','interface_contract')]
    dependencies.append((parent['base_workspace']['path'],parent['base_workspace']['sha256']))
    dependencies.extend((x['path'],x['sha256']) for x in parent['loaded_project_sources'])
    construction=read(runtime_root/'endpoint_inventory_construction.json')
    for x in construction['source_components']:
        dependencies.extend(((x['path'],x['sha256']),(x['library_path'],x['library_sha256'])))
    for path,digest in dependencies:
        if sha256(Path(path))!=digest:raise ValueError('Frozen runtime dependency changed: '+path)
    context=matlab_metadata(loadmat(r['context_path'],simplify_cells=True));contract=context['contract'];options=context['options']
    # The persisted context belongs to the C100 runtime recipe. For a
    # command-only continuation, update analysis ownership to the measured
    # horizon; this does not alter any recorded signal or physical parameter.
    options=dict(options);options['schedule']=dict(options['schedule'])
    options['cycle_count']=total_cycles
    options['schedule']['total_time_s']=command_horizon
    if (options['simscape']['local_solver_choice']!='NE_BACKWARD_EULER_ADVANCER'
            or options['simscape']['local_solver_sample_time_s']!=.001 or
            options['schedule']['tau_cycle_s']!=10):
        raise ValueError('Changed local solver or command horizon')
    raw=loadmat(r['observation_path'],simplify_cells=True)
    native=actual_native_window(unpack(raw['native_packet']),window_start,window_stop)
    time=next(iter(native.values()))['time_s'];tl=contract['tl_topology'];thermal=contract['thermal_topology']
    for packet_name in ('workspace_packet','source_packet','state_packet'):
        packet=unpack(raw[packet_name])
        if not packet or min(float(x['time_s'][0]) for x in packet.values())>window_start or max(float(x['time_s'][-1]) for x in packet.values())<window_stop:
            raise ValueError(f'Retained packet does not cover the actual {window_start}--{window_stop} s audit window: '+packet_name)
    parameters={x['block_path']:x['parameters'] for x in contract['settings_tables']}
    assignment,_=resolve_domains(tl)
    data=dict(contract=contract,options=options,tl=tl,thermal=thermal,parameters=parameters,
        tables={k:energy_tables(p) for k,p in parameters.items()},assignment=assignment,
        native=native,workspace=unpack(raw['workspace_packet']),sources=unpack(raw['source_packet']),
        boundary=context['boundary'],model=contract['storage_paths'][0].split('/')[0],time=time)
    components=storage(data);boundary=sources(data);diagnostics=cycle_diagnostics(data,400)
    screens=periodic_screens(diagnostics,options['validation']);windows=[]
    for start,stop in ((window_start,window_start+10),(window_start+10,window_stop),(window_start,window_stop)):
        row=balance_window(data,components,boundary,start,stop);bridge=mechanical_bridge(data,boundary,start,stop)
        row['two_bed_mechanical_latent_bridge']=bridge
        row['external_minus_corrected_endpoint_J']=(row['source_net_input_J']-bridge['native_constitutive_heat_BE_J']
            -row['endpoint_energy_change_J']+bridge['solid_mL_delta_phase_J'])
        row['engineering_pumps']=engineering_pumps(data,start,stop)
        row['Eq9_Eq10_diagnostics']=exchanger_metrics(data,start,stop);windows.append(row)
    flow=all(all(x[k]['direction_pass'] and x[k]['instantaneous_target_pass'] and x[k].get('RMS_target_pass',True)
                 for k in ('SMA','SE_stage2','SE_stage4')) for x in diagnostics['settled_flow_original_thresholds'])
    state_rows=[]
    for key,value in unpack(raw['state_packet']).items():
        state_rows.append(dict(path=key[0],name=key[1],unit=value['unit'],
                               drift=difference_stats(on_grid(value,time),10000)))
    out.mkdir(parents=True,exist_ok=False);plot(data,out,total_cycles)
    cv_evidence=control_volume_evidence(data,windows)
    result=dict(schema='heatdrive_ecc_shared_endpoint_warmup_review_v1',execution_sha256=sha256(rp),
        reader_sha256=sha256(Path(__file__)),retained_native_window_s=[window_start,window_stop],completed_total_cycles=total_cycles,
        frozen_runtime_dependency_hash_count=len(dependencies),
        physical_continuation_window_s=[.2,window_stop],fixed_command_horizon_s=command_horizon,
        command_horizon_extended=bool(r.get('command_horizon_extended',False)),
        command_horizon_extension_sha256=(sha256(root/'command_horizon_extension.json')
                                          if extension is not None else ''),
        simulation_wall_seconds=r['simulation_wall_seconds'],terminal_OP_path=r['terminal_OP_path'],
        terminal_OP_sha256=r['terminal_OP_sha256'],retained_cycle_diagnostics=diagnostics,
        original_periodic_screens=screens,all_listed_periodic_screens_pass=all(screens.values()),
        retained_flow_subset_pass=flow,windows=windows,logged_public_state_group_drift=state_rows,
        source_OP_untouched=True,all_mechanism_gates_evaluated=False,
        complete_hidden_state_periodicity_verified=False,periodic_steady_state=False,
        terminal_OP_is_reviewed_production_seed=False,outer_solve_or_Table4_allowed=False,
        ten_steady_cycle_performance_window_available=False,Table4_reproduction_claim=False,
        control_volume_evidence=cv_evidence,
        plot_sha256=sha256(out/'last_cycle_pair_differences.png'))
    write_json(out/'shared_endpoint_warmup_review.json',result)
    print(json.dumps(dict(output=str(out),completed_total_cycles=total_cycles,retained_flow_subset_pass=flow,
        original_periodic_screens=screens,temperature_drift_K=diagnostics['all_native_temperature_C2_drift_K'],
        last_cycle_endpoint_energy_residual_J=windows[1]['external_minus_corrected_endpoint_J'],
        production_or_Table4_allowed=False)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('root','output'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--total-cycles',type=int,default=40)
    p.add_argument('--window-start',type=float,default=380)
    p.add_argument('--window-stop',type=float,default=400)
    a=p.parse_args();analyze(a.root.resolve(),a.output.resolve(),a.total_cycles,a.window_start,a.window_stop)
