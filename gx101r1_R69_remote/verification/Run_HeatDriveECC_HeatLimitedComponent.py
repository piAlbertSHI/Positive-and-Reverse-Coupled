"""Heat-vs-rate interventions on a sealed observed SE cell, not system tuning."""
import argparse
import csv
import json
from pathlib import Path
import platform
import subprocess
import time
import traceback

import numpy as np
import scipy
from scipy.integrate import solve_ivp

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CompensatedBS3 import CompensatedBS3
from Reference_HeatDriveECC_HeatLimitedPhase import ZeroForceSECell
from Run_HeatDriveECC_MechanicalMatrix import read, write


HEAT_FACTORS = (0., .5, 1., 2.)
RATE_FACTORS = (.25, 1., 4.)


def fixture():
    root = Path(__file__).resolve().parents[1]
    contract_path = root/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
    analysis_path = root/'outputs_storage_audit/tensile_elastic_matrix_20261117/round_storage_closeout/se21_tensile_elastic_matrix_analysis_20261117_r3/mechanical_effect_analysis.json'
    expected = {contract_path: 'CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3',
        analysis_path: 'F6513E95199ABCA6ABF7AF46733A017C8C76F7140D466321B936B8CD3F212236'}
    for path, digest in expected.items():
        if sha256(path) != digest: raise ValueError('Changed component construction evidence')
    c, a = read(contract_path), read(analysis_path)
    evidence = a['input_evidence']['tensile_sensible']
    for file_key, hash_key in (('execution_path', 'execution_sha256'), ('raw_path', 'raw_sha256')):
        if sha256(Path(evidence[file_key])) != evidence[hash_key]:
            raise ValueError('Changed actual C2 endpoint evidence')
    observed = a['actual_pre_cold_blow_snapshots']['tensile_sensible']
    if observed['SE_stress_MPa'] != 0 or observed['zero_based_SE_cell'] != 20 or observed['time_s'] != 18.5:
        raise ValueError('Require the selected actual zero-force endpoint, not another path/phase')
    cell = ZeroForceSECell(c['materials']['SE'], c['solid_mass_kg']['SE']/c['nodes'],
        c['kinetics']['drive_width_r_Pa'], c['kinetics']['rate_r_stage3_unload_1_per_s'],
        observed['SE_temperature_K'], observed['SE_xM'])
    inputs = dict(contract_path=str(contract_path), contract_sha256=expected[contract_path],
        analysis_path=str(analysis_path), analysis_sha256=expected[analysis_path],
        source_observed_endpoint=observed, source_raw_evidence=evidence)
    return cell, float(observed['local_other_heat_power_W']), inputs


def solve_component(cell, heat, duration=3.5, samples=176):
    if not np.isfinite(duration) or duration <= 0 or not isinstance(samples, int) or samples < 2:
        raise ValueError('Positive duration and at least two declared coarse observations required')
    coarse = np.linspace(0., duration, samples)
    early = min(duration, .02)
    clocks = np.r_[np.linspace(0., early, 101), coarse[coarse > early]]
    initial = cell.initial_state()
    solver = CompensatedBS3(lambda t, y: cell.rhs(t, y, heat), 0., initial, duration,
        rtol=1e-8, atol=[1e-11, 1e-10, 1e-10], max_step=.001)
    observed = [initial.copy()]; tick = 1; accepted = 0; peak = 0.
    while solver.status == 'running':
        message = solver.step()
        if solver.status == 'failed': raise RuntimeError(str(message))
        accepted += 1; y = solver.y
        if not np.isfinite(y).all() or not -1e-10 <= y[0] <= 1+1e-10 or cell.temperature(y) <= 0:
            raise ValueError('Invalid accepted component phase/temperature, no projection allowed')
        peak = max(peak, abs(float(cell.energy_residual(y))))
        if peak > 1e-9: raise ValueError('Physical-coordinate numerical energy budget failed')
        while tick < len(clocks) and clocks[tick] <= solver.t:
            observed.append(y.copy() if clocks[tick] == solver.t else solver.dense_output()(clocks[tick]))
            tick += 1
    if solver.t != duration or tick != len(clocks): raise ValueError('Incomplete component observations')
    physical = np.asarray(observed)
    def scalar_rhs(t, x):
        temperature = cell.exact_energy_temperature(t, x, heat)
        return cell.reverse_rate(temperature, x)
    reference = solve_ivp(scalar_rhs, (0., duration), [cell.x0], method='DOP853',
        rtol=1e-11, atol=1e-13, max_step=.001, t_eval=clocks)
    if not reference.success or not np.array_equal(reference.t, clocks):
        raise ValueError('Energy-eliminated explicit reference incomplete')
    phase_error = float(np.max(abs(physical[:, 0]-reference.y[0])))
    reference_temperature = cell.exact_energy_temperature(clocks, reference.y[0], heat)
    temperature_error = float(np.max(abs(cell.temperature(physical)-reference_temperature)))
    if phase_error > 1e-7 or temperature_error > 1e-5:
        raise ValueError('Independent scalar/physical-coordinate numerical comparison failed')
    head = cell.temperature(physical)-cell.surface(physical[:, 0])
    identity_error = float(np.max(abs(head-cell.exact_head_identity(clocks, physical[:, 0], heat))))
    row = dict(accepted_steps=accepted, BS3_RHS_calls=solver.nfev, DOP853_RHS_calls=reference.nfev,
        physical_energy_residual_max_J=peak, cross_form_phase_max=phase_error,
        cross_form_temperature_max_K=temperature_error, exact_head_identity_error_K=identity_error,
        final_phase=float(physical[-1, 0]), final_temperature_K=float(cell.temperature(physical[-1])),
        final_head_K=float(head[-1]), heat_following_rate_per_s=float(cell.heat_following_rate(heat)),
        average_phase_rate_per_s=float((physical[-1, 0]-cell.x0)/duration),
        no_heat_analytic_terminal_phase=float(cell.no_heat_asymptote()) if heat == 0 else None)
    return clocks, physical, reference.y[0], row


def run(output):
    if output.exists(): raise FileExistsError('Never reuse a component epoch or overwrite its evidence')
    base, q0, inputs = fixture(); output.mkdir(parents=True)
    source_names = ('Reference_HeatDriveECC_HeatLimitedPhase.py', Path(__file__).name,
        'Reference_HeatDriveECC_TwoWayPhase.py', 'Reference_HeatDriveECC_CaloricCoupling.py',
        'Reference_HeatDriveECC_CompensatedBS3.py', 'Run_HeatDriveECC_MechanicalMatrix.py',
        'Audit_HeatDriveECC_SegmentedEvidence.py')
    record = dict(schema='heatdrive_ecc_heat_limited_component_v1', collection_complete=False,
        execution_commit=subprocess.check_output(['git', '-C', str(Path(__file__).resolve().parents[2]), 'rev-parse', 'HEAD'], text=True).strip(),
        source_sha256={name: sha256(Path(__file__).with_name(name)) for name in source_names},
        runtime=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__),
        inputs=inputs, material=base.material, mass_kg=base.mass, initial_temperature_K=base.t0,
        initial_phase=base.x0, base_reverse_rate_per_s=base.rate, drive_width_Pa=base.width,
        constant_heat_reference_W=q0, heat_factors=HEAT_FACTORS, rate_factors=RATE_FACTORS,
        component_duration_s=3.5, samples_per_case=275,
        observation_grid='101 samples over first20ms plus 20ms observations after20ms; no all-step history',
        numerical_comparison_budgets=dict(energy_J=1e-9, phase=1e-7, temperature_K=1e-5),
        scope='Independent constant-heat zero-force component intervention after the observed endpoint, NOT an extension of the actual cycle',
        source_snapshot_is_not_a_complete_state_or_OP=True, Q_or_rate_factors_not_a_material_calibration=True,
        material_identification_or_whole_cycle_causality_claim=False,
        original_scientific_gates_changed=False, checkpoint_saved=False,
        production_recovery_allowed=False, outer_solve_eligible=False, Table4_reproduction_claim=False,
        cases=[])
    write(output/'preflight.json', record); begin = time.perf_counter()
    raw_physical, raw_reference = [], []
    try:
        for qfactor in HEAT_FACTORS:
            for kfactor in RATE_FACTORS:
                cell = ZeroForceSECell(base.material, base.mass, base.width, base.rate*kfactor, base.t0, base.x0)
                clocks, values, reference, row = solve_component(cell, q0*qfactor)
                raw_physical.append(values); raw_reference.append(reference)
                record['cases'].append(dict(heat_factor=qfactor, rate_factor=kfactor, **row))
        raw = output/'component_profiles_NOT_OP.npz'
        np.savez_compressed(raw, time_s=clocks, physical_coordinates=np.asarray(raw_physical),
            energy_eliminated_reference_phase=np.asarray(raw_reference))
        for row in record['cases']:
            if row['heat_factor'] == 0 and abs(row['final_phase']-row['no_heat_analytic_terminal_phase']) > 1e-8:
                raise ValueError('No-heat analytic limit disagrees with the completed component')
        k_effect = [r['final_phase'] for r in record['cases'] if r['heat_factor'] == 1]
        q_effect = [r['final_phase'] for r in record['cases'] if r['rate_factor'] == 1]
        record.update(collection_complete=True, wall_seconds=time.perf_counter()-begin,
            raw=dict(file=raw.name, sha256=sha256(raw), bytes=raw.stat().st_size),
            fixed_heat_rate_factor_16x_final_phase_spread=float(max(k_effect)-min(k_effect)),
            fixed_rate_heat_factors_0_to_2_final_phase_spread=float(max(q_effect)-min(q_effect)),
            interpretation='Effects concern this declared isolated cell/forcing only; no inferred Af/Mf/MAS parameters or automatic system promotion')
        write(output/'component_execution.json', record)
        with (output/'component_summary.csv').open('x', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(record['cases'][0])); writer.writeheader(); writer.writerows(record['cases'])
        print(json.dumps(dict(output=str(output), collection_complete=True, cases=len(record['cases']),
            wall_seconds=record['wall_seconds'], raw_bytes=raw.stat().st_size,
            rate_factor_16x_phase_spread=record['fixed_heat_rate_factor_16x_final_phase_spread'],
            heat_factor_0_to_2_phase_spread=record['fixed_rate_heat_factors_0_to_2_final_phase_spread'],
            execution_sha256=sha256(output/'component_execution.json'), Table4_reproduction_claim=False)))
    except Exception:
        record.update(wall_seconds=time.perf_counter()-begin, error_traceback=traceback.format_exc())
        write(output/'FAILED_COMPONENT_NOT_A_RECOVERY_SOURCE.json', record)
        raise


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--output', type=Path, required=True)
    a = p.parse_args(); run(a.output.resolve())
