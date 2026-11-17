"""Read back the small thermal continuation without promoting its physics scope."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import read_checkpoint
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift
from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Review_HeatDriveECC_CurrentCaloric import independent_energy, read
from Run_HeatDriveECC_CurrentCaloric import reconstruct


def analyze(root, interrupted, output):
    if output.exists(): raise FileExistsError('Never overwrite a continuation review')
    e = read(root/'continuation_execution.json')
    if (e['schema'] != 'heatdrive_ecc_caloric_steady_continuation_v1' or not e['collection_complete']
            or e['natural_exit_code'] != 0 or e['production_recovery_allowed']
            or (root/'FAILED_DO_NOT_RESUME.json').exists()):
        raise ValueError('Not a completed bounded thermal continuation')
    project = Path(__file__).resolve().parents[2]
    for name, digest in e['source_sha256'].items():
        blob = subprocess.check_output(['git', '-C', str(project), 'show', e['execution_commit']+':gx101r1_R69_remote/verification/'+name])
        if hashlib.sha256(blob).hexdigest().upper() != digest: raise ValueError('Changed producer source provenance')
    if sha256(Path(e['contract_path'])) != e['contract_sha256']: raise ValueError('Changed physical contract')
    model = reconstruct(e['network_contract'])
    source, _ = read_checkpoint(Path(e['source_checkpoint']['path']), model, e['contract_sha256'], e['source_checkpoint']['sha256'])
    latest, latest_meta = read_checkpoint(Path(e['latest_checkpoint']['path']), model, e['contract_sha256'], e['latest_checkpoint']['sha256'])
    raw = Path(e['raw']['path'])
    if raw.resolve().parent != root.resolve() or sha256(raw) != e['raw']['sha256']: raise ValueError('Raw changed or escaped')
    with np.load(raw, allow_pickle=False) as data:
        t = data['time_s'].copy(); y = data['diagnostic_coordinates_NOT_OP'].copy(); stages = data['completed_stage'].copy()
    if (y.shape != (len(t), model.size) or stages.shape != t.shape or np.any(np.diff(t) <= 0)
            or not np.isfinite(y).all() or t[0] != source['time_s'] or t[-1] != latest['time_s']
            or not np.array_equal(y[0], source['state']) or not np.array_equal(y[-1], latest['state'])):
        raise ValueError('Wrong complete-state continuation clock or coordinates')
    rows = [json.loads(line) for line in (root/'completed_cycles.jsonl').read_text(encoding='utf-8').splitlines()]
    if rows != e['cycle_reviews'] or [r['cycle'] for r in rows] != list(range(source['completed_cycles']+1, latest['completed_cycles']+1)):
        raise ValueError('Incomplete actual cycle history')
    if latest_meta['previous_checkpoint_sha256'] != rows[-2]['latest_checkpoint']['sha256']:
        raise ValueError('Latest-only checkpoint lineage changed')
    window = rows[-10:]
    thermal_pass = len(window) == 10 and all(r['thermal_periodic_pair_pass']
        and r['sampled_drift']['sampled_thermal_periodic_subset_pass']
        and r['full_cubic_phase_comparison']['max_phase_difference'] <= 1e-4
        and abs(r['full_cubic_phase_comparison']['compared_duration_s']-10.) <= 1e-8 for r in window)
    if not thermal_pass or not e['thermal_periodic_ten_cycle_subset'] or rows[-1]['consecutive_passing_thermal_pairs'] != 10:
        raise ValueError('The ten-pair stopping claim is not supported')
    a = observed_cycle(model, t, y, latest['time_s']-10)
    b, selections = observed_cycle(model, t, y, latest['time_s'], return_selection=True)
    drift = observed_drift(model, a, b)
    for key, value in drift.items():
        if isinstance(value, bool):
            if value != rows[-1]['sampled_drift'][key]: raise ValueError('Changed final periodic decision')
        elif not np.isclose(value, rows[-1]['sampled_drift'][key], rtol=1e-12, atol=1e-14):
            raise ValueError('Final raw grid does not support its reported drift')
    energy = np.array([independent_energy(model, row) for row in y])
    external = np.array([math.fsum(row[model.slices['ledgers']][:3])+float(row[model.slices['cold_reservoir_heat']][0]) for row in y])
    residual = energy-independent_energy(model, model.initial_state())-external
    phase_columns = np.r_[np.arange(*model.slices['phase_a'].indices(model.size)), np.arange(*model.slices['phase_r'].indices(model.size))]
    checks = dict(all_150_initial_and_final_coordinates_match_checkpoints=True,
        source_and_latest_checkpoint_contracts_match=True, all_actual_cycle_records_present=True,
        independent_saved_energy=bool(abs(residual).max() <= 1e-8),
        independent_saved_SE_mass=bool(abs(y[:, model.slices['buffer_mass_change']].sum(axis=1)).max() <= 1e-15),
        saved_phase_bounds=bool(np.all((y[:, phase_columns] >= -1e-10) & (y[:, phase_columns] <= 1+1e-10))),
        ten_consecutive_thermal_periodic_pairs=thermal_pass, final_raw_periodic_metrics_match=True)
    if not all(checks.values()): raise ValueError('Independent thermal readback failed')
    q5 = np.sum([r['integrated_metrics_Gauss5'] for r in window], axis=0)/100.
    values = dict(Eq9_lift_K=float(q5[0]-q5[1]), Eq10_power_W=float(q5[2]),
        Eq10_SCP_W_g=float(q5[2]/(model.c['solid_mass_kg']['SE']*1000)), caloric_advective_power_W=float(q5[3]))
    for key, value in values.items():
        if not np.isclose(value, e['metric_window'][key], rtol=1e-12, atol=1e-12): raise ValueError('Wrong metric window or SE mass basis')
    parsed = [model.unpack(row) for row in b]
    mechanical = [compatibility(p['xa'], p['xr'], model.c['geometry'], model.c['materials']) for p in parsed]
    sr = np.array([r['sigma_r_Pa'] for r in mechanical]); sa = np.array([r['sigma_a_Pa'] for r in mechanical])
    before_blow = []
    for label, index in (('before_hot_blow', 70), ('before_cold_blow', 170)):
        p = parsed[index]
        before_blow.append(dict(role=label, relative_time_s=index*.05,
            SMA_xM_range=[float(p['xa'].min()), float(p['xa'].max())], SE_xM_range=[float(p['xr'].min()), float(p['xr'].max())],
            SE_xM_mean=float(p['xr'].mean()), sigma_a_MPa=float(sa[index]/1e6), sigma_r_MPa=float(sr[index]/1e6)))
    g, materials = model.c['geometry'], model.c['materials']
    full = compatibility(np.zeros(model.n), np.ones(model.n), g, materials)
    budget = dict(current_length_ratio=g['L_a_m']/g['L_r_m'], current_mass_ratio=model.c['solid_mass_kg']['SMA']/model.c['solid_mass_kg']['SE'],
        force_stress_if_SMA_fully_A_and_SE_fully_M_Pa=full['sigma_r_Pa'],
        implication='Once SMA is fully austenite, this compatibility force does not increase merely by raising its temperature',
        limitation='Conditional on this reduced linear-elastic law and current geometry; not proof of literature infeasibility or of the SCP-gap cause')
    if materials['SMA']['E_m_Pa'] == materials['SE']['E_m_Pa'] and materials['SMA']['epsilon_T'] == materials['SE']['epsilon_T']:
        ratio = budget['current_mass_ratio']; modulus = materials['SMA']['E_m_Pa']; strain = materials['SMA']['epsilon_T']
        budget.update(equal_E_equal_transformation_strain_conditional_length_ratio_optimum=1+math.sqrt(1+ratio),
            conditional_full_transformation_stress_ceiling_over_length_ratio_Pa=modulus*strain*(math.sqrt(1+ratio)-1)/2)
    output.mkdir(parents=True)
    earlier = [json.loads(line) for line in (interrupted/'completed_cycles.jsonl').read_text(encoding='utf-8').splitlines()]
    chain = earlier+rows
    if [r['cycle'] for r in chain] != list(range(23, latest['completed_cycles']+1)): raise ValueError('Warmup chain gap or overlap')
    files = []
    def register(path): files.append(dict(path=str(path), bytes=path.stat().st_size, sha256=sha256(path)))
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.titlesize':10,
        'axes.spines.top':False,'axes.spines.right':False,'svg.fonttype':'none','savefig.facecolor':'white'})
    blue, orange, green = '#0072B2', '#D55E00', '#009E73'
    fig, axes = plt.subplots(2, 2, figsize=(8.6, 6.1), layout='constrained')
    def series(key): return [(r['cycle'], r['sampled_drift'][key]) for r in chain if r['sampled_drift'] is not None]
    ax = axes[0,0]
    for key, color, label in (('endpoint_temperature_max_K',blue,'Endpoint max'),('same_phase_temperature_RMS_K',green,'Same-phase RMS')):
        pairs = np.array(series(key)); ax.semilogy(pairs[:,0],pairs[:,1],color=color,label=label)
    ax.axhline(.05,color=blue,ls=':',lw=1); ax.axhline(.01,color=green,ls=':',lw=1)
    ax.set(title='(a) Thermal inventory warmup', ylabel='Temperature drift (K)'); ax.legend(frameon=False,fontsize=7.5)
    ax = axes[0,1]
    for key, color, label in (('full_cubic_phase_comparison',blue,'Whole cubic-interpolant peak'),):
        pairs = np.array([(r['cycle'],r[key]['max_phase_difference']) for r in chain if r[key] is not None]); ax.semilogy(pairs[:,0],pairs[:,1],color=color,label=label)
    pairs = np.array(series('sampled_same_phase_phase_max')); ax.semilogy(pairs[:,0],pairs[:,1],color=orange,ls='--',label='50 ms sampled peak')
    ax.axhline(1e-4,color='#555555',ls=':',label='Existing limit: 0.0001'); ax.set(title='(b) Phase repeatability, not completion',ylabel='Maximum cycle phase difference'); ax.legend(frameon=False,fontsize=7)
    ax = axes[1,0]
    for j, color, style, label in ((2,blue,'-','Eq.10: constant-cp stream'),(3,orange,'--','Caloric enthalpy stream')):
        ax.plot([r['cycle'] for r in chain],[r['integrated_metrics_Gauss5'][j]/10 for r in chain],color=color,ls=style,label=label)
    ax.set(title='(c) Declared cooling-power boundaries',ylabel='Cycle-mean power (W)'); ax.legend(frameon=False,fontsize=7.3)
    for ax in (axes[0,0],axes[0,1],axes[1,0]):
        ax.axvspan(window[0]['cycle'],window[-1]['cycle'],color=green,alpha=.1); ax.set_xlabel('Total reference cycle')
    ax = axes[1,1]; tau = np.arange(201)*.05
    ax.plot(tau,sa/1e6,color=blue,label='Actuator SMA'); ax.plot(tau,sr/1e6,color=orange,ls='--',label='Refrigerant SE'); ax.axhline(0,color='#555555',ls=':',lw=1)
    ax.set(title='(d) Signed stress: physical scope open',xlabel='Relative cycle time (s)',ylabel='Signed stress (MPa)',xlim=(0,10)); ax.legend(frameon=False,fontsize=7.5)
    for ax in axes.flat: ax.grid(axis='y',alpha=.16)
    fig.suptitle('C92 thermal reference | C83-C92 repeatable, mechanical admissibility not established',fontsize=10)
    for extension in ('png','svg'):
        path = output/('Fig01_C92_thermal_window_and_signed_mechanics.'+extension); fig.savefig(path,dpi=300); register(path)
    plt.close(fig)
    path = output/'warmup_cycle_summary.csv'
    with path.open('w',encoding='ascii',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['cycle','Eq10_W','caloric_advective_W','endpoint_temperature_drift_K','same_phase_temperature_RMS_K','dense_phase_difference','thermal_pair_pass'])
        writer.writerows([r['cycle'],r['integrated_metrics_Gauss5'][2]/10,r['integrated_metrics_Gauss5'][3]/10,
            None if r['sampled_drift'] is None else r['sampled_drift']['endpoint_temperature_max_K'],
            None if r['sampled_drift'] is None else r['sampled_drift']['same_phase_temperature_RMS_K'],
            None if r['full_cubic_phase_comparison'] is None else r['full_cubic_phase_comparison']['max_phase_difference'],r['thermal_periodic_pair_pass']] for r in chain)
    register(path)
    result = dict(schema='heatdrive_ecc_caloric_continuation_readback_v1', analysis_sha256=sha256(Path(__file__)),
        execution_path=str(root/'continuation_execution.json'), execution_sha256=sha256(root/'continuation_execution.json'),
        raw_sha256=e['raw']['sha256'], latest_checkpoint=e['latest_checkpoint'], checks=checks,
        actual_total_reference_cycles=latest['completed_cycles'], thermal_periodic_window=[window[0]['cycle'],window[-1]['cycle']],
        final_sampled_drift=drift, final_full_cubic_phase=rows[-1]['full_cubic_phase_comparison'],
        independent_saved_energy_residual_max_J=float(abs(residual).max()), actual_saved_points=len(t),
        final_grid_selection=selections, independent_metrics=values,
        signed_stress_SMA_range_Pa=[float(sa.min()),float(sa.max())], signed_stress_SE_range_Pa=[float(sr.min()),float(sr.max())],
        before_blow=before_blow, conditional_mechanical_budget=budget,
        negative_stress_observed=True if min(sa.min(),sr.min()) < 0 else False,
        tensile_hardware_admissibility='unproven; inspect wire slack/contact/preload and phase-work contract before physical promotion',
        full_phase_before_blow_is_a_reported_ideal_cycle_diagnostic_not_a_new_universal_gate=True,
        thermal_reference_periodicity_pass=True, engineering_mechanism_or_material_validation=False,
        outer_solve_or_paired_Table4_authorized=False, files=files)
    (output/'continuation_review.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('root','interrupted','output'): p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();analyze(a.root.resolve(),a.interrupted.resolve(),a.output.resolve())
