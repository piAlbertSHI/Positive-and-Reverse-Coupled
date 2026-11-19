"""Read back an exhausted HHEX waveform budget without promoting its traces."""
import argparse
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEHHEXColdWave import accept_witness
from Review_HeatDriveECC_SEPrechargedRestoreProbe import REPO, checked_slice
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import info, sha256


def balance(t, temperature, heat, capacity, edges):
    dt = np.diff(t)
    energy = dt[:, None] * heat[1:]
    delta = capacity * np.diff(temperature) + dt*heat[1:].sum(axis=1)
    phase = []
    for a, b in zip(edges, edges[1:]):
        values = delta[a:b]
        k = a + int(np.argmax(abs(values)))
        phase.append(dict(window_s=[float(t[a]), float(t[b])],
                          net_residual_J=float(values.sum()),
                          absolute_residual_J=float(abs(values).sum()),
                          largest_step_at_s=float(t[k+1]),
                          exchange_J_by_SMA_SE_ambient=energy[a:b].sum(axis=0).tolist()))
    return delta, dict(net_residual_J=float(delta.sum()),
                       max_absolute_step_residual_J=float(abs(delta).max()),
                       max_absolute_prefix_residual_J=float(abs(np.cumsum(delta)).max()),
                       absolute_step_residual_sum_J=float(abs(delta).sum()),
                       phases=phase)


def reference_columns(reference, hhex):
    def packet(group):
        r = reference['packets'][group]
        path = Path(r['path'])
        if sha256(path) != r['sha256']:
            raise ValueError('Changed frozen reference ' + group)
        return load(path)

    native, sources = packet('storage'), packet('sources')
    parent = hhex.rsplit('/', 1)[0]
    rows = (native[hhex, 'T'], native[parent+'/SMAHotPipe', 'Q_H'],
            native[parent+'/HotPipe', 'Q_H'], sources[parent+'/AmbientTempSource', 'Q'])
    scale = {'K': 1., 'W': 1., 'kW': 1000., 'kg*m^2/s^3': 1.}
    for i, row in enumerate(rows):
        if row['values'].shape[1] != 1 or (row['unit'] == 'K') != (i == 0):
            raise ValueError('Changed HHEX temperature or heat column')
        checked_slice(row['time_s'][:10001], 0, 10000)
    temperature, *heat = [r['values'][:10001, 0]*scale[r['unit']] for r in rows]
    return temperature, np.column_stack(heat)


def run(a):
    e = verified(a.execution, a.execution_sha256)
    reg = verified(a.registration, e['registration_sha256'])
    wave = e['hhex_wave']
    if (e['schema'] != 'ecc_se_hhex_wave_c1_execution_v1'
            or reg['schema'] != 'ecc_se_hhex_wave_c1_registration_v1'
            or not e['physical_simulation_completed'] or e['collection_complete']
            or not wave['full_cycle_executed'] or wave['converged_and_retained'] or 'packets' in wave
            or e['used_complete_operating_point'] or e['used_C200_or_C2_terminal_state']
            or e['production_recovery_allowed'] or reg['checkpoint_allowed']
            or e['window_s'] != [0, 10] or len(wave['trials']) != reg['max_trials']
            or sha256(Path(e['model_path'])) != e['model_sha256']
            or sha256(REPO/'heatdrive_ecc_coupled_se21.slx') != e['protected_model_sha256']):
        raise ValueError('Require the exhausted complete-duration interface-only experiment')
    for name, key in (('Run_HeatDriveECC_SEPrechargedRestoreProbe.m', 'producer_sha256'),
                      ('Run_HeatDriveECC_SEHHEXColdWave.m', 'hhex_helper_sha256'),
                      ('Capture_HeatDriveECC_SECyclePackets.m', 'collector_sha256')):
        check_producer(name, e['execution_commit'], e[key])

    initial = verified(REPO/reg['cold_reference_relative_path'], reg['cold_reference_sha256'])
    ref_path = REPO/initial['reference_execution_relative_path']
    ref = verified(ref_path, e['reference_execution_sha256'])
    ref_spec = verified(REPO/initial['reference_contract_relative_path'], ref['contract_sha256'])
    c1_path = REPO/reg['timed_C1_comparator_relative_path']
    c1 = verified(c1_path, reg['timed_C1_comparator_sha256'])
    fixture = verified(Path(reg['fixture_execution_path']), reg['fixture_execution_sha256'])
    contract = verified(Path(reg['fixture_contract_path']), fixture['contract_sha256'])
    capacity, fidelity = contract['capacity_J_K'], contract['software_fidelity']
    guess = wave['waveform_initialization']
    hhex = wave['topology_change']['removed_stock']
    if (ref['model_sha256'] != e['model_sha256']
            or ref_spec['admitted_C1_execution_sha256'] != reg['timed_C1_comparator_sha256']
            or c1['window_s'] != e['window_s'] or not c1['collection_complete']
            or guess['reference_observation'] != ref['packets']['storage']
            or guess['temperature_path'] != hhex or guess['loaded_operating_point']
            or capacity != wave['single_external_storage_J_K']
            or wave['numerical_preconditioner_W_K'] != contract['conductance_W_K'][2]):
        raise ValueError('Changed reference clock, model, or external inventory')
    edges = [0, *reg['phase_end_ticks']]
    t = np.arange(10001)*.001
    t_original, q_original = reference_columns(ref, hhex)
    _, native = balance(t, t_original, q_original, capacity, edges)
    if abs(native['net_residual_J']) > fidelity['closure_J']:
        raise ValueError('The native positive control does not close with the same readback')

    previous_heat = q_original
    records = []
    for k, r in enumerate(wave['trials'], 1):
        w = r['interface_trace']
        path = Path(w['path'])
        accept_witness(path, w['sha256'], a.execution.parent/f'trial_{k}')
        x = loadmat(path, simplify_cells=True, variable_names=['t', 'T', 'Q', 'src', 'delta', 'tv'])
        checked_slice(x['t'], 0, 10000)
        if (r['trial'] != k or not r['complete'] or r['stop_event'] != 'ReachedStopTime'
                or x['T'].shape != (len(t), 2) or x['Q'].shape != (len(t), 3)
                or x['src'].shape != (len(t), 2) or x['tv'].shape != t.shape
                or not all(np.isfinite(v).all() for n, v in x.items() if not n.startswith('__'))
                or x['tv'][0] != wave['cold_T0_K']
                or (k == 1 and not np.array_equal(x['tv'], t_original))):
            raise ValueError('Incomplete numerical trace or unexpected scalar trial input')
        delta, item = balance(x['t'], x['T'][:, 1], x['Q'], capacity, edges)
        np.testing.assert_allclose(delta, x['delta'], rtol=0, atol=2e-15)
        np.testing.assert_allclose([p['net_residual_J'] for p in item['phases']],
                                   r['BE_phase_residual_J'], rtol=0, atol=1e-12)
        p_error = float(abs(np.column_stack((x['Q'][:, 0], x['Q'][:, 1:].sum(axis=1)))-x['src']).max())
        t_error = float(abs(x['T']-x['tv'][:, None]).max())
        checks = dict(two_same_tick_port_signs=p_error <= 1e-8,
                      applied_temperature=t_error <= fidelity['temperature_K'],
                      step_first_law=item['max_absolute_step_residual_J'] <= fidelity['closure_J'],
                      whole_window_first_law=abs(item['net_residual_J']) <= fidelity['closure_J'])
        if all(checks.values()) or r['energy_converged']:
            raise ValueError('Independent readback does not support waveform rejection')
        difference = np.diff(t)[:, None]*(x['Q'][1:]-previous_heat[1:])
        for p, lo, hi in zip(item['phases'], edges, edges[1:]):
            p['heat_change_J_by_SMA_SE_ambient'] = difference[lo:hi].sum(axis=0).tolist()
            p['absolute_heat_change_J_by_SMA_SE_ambient'] = abs(difference[lo:hi]).sum(axis=0).tolist()
        previous_heat = x['Q']
        records.append(dict(trial=k, interface_trace=w, balance=item, gate_results=checks,
                            peak_same_tick_power_error_W=p_error, peak_temperature_application_error_K=t_error,
                            sim_wall_s=r['sim_wall_s'], integration_s=r['execution_s']))

    spent = sum(r['sim_wall_s'] for r in records)
    output = dict(schema='ecc_se_hhex_wave_c1_rejection_readback_v1',
                  producer=info(Path(__file__)), execution=info(a.execution, a.execution_sha256),
                  reference=info(ref_path, e['reference_execution_sha256']), reference_native_balance=native,
                  window_s=e['window_s'], sample_count=len(t), first_law_gate_J=fidelity['closure_J'],
                  trials=records, physical_clock_completed=True, waveform_admitted=False,
                  flow_pressure_phase_gates_evaluated=False, periodic_verified=False,
                  OP_saved=False, production_recovery_allowed=False, table4_eligible=False,
                  timing=dict(reference_C1=info(c1_path, reg['timed_C1_comparator_sha256']),
                              reference_C1_sim_wall_s=c1['sim_wall_s'], all_trial_sim_wall_s=spent,
                              total_trial_to_native_C1_time_ratio=spent/c1['sim_wall_s'],
                              admitted_workflow_speedup_established=False))
    write(a.output, output)
    print(f'FINAL_JSON={a.output.resolve()} SHA256={sha256(a.output)} WAVEFORM_ADMITTED=0')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execution', type=Path, required=True)
    p.add_argument('--execution-sha256', required=True)
    p.add_argument('--registration', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    run(p.parse_args())
