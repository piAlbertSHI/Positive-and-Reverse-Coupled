"""Attribute measured wall-friction work and volume delivery, not invented valve losses."""
import argparse
from collections import defaultdict
import csv
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import window_indices
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import resolve_domains
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid
from Review_HeatDriveECC_SharedHydraulicWindow import COLLECTION, COLLECTION_SHA, ROOT, verified
from Run_HeatDriveECC_MechanicalMatrix import write


HYDRAULIC = ROOT/'outputs_storage_audit/caloric_spatial_20261118/native_C150_hydraulic_boundary/shared_hydraulic_window.json'
HYDRAULIC_SHA = 'EA8B4F5515B939F70F4B6E2602060943C590CC5B4AE657E9CC49FF50C5E76102'
COMMON_C2 = Path('<local-path>')
COMMON_C2_SHA = '8397468C165A9B1BF74AC9AC3F4787CE12CF029605FF103B705D8F18C3439051'
PHASE_ENDS = np.array([0., 3.5, 5., 8.5, 10.])


def scalar(group, key, clock, unit):
    record = group[key]; data = on_grid(record, clock)
    if data.shape != (len(clock), 1): raise ValueError('Not a scalar on the original measurement clock')
    return data[:, 0] if record['unit'] == unit else convert(data[:, 0], record['unit'], unit)


def friction_work_rate(dp_a, dp_b, q_a, q_b):
    # Both pressure loss and fluid flow are oriented from each port into its pipe.
    return dp_a*q_a+dp_b*q_b


def rounded_abs_face_error(pipe_p, loss, observed):
    return float(abs(pipe_p+loss-observed).max())


def load_common():
    r = verified(COMMON_C2/'common_expansion_execution.json', COMMON_C2_SHA)
    if not r['execution_complete'] or r['stop_time_s'] != 20 or r['production_recovery_allowed']:
        raise ValueError('Not the measured single-compensator cold C2')
    packet = r['CV_packet']; deps = {}
    def checked_path(k):
        path = Path(packet[k+'_file']); digest = packet[k+'_sha256']
        if path.parent.resolve() != COMMON_C2.resolve() or sha256(path) != digest: raise ValueError('Changed C2 dependency')
        deps[str(path)] = digest
        return path
    c = verified(COMMON_C2/'CV_contract.json', packet['contract_file_sha256']['contract'])
    tl = verified(COMMON_C2/'CV_tl_topology.json', packet['contract_file_sha256']['tl_topology'])
    c['tl_topology'] = tl
    options = matlab_metadata(loadmat(checked_path('options'), simplify_cells=True))['options']
    data = tuple(unpack(loadmat(checked_path(k), simplify_cells=True, variable_names=['packet'])['packet'])
        for k in ('native', 'workspace', 'source'))
    return c, options, data, deps


def sample_window(c, options, streams, start, stop, scenario):
    n, w, s = streams; topo = c['tl_topology']
    domains, count = resolve_domains(topo)
    if count != 2 or not np.array_equal(options['schedule']['stage_end_s'], PHASE_ENDS[1:]):
        raise ValueError('Wrong fluid domains or phase clock')
    model = c['storage_paths'][0].split('/')[0]; name = model+'/SMA Pressure Source (TL)'
    groups = {'SMA': domains[name], 'SE': domains[model+'/SE_Stage2_PistonPressureSource']}
    if groups['SE'] == groups['SMA']: raise ValueError('Merged fluid domains')
    t = np.arange(round(start*1000), round(stop*1000)+1)*.001
    def values(data, path, key, unit): return scalar(data, (path, key), t, unit)
    loss = defaultdict(lambda: np.zeros_like(t)); specific = {}; face_errors = {}
    paths = {b['block_path'] for b in c['storage_blocks'] if b['mask_type'] == 'Pipe (TL)'}
    if len(paths) != 46: raise ValueError('This route decomposition requires the shared 46-pipe layout')
    for path in sorted(paths):
        medium, = (key for key, value in groups.items() if domains[path] == value)
        role = medium+'_bed' if path.startswith(model+'/'+medium+'/') else medium+'_exchanger'
        props = [values(n, path, key, units) for key, units in (('pressure_loss_A','Pa'), ('pressure_loss_B','Pa'),
            ('q_A','m^3/s'), ('q_B','m^3/s'))]
        work = friction_work_rate(*props)
        loss[role] += work
        specific[path] = work
    for p in c['hex_port_probes']:
        label = p['workspace_variable']
        if not label.endswith('_P_Pa'): continue
        path, face = p['block_path'], p['port_name']
        p_i = values(n, path, 'p_I','Pa'); dp = values(n, path, 'pressure_loss_'+face,'Pa')
        actual = on_grid(w[model,label], t)[:,0]
        face_errors[label] = rounded_abs_face_error(p_i, dp, actual)
    if len(face_errors) != 8: raise ValueError('Missing measured exchanger pressure faces')
    pump = {}
    for label, suffix in (('SMA', 'SMA Pressure Source (TL)'), ('SE2','SE_Stage2_PistonPressureSource'),
            ('SE4','SE_Stage4_PistonPressureSource')):
        path = model+'/'+suffix
        ports = {x['source_port_name']: x for x in c['pump_pressure_contract']['probes'] if x['source_block'] == suffix}
        if set(ports) != {'A','B'}: raise ValueError('Missing native pump pressure face')
        a,b = [convert(on_grid(w[model,p['workspace_variable']],t)[:,0],p['unit'],'Pa') for p in (ports['A'],ports['B'])]
        qa,qb = [values(s,path,'q_'+f,'m^3/s') for f in ('A','B')]
        ma,mb = [values(s,path,'mdot_'+f,'kg/s') for f in ('A','B')]
        rb = values(s,path,'rho_B','kg/m^3')
        if max(abs(ma+mb).max(), abs(qb*rb-mb).max()) > 1e-15:
            raise ValueError('Original pump mass/port density identity failed')
        pump[label] = dict(work=(b-a)*qa,qA=qa,qB=qb,mdotB=mb)
    stages, strokes, components = [], [], []
    for cy in range(int(start/10),int(stop/10)):
        phase_rows = []
        for stage,(left,right) in enumerate(zip(cy*10+PHASE_ENDS[:-1],cy*10+PHASE_ENDS[1:]),1):
            lo,hi=window_indices(t,left,right)
            def energy(rate): return float(np.diff(t[lo:hi+1])@rate[lo+1:hi+1])
            div = {k:energy(v) for k,v in loss.items()}
            pp = {k:energy(p['work']) for k,p in pump.items()}
            stages.append(dict(scenario=scenario,cycle=cy+1,stage=stage,start_s=float(left),stop_s=float(right),
                **{k+'_pipe_friction_J':v for k,v in div.items()}, **{k+'_pump_work_J':v for k,v in pp.items()},
                SMA_unallocated_J=pp['SMA']-div['SMA_bed']-div['SMA_exchanger'],
                SE_unallocated_J=pp['SE2']+pp['SE4']-div['SE_bed']-div['SE_exchanger']))
            phase_rows.append({k:dict(B_volume_m3=energy(p['qB']), A_opposite_volume_m3=-energy(p['qA']),
                mass_kg=energy(p['mdotB'])) for k,p in pump.items() if k!='SMA'})
        for name,active in [('SE2',2),('SE4',4)]:
            current = phase_rows[active-1][name]
            total = {key:sum(row[name][key] for row in phase_rows) for key in current}
            strokes.append(dict(scenario=scenario,cycle=cy+1,route=name,designated_stage=active,
                active_B_volume_m3=current['B_volume_m3'], whole_B_volume_m3=total['B_volume_m3'],
                active_A_incoming_volume_m3=current['A_opposite_volume_m3'], whole_A_incoming_volume_m3=total['A_opposite_volume_m3'],
                outside_active_B_volume_m3=total['B_volume_m3']-current['B_volume_m3'],
                active_mass_kg=current['mass_kg'], whole_mass_kg=total['mass_kg'],
                outside_active_mass_kg=total['mass_kg']-current['mass_kg']))
    for path, rate in specific.items():
        components.append(dict(scenario=scenario,path=path,mean_wall_friction_W=float(np.diff(t)@rate[1:]/(stop-start))))
    return stages, strokes, components, face_errors


def export_csv(path, rows):
    with path.open('x', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def run(output):
    source = verified(COLLECTION, COLLECTION_SHA); hydro = verified(HYDRAULIC, HYDRAULIC_SHA)
    context = Path(source['context_path'])
    if sha256(context) != source['context_sha256'] or not source['execution_complete']:
        raise ValueError('Changed shared-bed context')
    con = matlab_metadata(loadmat(context,simplify_cells=True))
    stages,strokes,pipes,errors,dependencies = [],[],[],{},{}
    def add(contract,options,raw,a,b,scope):
        rows,shots,parts,errs = sample_window(contract,options,raw,a,b,scope)
        stages.extend(rows);strokes.extend(shots);pipes.extend(parts)
        for key,value in errs.items(): errors.setdefault(scope,{}).setdefault(key,[]).append(value)
    for ix, patch in enumerate(source['completed_packets']):
        a,b = patch['window_s']
        if (a,b) != (1400+20*ix,1420+20*ix): raise ValueError('Not all ten actual cycles')
        gate = verified(Path(patch['review_path']),patch['review_sha256'])
        manifest = verified(Path(patch['manifest_path']),patch['manifest_sha256'])
        path = Path(manifest['observation_path']); key = manifest['observation_sha256']
        if not gate['diagnostic_continuation_subset_pass'] or sha256(path) != key: raise ValueError('Changed or rejected native packet')
        dependencies[str(path)] = key
        fields = ['native_packet','workspace_packet','source_packet']; data=loadmat(path,simplify_cells=True,variable_names=fields)
        add(con['contract'],con['options'],tuple(unpack(data[k]) for k in fields),a,b,'shared_C141_C150')
        del data
    c,o,raw,deps=load_common();dependencies.update(deps)
    add(c,o,raw,0,20,'single_compensator_cold_C2')
    summary={}
    for scope, seconds in (('shared_C141_C150',100.),('single_compensator_cold_C2',20.)):
        rows=[r for r in stages if r['scenario']==scope]
        means={key.removesuffix('_J')+'_W':sum(r[key] for r in rows)/seconds for key in rows[0] if key.endswith('_J')}
        errors_abs=max(max(x) for x in errors[scope].values())
        summary[scope]=dict(window_seconds=seconds,mean_pump_and_wall_friction=means,
            SMA_bed_fraction_of_signed_work=means['SMA_bed_pipe_friction_W']/means['SMA_pump_work_W'],
            exchanger_reconstructed_pressure_vs_actual_max_Pa=errors_abs)
    existing = hydro['pump_mean_per_cycle']['SMA Pressure Source (TL)']['hydraulic_work_signed_J_per_cycle']/10.
    np.testing.assert_allclose(summary['shared_C141_C150']['mean_pump_and_wall_friction']['SMA_pump_work_W'],existing,atol=1e-10,rtol=0)
    output.mkdir(parents=True)
    for name, data in [('route_work_by_cycle_stage.csv',stages),('SE_mass_and_volume_by_stroke.csv',strokes),('pipe_wall_friction_by_packet.csv',pipes)]:
        export_csv(output/name,data)
    report=dict(schema='heatdrive_ecc_measured_route_loss_v1',summary=summary,raw_dependencies=dependencies,
        C150_collection_sha256=COLLECTION_SHA, C2_execution_sha256=COMMON_C2_SHA, previous_hydraulic_sha256=HYDRAULIC_SHA,
        observed_right_endpoint_rule='use signed native pipe pressure_loss_A/B multiplied by actual port q_A/B',
        nonpipe_residual_is_not_all_valve_loss=True, equal_face_delivery_is_not_inferred_piston_displacement=True,
        raw_data_duplicated=False, physical_simulation_executed=False, engineering_or_Table4_released=False,
        tables={p.name:sha256(p) for p in sorted(output.glob('*.csv'))},source_sha256=sha256(Path(__file__)))
    write(output/'route_loss_review.json',report)
    print(summary)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    run(parser.parse_args().output)
