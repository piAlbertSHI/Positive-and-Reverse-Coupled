"""Independent readback of the mapped thermal reference, not hydraulic gates."""
import argparse
import ast
import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Run_HeatDriveECC_CurrentCaloric import reconstruct


def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def default_helper_compatible(old,current):
    a,b=ast.parse(old),ast.parse(current)
    for root in (a,b):
        for node in ast.walk(root):
            if isinstance(node,ast.FunctionDef) and node.name=='unpack':
                if node.args.kwonlyargs:
                    if [q.arg for q in node.args.kwonlyargs]!=['check_phase'] or ast.literal_eval(node.args.kw_defaults[0]) is not True:return False
                    node.args.kwonlyargs=[];node.args.kw_defaults=[]
                    for statement in node.body:
                        if isinstance(statement,ast.If) and isinstance(statement.test,ast.BoolOp) and isinstance(statement.test.op,ast.And):
                            if isinstance(statement.test.values[0],ast.Name) and statement.test.values[0].id=='check_phase':statement.test=statement.test.values[1]
    return ast.dump(a,include_attributes=False)==ast.dump(b,include_attributes=False)


def packet(root):
    e=read(root/'current_caloric_execution.json')
    if (not e['collection_complete'] or e['complete_state_imported'] or e['checkpoint_saved']
            or e['production_recovery_allowed'] or e['Table4_reproduction_claim']):raise ValueError('Wrong thermal trial authority')
    project=Path(__file__).resolve().parents[2]
    for name,digest in e['source_sha256'].items():
        blob=subprocess.check_output(['git','-C',str(project),'show',e['execution_commit']+':gx101r1_R69_remote/verification/'+name])
        if hashlib.sha256(blob).hexdigest().upper()!=digest:raise ValueError('Unbound thermal execution source')
        if name=='Reference_HeatDriveECC_CurrentCaloric.py' and sha256(Path(__file__).with_name(name))!=digest:
            if not default_helper_compatible(blob.decode('utf-8'),Path(__file__).with_name(name).read_text(encoding='utf-8')):raise ValueError('Changed historical thermal reader semantics')
    c=e['network_contract']
    if sha256(Path(e['contract_path']))!=e['contract_sha256']:raise ValueError('Changed current source contract')
    for path,digest in c['input_sha256'].items():
        if sha256(Path(path))!=digest:raise ValueError('Changed physical/cold source')
    raw=root/e['raw']['file']
    if raw.resolve().parent!=root.resolve() or sha256(raw)!=e['raw']['sha256']:raise ValueError('Raw changed or escaped')
    m=reconstruct(c)
    with np.load(raw,allow_pickle=False) as f:t=f['time_s'].copy();y=f['diagnostic_coordinates_NOT_OP'].copy();stage=f['completed_stage'].copy()
    if (y.shape!=(len(t),m.size) or stage.shape!=t.shape or np.any(np.diff(t)<=0)
            or not np.isfinite(y).all() or t[0]!=0 or t[-1]!=10*e['cycles'] or not np.array_equal(y[0],m.initial_state())):raise ValueError('Wrong complete cold clock/state construction')
    if e['coordinate_slices']!={k:[s.start,s.stop] for k,s in m.slices.items()}:raise ValueError('Coordinate interface changed')
    return e,m,t,y,[m.unpack(row) for row in y]


def temperatures(model,p):
    groups=dict(solid_a=p['Ta'],solid_r=p['Tr'],buffer_H=p['buffer_T'],bus_E=p['bus_T'],water_chambers=p['water_chamber_T'])
    return np.array([p['T'][r['reference_group']][r['reference_cell']] if r['reference_group'] in model.components
        else groups[r['reference_group']][r['reference_cell']] for r in model.c['native_storage_mapping']])


def independent_energy(model,y):
    c=model.c;s=model.slices
    pieces=[float(v) for name in (*model.components,'solid_a','solid_r','buffer_H','bus_E','water_chambers') for v in y[s[name]]]
    pieces += [-c['solid_mass_kg'][material]*c['materials'][material]['Delta_h_J_per_kg']*float(v)/model.n
        for material,phase in (('SMA','phase_a'),('SE','phase_r')) for v in y[s[phase]]]
    return math.fsum(pieces)


def compare(first,second):
    a,ma,ta,ya,pa=packet(first);b,mb,tb,yb,pb=packet(second)
    if a['network_contract']!=b['network_contract'] or not np.array_equal(ta,tb):raise ValueError('Need exact common contract and observation clocks')
    dt=max(float(abs(temperatures(ma,p)-temperatures(mb,q)).max()) for p,q in zip(pa,pb))
    phase=max(float(abs(p[k]-q[k]).max()) for p,q in zip(pa,pb) for k in ('xa','xr'))
    return dict(first=str(first),second=str(second),clock_bitwise_equal=True,physical_thermal_reference_contract_equal=True,
        maximum_all_97_temperature_difference_K=dt,maximum_phase_difference=phase,
        existing_caloric_numerical_comparison_temperature_limit_K=.001,existing_caloric_numerical_comparison_phase_limit=1e-4,
        numerical_comparison_pass=dt<.001 and phase<1e-4,
        not_a_native_EOS_or_material_validation=True)


def analyze(root,output,reference=None):
    if output.exists():raise FileExistsError('Never overwrite a thermal review')
    e,m,t,y,p=packet(root);energy=np.array([independent_energy(m,v) for v in y])
    external=np.array([math.fsum(v[m.slices['ledgers']][:3]) for v in y])
    if 'cold_reservoir_heat' in m.slices:external+=y[:,m.slices['cold_reservoir_heat']][:,0]
    residual=energy-energy[0]-external
    phase=np.c_[y[:,m.slices['phase_a']],y[:,m.slices['phase_r']]]
    mass=y[:,m.slices['buffer_mass_change']].sum(axis=1)
    temp=np.array([temperatures(m,row) for row in p]);declared=np.array([r['temperature_target_K'] for r in m.c['native_storage_mapping']])
    drift={};cycles=e['cycles'];last=10*cycles
    windows=[]
    for start in (last-20,last-10):
        indices=np.flatnonzero((t>=start-1e-10)&(t<=start+10+1e-10));ticks=np.rint((t[indices]-start)/.05).astype(int)
        if not np.array_equal(ticks,np.arange(201)):raise ValueError('Missing actually saved last-two-cycle phase grid')
        windows.append(indices)
    delta=temp[windows[1]]-temp[windows[0]];dp=phase[windows[1]]-phase[windows[0]]
    drift=dict(endpoint_temperature_max_K=float(abs(delta[-1]).max()),same_phase_temperature_max_K=float(abs(delta).max()),
        same_phase_temperature_RMS_K=float(np.sqrt(np.mean(delta**2))),endpoint_phase_max=float(abs(dp[-1]).max()),
        same_phase_phase_max=float(abs(dp).max()),buffer_mass_endpoint_max_kg=float(abs(y[windows[1][-1],m.slices['buffer_mass_change']]-y[windows[0][-1],m.slices['buffer_mass_change']]).max()))
    drift['thermal_periodic_subset_pass']=drift['endpoint_temperature_max_K']<=.05 and drift['same_phase_temperature_max_K']<=.05 and drift['same_phase_temperature_RMS_K']<=.01 and drift['same_phase_phase_max']<=1e-4
    checks=dict(all_97_declared_initial_temperatures=float(abs(temp[0]-declared).max())<=1e-10,
        independently_summed_saved_energy=float(abs(residual).max())<=1e-8,independent_saved_SE_mass=float(abs(mass).max())<=1e-15,
        saved_phase_bounds=bool(np.all((phase>=-1e-10)&(phase<=1+1e-10))),all_switches_keep_coordinates=all(r['state_bitwise_unchanged'] for r in e['stage_transitions']),
        online_energy=e['maximum_online_numerical_residuals']['net_energy_residual_J']<=1e-8,
        online_SE_mass=e['maximum_online_numerical_residuals']['SE_mass_residual_kg']<=1e-15)
    metrics=None
    if 'metric_names' in e:
        rows=e['cycle_observations'][-10:];q5=np.sum([r['integrated_metrics_Gauss5'] for r in rows],axis=0);q3=np.sum([r['integrated_metrics_Gauss3'] for r in rows],axis=0);duration=10*len(rows)
        metrics=dict(window_cycles=[rows[0]['cycle'],rows[-1]['cycle']],window_duration_s=duration,
            Eq9_mean_outlet_lift_K=float((q5[0]-q5[1])/duration),Eq10_cp_stream_power_W=float(q5[2]/duration),
            Eq10_SCP_W_g=float(q5[2]/duration/(m.c['solid_mass_kg']['SE']*1000)),caloric_advective_power_W=float(q5[3]/duration),
            CHEX_sensor_power_W=float(q5[4]/duration),positive_source_heat_W=float(q5[5]/duration),
            diagnostic_thermal_COP=float(q5[2]/q5[5]) if q5[5]>0 else None,
            Gauss3_minus_5_average_vector=(q3-q5).tolist() if duration==1 else ((q3-q5)/duration).tolist(),
            metric_names=e['metric_names'],metric_cp_J_kgK=e['metric_cp_J_kgK'],pressure_pump_electrical_work_available=False,
            ten_cycle_window_available=len(rows)==10,steady_performance_qualification=False)
    result=dict(schema='heatdrive_ecc_current_caloric_review_v1',execution_path=str(root/'current_caloric_execution.json'),
        execution_sha256=sha256(root/'current_caloric_execution.json'),analysis_sha256=sha256(Path(__file__)),
        actual_cycles=e['cycles'],actual_time_s=float(t[-1]),independent_saved_observations=len(t),mapped_temperatures=97,
        cold_boundary_mode=m.c.get('cold_boundary_mode','free_thermal_inventory_no_ideal_cold_source'),
        fixed_cold_temperature_range_K=[float(temp[:,next(j for j,r in enumerate(m.c['native_storage_mapping']) if r['reference_group']=='bus_E' and r['reference_cell']==2)].min()),
            float(temp[:,next(j for j,r in enumerate(m.c['native_storage_mapping']) if r['reference_group']=='bus_E' and r['reference_cell']==2)].max())],
        external_cold_reservoir_heat_J=float(y[-1,m.slices['cold_reservoir_heat']][0]) if 'cold_reservoir_heat' in m.slices else None,
        checks=checks,cold_numerical_contract_subset_pass=all(checks.values()),
        independent_saved_energy_residual_max_J=float(abs(residual).max()),independent_saved_mass_residual_max_kg=float(abs(mass).max()),
        all_initial_temperature_difference_max_K=float(abs(temp[0]-declared).max()),drift=drift,diagnostic_metrics=metrics,
        wall_seconds=e['wall_seconds'],raw_bytes=e['raw']['bytes'],numerical_comparison=compare(reference,root) if reference else None,
        all_mechanism_gates_evaluated=False,material_parameters_identified=False,pressure_pump_hardware_qualification=False,
        full_EOS_equivalence=False,production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(output),checks=checks,drift=drift,metrics=metrics,numerical_comparison=result['numerical_comparison'])))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('root','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--reference',type=Path);a=p.parse_args();r=analyze(a.root.resolve(),a.output.resolve(),a.reference.resolve() if a.reference else None)
    if not r['cold_numerical_contract_subset_pass'] or r['numerical_comparison'] is not None and not r['numerical_comparison']['numerical_comparison_pass']:raise SystemExit(1)
