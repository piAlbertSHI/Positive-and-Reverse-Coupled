"""Recover a stage-resolved hydraulic envelope from the existing C141-C150 evidence."""
import argparse
import csv
import math
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import window_indices
from Analyze_HeatDriveECC_SharedEndpointWarmup import matlab_metadata
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import ROOT, verified


COLLECTION = Path('<local-path>')
COLLECTION_SHA = '6F980AEDE59B2555C80DAC97C71AEC8226D9C5C42CFCEB6498BAAF1149BC3038'
WINDOW = ROOT/'outputs_storage_audit/shared_endpoint_C141_C150_20261117/shared_ten_cycle_review.json'
WINDOW_SHA = '0CE00DF17CA31E1E370CF9F4BBD2C0BB7C230828C0A0462DFD8F873C0DB84A4A'
WORK_FIELDS = ('volumetric_delivery_signed_m3', 'volume_throughput_m3', 'hydraulic_work_signed_J',
    'hydraulic_work_positive_J', 'hydraulic_work_negative_J', 'native_source_thermal_energy_J')


def integrals(t, pa, pb, q, native):
    if not np.isfinite([t, pa, pb, q, native]).all() or not np.all(np.diff(t) > 0.):
        raise ValueError('Invalid actual hydraulic observations')
    dt = np.diff(t); q = q[1:]; w = (pb[1:]-pa[1:])*q
    powers = (q, abs(q), w, np.maximum(w, 0.), np.minimum(w, 0.), native[1:])
    return dict(zip(WORK_FIELDS, (float(np.dot(dt, x)) for x in powers)))


def thermally_signed_source_terms(gate, src, t):
    roles = {}
    for row in gate['thermal_balance']['source_terms']:
        if not row['role'].startswith('external_'): continue
        path = row['block_path']; trace = src[path, 'Q']
        power = row['sign']*convert(on_grid(trace, t)[:, 0], trace['unit'], 'W')
        net = float(np.diff(t)@power[1:]); positive = float(np.diff(t)@np.maximum(power[1:], 0.))
        np.testing.assert_allclose(net, row['BE_net_input_J'], atol=1e-8, rtol=1e-13)
        roles[path] = dict(role=row['role'], heat_into_model_J=net, positive_heat_into_model_J=positive)
    if len(roles) != 4: raise ValueError('Incomplete separation of thermal sources')
    return roles


def analyze(output):
    collection = verified(COLLECTION, COLLECTION_SHA); first = verified(WINDOW, WINDOW_SHA)
    if (not collection['execution_complete'] or first['window_s'] != collection['window_s']
            or collection['window_s'] != [1400, 1500]
            or first['collection_sha256'] != COLLECTION_SHA or not first['all_five_packet_diagnostic_subsets_pass']
            or first['complete_hidden_state_periodicity_verified']):
        raise ValueError('Need the known complete diagnostic window, not a production steady state')
    context_path = Path(collection['context_path'])
    if sha256(context_path) != collection['context_sha256']: raise ValueError('Changed native context')
    c = matlab_metadata(loadmat(context_path, simplify_cells=True))
    contract = c['contract']; model = contract['storage_paths'][0].split('/')[0]
    durations = np.asarray(c['options']['schedule']['stage_durations_s'])
    if not np.array_equal(durations, (3.5, 1.5, 3.5, 1.5)): raise ValueError('Wrong timing contract')
    names = ('SMA Pressure Source (TL)', 'SE_Stage2_PistonPressureSource', 'SE_Stage4_PistonPressureSource')
    probes = contract['pump_pressure_contract']['probes']
    all_rows, sources, dependencies = [], {}, []
    for index, receipt in enumerate(collection['completed_packets']):
        a, b = receipt['window_s']
        if (a, b) != (1400+20*index, 1420+20*index): raise ValueError('Packet gap or overlap')
        gate = verified(Path(receipt['review_path']), receipt['review_sha256'])
        execute = verified(Path(receipt['manifest_path']), receipt['manifest_sha256'])
        raw = Path(execute['observation_path']); digest = execute['observation_sha256']
        if (not all(gate['checks'].values()) or gate['thresholds_changed']
                or not gate['diagnostic_continuation_subset_pass'] or sha256(raw) != digest
                or gate['input_sha256'].get(str(raw.resolve())) != digest):
            raise ValueError('Ineligible or changed original pressure/volume evidence')
        data = loadmat(raw, simplify_cells=True, variable_names=['workspace_packet', 'source_packet'])
        ws, src = (unpack(data[k]) for k in ('workspace_packet', 'source_packet'))
        t = np.arange(round(a*1000), round(b*1000)+1)*.001
        for key, row in thermally_signed_source_terms(gate, src, t).items(): sources.setdefault(key, []).append(row)
        for name in names:
            path = model+'/'+name
            faces = {p['source_port_name']:p for p in probes if p['source_block'] == name}
            if set(faces) != {'A', 'B'}: raise ValueError('Incomplete absolute pump-face coverage')
            pressure = [convert(on_grid(ws[model, p['workspace_variable']], t)[:, 0], p['unit'], 'Pa')
                for p in (faces['A'], faces['B'])]
            volume, native = (src[path, field] for field in ('q_A', 'power'))
            if volume['unit'] != 'm^3/s': raise ValueError('Unexpected delivery units')
            q = on_grid(volume, t)[:, 0]; native = convert(on_grid(native, t)[:, 0], native['unit'], 'W')
            by_stage = []
            for first_cycle_s in (a, a+10):
                edges = first_cycle_s+np.r_[0., np.cumsum(durations)]
                for stage, (start, stop) in enumerate(zip(edges[:-1], edges[1:]), 1):
                    lo, hi = window_indices(t, start, stop); sl = slice(lo, hi+1)
                    row = integrals(t[sl], pressure[0][sl], pressure[1][sl], q[sl], native[sl])
                    by_stage.append(dict(cycle=int(first_cycle_s/10)+1, stage=stage, start_s=float(start), stop_s=float(stop),
                        source=name, min_absolute_Pa=float(min(pressure[0][sl].min(), pressure[1][sl].min())),
                        max_absolute_Pa=float(max(pressure[0][sl].max(), pressure[1][sl].max())), **row))
            original, = (row for row in gate['engineering_pumps'] if row['source_path'] == path)
            for key in ('hydraulic_work_signed_J', 'hydraulic_work_positive_J', 'native_source_thermal_energy_J'):
                np.testing.assert_allclose(math.fsum(row[key] for row in by_stage), original[key], atol=1e-8, rtol=1e-13)
            all_rows.extend(by_stage)
        dependencies.append(dict(path=str(raw), sha256=digest, manifest_sha256=receipt['manifest_sha256'],
            original_packet_gate_sha256=receipt['review_sha256']))
    if len(all_rows) != 120 or len(dependencies) != 5 or any(len(items) != 5 for items in sources.values()):
        raise ValueError('Incomplete three-route, ten-cycle observation window')
    means = {name: {k+'_per_cycle':math.fsum(r[k] for r in all_rows if r['source'] == name)/10. for k in WORK_FIELDS} for name in names}
    heat = {key:dict(role=items[0]['role'], **{k.replace('_J', '_W'):math.fsum(row[k] for row in items)/100.
        for k in ('heat_into_model_J','positive_heat_into_model_J')}) for key, items in sources.items()}
    hot, = (v for k, v in heat.items() if k.endswith('/SHEX/AmbientTempSource'))
    reaction, = (v for k, v in heat.items() if k.endswith('/CHEXFixedReservoirTemperatureSource'))
    load, = (v for v in heat.values() if v['role'] == 'external_controlled_load')
    positive_work_W = math.fsum(v['hydraulic_work_positive_J_per_cycle'] for v in means.values())/10.
    q10 = first['metrics']['eq10_W']['mean']; q_cold = reaction['heat_into_model_W']+load['heat_into_model_W']
    output.mkdir(parents=True)
    stage = output/'hydraulic_work_by_cycle_and_stage.csv'
    with stage.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(all_rows[0]));writer.writeheader();writer.writerows(all_rows)
    report = dict(schema='heatdrive_ecc_shared_hydraulic_window_v1', window_s=[1400,1500], cycles=[141,150],
        collection_sha256=COLLECTION_SHA, original_public_window_sha256=WINDOW_SHA, context_sha256=collection['context_sha256'],
        raw_dependencies=dependencies, review_source_sha256=sha256(Path(__file__)),
        pump_convention='Native q_A into A; hydraulic rate (p_B-p_A)*q_A; original right-endpoint 1ms weights; not electrical power',
        pump_mean_per_cycle=means, total_positive_hydraulic_W=positive_work_W,
        SMA_positive_hydraulic_fraction=means[names[0]]['hydraulic_work_positive_J_per_cycle']/10./positive_work_W,
        thermal_sources=heat, common_window_Eq10_W=q10, cold_external_heat_input_W=q_cold,
        positive_SHEX_input_W=hot['positive_heat_into_model_W'], diagnostic_Eq10_to_positive_SHEX_ratio=q10/hot['positive_heat_into_model_W'],
        diagnostic_hydraulic_to_external_cold_heat_ratio=positive_work_W/q_cold,
        equipment_efficiency_or_electrical_COP_known=False, complete_thermal_mechanical_device_COP_known=False,
        prescribed_zero_controlled_load_is_not_zero_external_cold_heat=True, complete_hidden_state_periodicity_verified=False,
        outer_solve_eligible=False, strict_Table4_eligible=False, simulation_executed=False, output_csv_sha256=sha256(stage))
    write(output/'shared_hydraulic_window.json', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    r = analyze(parser.parse_args().output)
    print({k:r[k] for k in ('total_positive_hydraulic_W','SMA_positive_hydraulic_fraction', 'cold_external_heat_input_W',
          'common_window_Eq10_W','positive_SHEX_input_W','diagnostic_Eq10_to_positive_SHEX_ratio')})
