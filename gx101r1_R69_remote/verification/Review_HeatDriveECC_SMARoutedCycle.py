"""Apply the original native C1 mechanism gates to a sealed routed-inventory model."""
import argparse
from copy import deepcopy
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Prepare_HeatDriveECC_SMARoutedInventory import DT, MODEL, STOP_TICKS
from Review_HeatDriveECC_SECompliantCycle import (
    LIQUID_WIRE, WINDOWS, check_producer, evaluate_cycle, load_cycle, write_cycle_signals,
)
from Review_HeatDriveECC_SMARoutedColdProbe import (
    check_wiring, observed, peak, read_stock, read_trace,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, protected_inputs, sha256, verify_protected


FULL_TICKS=10000
SOURCE='ecc_sma_routed.routed_inventory'
GROUPS={'drive','sources','storage','workspace'}


def prefix_parity(prefix, current):
    differences=[]
    exact_values=exact_terminal=0
    for (path,key),ref in prefix.items():
        r=current[path,key]
        n=len(ref['time_s'])
        if (n!=STOP_TICKS+1 or r['unit']!=ref['unit'] or not np.array_equal(r['time_s'][:n],ref['time_s'])
                or r['values'][:n].shape!=ref['values'].shape):
            raise ValueError(f'Not a common recorded prefix: {path}/{key}')
        y=r['values'][:n]
        a=ref['values']
        x=y.view(np.uint64)==a.view(np.uint64)
        exact_values+=int(x[:-1].all())
        exact_terminal+=int(x[-1].all())
        if not x.all():
            differences.append(dict(path=path,channel=key,unit=r['unit'],
                max_abs_before_terminal=peak(y[:-1]-a[:-1]),max_abs_at_terminal=peak(y[-1]-a[-1])))
    return dict(channel_count=len(prefix),exact_before_terminal=exact_values,exact_at_terminal=exact_terminal,
                bitwise_entire_prefix=not differences,differences=differences)


def check_inventory(d, ref, current, edits):
    old=ref['control_volumes']
    by_path={r['block_path']:r for r in current['storage_blocks']}
    retained={r['block_path']:r for r in old['storage_blocks'] if r['block_path']!=d['retired']}
    extra={r['block_path']:r for r in d['routes']}
    if (len(extra)!=2 or len(retained)!=94 or len(by_path)!=96 or len(current['storage_blocks'])!=96
            or set(by_path)!=set(retained)|set(extra) or set(current['storage_paths'])!=set(by_path)
            or set(current['routed_stock_paths'])!=set(extra)
            or set(current['endpoint_chamber_paths'])!=set(old['endpoint_chamber_paths'])|set(extra)
            or current['endpoint_buffer_paths'] or current['type_counts']!=[46,0,4,46]
            or current['storage_formulation']!='endpoint_inventory_distributed_SMA_routed_stocks'):
        raise ValueError('Not the actual four SMA stocks and 92 retained components')
    if any(by_path[k]!=r for k,r in retained.items()):
        raise ValueError('Retained CV metadata changed')
    added={r['path']:r for r in edits}
    for p in extra:
        row=by_path[p]
        item=added[p]
        masks=row['mask_parameters']
        want=dict(zip(item['parameter_names'],zip(item['parameter_values'],item['parameter_units'])))
        got={k:(r['value'],r['unit']) for k,r in masks.items()}
        if row['mask_type']!='Endpoint Chamber' or row['source_file']!=SOURCE or got!=want:
            raise ValueError('Routed native parameter contract differs from the sealed prefix')
    for k in ('settings_tables','hex_channel_records','pump_pressure_contract','compliant_stocks'):
        if current[k]!=old[k]:
            raise ValueError('Changed retained scientific definition: '+k)


def partition_heat(t, data, d):
    q=read_trace(data['workspace'],MODEL,'shex_source_heat_flow_W','model-signal',t)[:,0]
    result=[]
    for start,end in WINDOWS:
        a,b=round(start/DT),round(end/DT)
        terms={}
        for r in d['routes']:
            p=r['block_path']
            v=lambda k:read_trace(data['native'],p,k,'J',t)
            terms[r['tag']]={k:float(v(k)[b]-v(k)[a]) for k in
                            ('stored_energy','fluid_energy','wall_load_energy','auxiliary_energy')}
        result.append(dict(window_s=[start,end],SHEX_external_signed_heat_J=float(np.diff(t[a:b+1])@q[a+1:b+1]),
                           routed_stock_changes_J=terms))
    return result


def incomplete_evidence(e, path):
    result=dict(completed_10_s=False,original_full_cycle_gates_evaluated=False,
                solver_event=e.get('solver_event'),solver_message=e.get('sim_error') or e['failure'],
                classification=('not_started' if e['simulation_calls']==0 else
                                'incomplete_observations' if e['physics_completed'] else 'solver_stopped_early'))
    if 'packet' in e:
        packet=observed(path.parent,e['packet'])
        pressures={}
        for (block,key),r in packet.items():
            if key.startswith('pump_pressure_sma_port_'):
                a=1e6*r['values'][:,0]
                pressures[key]=dict(last_s=float(r['time_s'][-1]),min_Pa=float(a.min()),max_Pa=float(a.max()),
                                    min_time_s=float(r['time_s'][a.argmin()]))
        result.update(last_actual_sample_s=max(float(r['time_s'][-1]) for r in packet.values()),
                      partial_packet=info(Path(e['packet']['path']),e['packet']['sha256']),observed_SMA_pressures=pressures)
    if e['physics_completed']:
        result.update(completed_10_s=True,capture_issues=e.get('capture_issues',[]))
    return result


def main(a):
    s=verified(a.registration,a.registration_sha256)
    e=verified(a.execution,a.execution_sha256)
    if (s['schema']!='ecc_sma_routed_inventory_C1_registration_v1' or s['window_s']!=[0,10]
            or s['OP_import_or_export'] or s['production_recovery_allowed'] or s['table4_eligible']
            or e['schema']!='ecc_sma_routed_inventory_cold_C1_execution_v1' or e['window_s']!=[0,10]
            or e['registration_sha256']!=s['design']['sha256'] or e['cycle_registration_sha256']!=a.registration_sha256
            or e['full_state_imported_or_saved'] or e['restart_eligible'] or e['Table4_eligible']):
        raise ValueError('Not the registered one-cycle cold structural experiment')
    check_producer('Run_HeatDriveECC_SMARoutedColdProbe.m',e['execution_commit'],e['producer_sha256'])
    check_producer('Capture_HeatDriveECC_SECyclePackets.m',e['execution_commit'],e['collector_sha256'])
    d=verified(Path(s['design']['path']),s['design']['sha256'])
    ref=verified(REPO/d['reference']['path'],d['reference']['sha256'])
    verify_protected(protected_inputs(ref))
    decision=dict(schema='ecc_sma_routed_inventory_C1_readback_v1',source=info(a.execution,a.execution_sha256),
        registration=info(a.registration,a.registration_sha256),reviewer=info(Path(__file__)),
        C1_scope_pass=False,restart_eligible=False,production_recovery_allowed=False,
        periodic_steady_state_evaluated=False,full_device_mechanism_gate_released=False,table4_eligible=False)
    if not e['collection_complete']:
        decision.update(incomplete_evidence(e,a.execution),rejected_diagnostic=True)
        write(a.output,decision)
        return False
    pre=verified(Path(s['prefix_execution']['path']),s['prefix_execution']['sha256'])
    r=verified(Path(s['prefix_readback']['path']),s['prefix_readback']['sha256'])
    if (not r['scope_pass'] or r['source']['sha256']!=s['prefix_execution']['sha256']
            or e['prefix_readback_sha256']!=s['prefix_readback']['sha256']
            or e['prefix_execution_sha256']!=s['prefix_execution']['sha256']
            or not e['same_sealed_cold_model_without_rebuild'] or e['commands']!=pre['commands']
            or e['simulation_input_overrides']!=['StopTime=10','CaptureErrors=on']
            or e['material_law_changed'] or e['control_program_changed'] or e['simulation_calls']!=1
            or not e['physics_completed'] or e['solver_event']!='ReachedStopTime'
            or e['topology']!=pre['topology'] or e['sealed_component_library']!=s['component_library']
            or e['model_sha256']!=pre['model_sha256'] or e['model_path']!=pre['model_path']
            or e['numerics']['after']!=ref['execution_numerics'] or e['rate_limited']!=ref['rate_limited']
            or e['pump_power_spec']!=pre['pump_power_spec']):
        raise ValueError('Native model, controls or prefix admission not preserved')
    for item in (s['model'],s['component_library']):
        if sha256(Path(item['path']))!=item['sha256']:
            raise ValueError('Changed sealed execution dependency')
    expected_targets=[x for x in ref['retained_public_targets'] if x['block_path']!=d['retired']]
    if e['retained_public_targets']!=expected_targets:
        raise ValueError('Independent cold targets changed outside retired stock')
    check_inventory(d,ref,e['control_volumes'],pre['edits'])
    tl=verified(Path(e['topology']['path']),e['topology']['sha256'])
    check_wiring(d,verified(Path(ref['topologies']['tl_path']),ref['topologies']['tl_sha256']),tl)
    thermal=verified(Path(e['thermal_topology']['path']),e['thermal_topology']['sha256'])
    th0=set(map(frozenset,wire_nets(verified(Path(ref['topologies']['thermal_path']),ref['topologies']['thermal_sha256']))))
    expect=(th0-{frozenset({d['retired']+':H'})})|{frozenset({x['block_path']+':H'}) for x in d['routes']}
    if set(map(frozenset,wire_nets(thermal)))!=expect:
        raise ValueError('Routed model acquired an undeclared heat boundary')
    _,data,plan,init,design,_=load_cycle(REPO/d['reference']['path'],d['reference']['sha256'],
        REPO/d['native_program']['path'],two_cycle=True)
    spec=verified(REPO/d['native_program']['path'],d['native_program']['sha256'])
    old=verified(Path(spec['admitted_C1_readback_path']),spec['admitted_C1_readback_sha256'])
    if not old['C1_observed_scope_pass']:
        raise ValueError('Baseline did not meet original C1 gates')
    if set(e['packets'])!=GROUPS:
        raise ValueError('Full-cycle native evidence is incomplete')
    full={}
    t=None
    for g in sorted(GROUPS):
        rows=observed(a.execution.parent,e['packets'][g])
        for k,x in rows.items():
            if t is None:
                t=x['time_s']
                if len(t)!=FULL_TICKS+1 or not np.allclose(t,np.arange(FULL_TICKS+1)*DT,rtol=0,atol=8*np.spacing(10.)):
                    raise ValueError('No complete common 1 ms native clock')
            if k in full or not np.array_equal(t,x['time_s']):
                raise ValueError('Overlapping or asynchronous evidence groups')
            full[k]=x
        data['native' if g=='storage' else g]=rows
    data.update(time=t,contract=e['control_volumes'],tl=tl,thermal=thermal,
                boundary=verified(Path(e['boundary']['path']),e['boundary']['sha256']))
    # The exact wired HEX faces retain the SMA property table; only those two paths are new.
    for r in d['routes']:
        data['assignment'][r['block_path']]=data['assignment'][r['pipe_temperature_proxy_path']]
    parity=prefix_parity(observed(None,pre['packet']),full)
    common,columns=evaluate_cycle(e,data,plan,init,design,wire_nets(tl,**LIQUID_WIRE),
        cold_start=True,routed=d,expected_hex_routes=old['C1_transient_EQ9_EQ10']['channels'])
    left,right=d['pressure_design']['original_pressure_box_Pa']
    new=[]
    for x in d['routes']:
        table=data['tables'][data['assignment'][x['block_path']]]
        get=lambda p,k,u: read_trace(data['native'],p,k,u,t)
        rec,(_,_,P),linked=read_stock(t,x,table,get)
        new.append(dict(rec,external_CV_ports=linked,original_pressure_box_pass=bool(P.min()>=left and P.max()<=right)))
    retained_chambers=set(e['control_volumes']['endpoint_chamber_paths'])-{x['block_path'] for x in d['routes']}
    trace=lambda p,k,u: read_trace(full,p,k,u,t)
    extra=dict(routed_wall_law_and_pressure=all(r['law_pass'] and r['linked_port_pass'] and
               r['volume_positive'] and r['original_pressure_box_pass'] for r in new),
        existing_SMA_chamber_pressure=all(np.min(trace(p,'p_I','Pa'))>=left and
                                        np.max(trace(p,'p_I','Pa'))<=right for p in retained_chambers))
    mech=common['check_results']|extra
    mech_ok=all(mech.values())
    scope=mech_ok and common['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'] and parity['bitwise_entire_prefix']
    comparison={k:dict(common_original=old['C1_transient_EQ9_EQ10'][k],routed=common['transient_EQ9_EQ10'][k])
                for k in ('Eq9_fixed_downstream_port_lift_K','Eq10_measured_pipe_flow_declared_cp_W',
                          'Eq10_diagnostic_W_per_g','all_cycle_CHEX_sensor_W')}
    csv=a.output.with_name('cycle_signals.csv')
    write_cycle_signals(csv,data,columns)
    decision.update(completed_10_s=True,original_full_cycle_gates_evaluated=True,checks=mech,
        failed_mechanism_checks=[k for k,x in mech.items() if not x],
        measured_original_mechanism_and_routed_stock_gates_pass=mech_ok,
        original_diagnostic_capacity_conditions_met=common['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
        C1_scope_pass=scope,rejected_diagnostic=not scope,prefix_reproducibility=parity,
        cycle_review=common,round_cold_transient_comparison=comparison,routed_stocks=new,
        heat_inventory_by_stage=partition_heat(t,data,d),cycle_signals=info(csv),
        independent_steady_window_verified=False,physically_closed_electrical_COP_not_calculated=True)
    write(a.output,decision)
    return scope


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('registration','execution','output'):
        p.add_argument('--'+k,type=Path,required=True)
    for k in ('registration','execution'):
        p.add_argument('--'+k+'-sha256',required=True)
    a=p.parse_args()
    ok=main(a)
    print(f'FINAL_JSON={a.output} SHA256={sha256(a.output)} C1_SCOPE_PASS={ok}')
    raise SystemExit(0 if ok else 1)
