"""Read back the ambient-reservoir point without calling it zero outlet lift."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, read_checkpoint
from HeatDriveECC_CaloricPeriodicity import observed_cycle
from Prepare_HeatDriveECC_CaloricBoundaryPoint import STEADY, STEADY_SHA, RAW, RAW_SHA, invariant_projection
from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Review_HeatDriveECC_CurrentCaloric import independent_energy, temperatures
from Run_HeatDriveECC_CaloricBoundaryPoint import load_plan, saved_budget
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write


CURRENT = Path('<local-path>')
CURRENT_SHA = 'E1DBD722BE690A4BAE9E2C20B86F44B4A10474F37F75F7F2F4F663DB4DD06DDB'


def thermal_window(rows, first, last):
    selected = rows[-10:]
    if ([row['cycle'] for row in selected] != list(range(first, last+1)) or len(selected) != 10
            or not all(row['thermal_periodic_pair_pass'] for row in selected)):
        raise ValueError('Require ten actual consecutive passing thermal pairs')
    return selected


def proposed_next_temperature(first, second):
    ta, fa = first; tb, fb = second
    if not np.isfinite([ta, fa, tb, fb]).all() or not tb > ta or not fb < fa or not 0 < fb < fa:
        raise ValueError('Only this positive-lift decreasing diagnostic pair supports the proposal')
    trial = tb-fb*(tb-ta)/(fb-fa)
    return dict(proposed_cold_reservoir_K=float(trial), sampled_positive_lifts_K=[fa, fb],
        actual_sign_bracket_available=False, extrapolation_beyond_sampled_interval=True,
        trial_executed=False, root_solved=False, qualified_outer_solve=False,
        scope='A local next-trial proposal, not a measured point, fitted SCP or accepted Table4 root')


def read_profiles(path, expected):
    if sha256(path) != expected: raise ValueError('Changed actual profiles')
    with np.load(path, allow_pickle=False) as data:
        return {key: data[key].copy() for key in data.files}


def actual_endpoint(data, clock):
    selected = np.flatnonzero(data['time_s'] == clock)
    if len(selected) != 1: raise ValueError('Require the actual unique endpoint, no timestamp repair')
    return data['diagnostic_coordinates_NOT_OP'][selected[0]]


def phase_snapshot(model, data, clock):
    value = model.unpack(actual_endpoint(data, clock))
    stress = compatibility(value['xa'], value['xr'], model.c['geometry'], model.c['materials'])
    return dict(absolute_time_s=clock, SE_xM=value['xr'].tolist(), SE_temperature_K=value['Tr'].tolist(),
        SMA_xM=value['xa'].tolist(), SE_stress_MPa=float(stress['sigma_r_Pa']/1e6),
        SMA_stress_MPa=float(stress['sigma_a_Pa']/1e6),
        SE_xM_min=float(value['xr'].min()), SE_xM_max=float(value['xr'].max()),
        no_new_blow_phase_completion_gate=True)


def sampled_stress(model, grid):
    rows = [compatibility(model.unpack(value)['xa'], model.unpack(value)['xr'], model.c['geometry'], model.c['materials']) for value in grid]
    return dict(SMA_min_MPa=min(row['sigma_a_Pa'] for row in rows)/1e6,
        SE_min_MPa=min(row['sigma_r_Pa'] for row in rows)/1e6,
        scope='Actual 201-sample terminal-cycle diagnostic, not all accepted-step stress extrema or tensile hardware proof')


def save(fig, output, name):
    for suffix in ('png', 'svg'): fig.savefig(output/(name+'.'+suffix), dpi=300)
    plt.close(fig)


def style(axes):
    for ax in np.asarray(axes).ravel():
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', linewidth=.5, color='#DDDDDD')
        ax.tick_params(direction='out')


def plots(output, models, data, executions, snapshots, lifts):
    colors = ('#0072B2', '#009E73')
    labels = ('Tc reservoir 276.95 K', 'Tc reservoir 303.15 K')
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.labelsize': 11,
        'axes.titlesize': 11, 'legend.fontsize': 9, 'lines.linewidth': 1.6,
        'svg.fonttype': 'none', 'axes.unicode_minus': False})
    fig, axes = plt.subplots(2, 1, figsize=(7.2, 5.7), layout='constrained')
    for model, execution, color, label in zip(models, executions, colors, labels):
        rows = execution['cycle_reviews'][-20:]; terminal = rows[-1]['cycle']
        relative = [row['cycle']-terminal for row in rows]
        power = [row['integrated_metrics_Gauss5'][2]/10/(1000*model.c['solid_mass_kg']['SE']) for row in rows]
        phase = [row['full_cubic_phase_comparison']['max_phase_difference'] for row in rows]
        axes[0].plot(relative, power, color=color, label=label)
        axes[1].semilogy(relative, phase, color=color)
    axes[0].set_ylabel('Nominal-cp Eq. 10 SCP (W/g)'); axes[0].legend(loc='center right')
    axes[0].set_title('(a) Last 20 actual cycles of two conditional boundary points')
    axes[1].axhline(1e-4, linestyle='--', color='#777777', linewidth=1., label='Existing periodic phase budget')
    axes[1].set_ylabel('Paired cubic phase difference'); axes[1].legend(loc='upper right')
    axes[1].set_xlabel('Cycle relative to terminal C92 / C101')
    axes[1].set_title('(b) No blow-completion threshold added')
    for ax in axes: ax.set_xlim(-19, 0)
    style(axes); save(fig, output, 'conditional_boundary_cycle_windows')

    fig, axes = plt.subplots(1, 2, figsize=(8.4, 3.7), layout='constrained')
    for j, key in enumerate(('before_hot_blow', 'before_cold_blow')):
        for model, snapshot, color, label in zip(models, snapshots, colors, labels):
            z = (np.arange(model.n)+.5)/model.n
            axes[j].plot(z, snapshot[key]['SE_xM'], marker='o', markersize=3, color=color, label=label)
        axes[j].set_xlim(0, 1); axes[j].set_ylim(-.03, 1.03)
        axes[j].set_xlabel('SE cell position, z / L')
        axes[j].set_title('(a) Before hot blow, 3.5 s' if j == 0 else '(b) Before cold blow, 8.5 s')
    axes[0].set_ylabel('SE martensite fraction'); axes[0].legend(loc='lower left')
    style(axes); save(fig, output, 'conditional_boundary_phase_profiles')

    fig, axes = plt.subplots(2, 1, figsize=(7.2, 5.9), layout='constrained')
    for ax, model, profile, execution, lift in zip(axes, models, data, executions, lifts):
        end = execution['cycle_reviews'][-1]['time_s']
        grid = observed_cycle(model, profile['time_s'], profile['diagnostic_coordinates_NOT_OP'], end)
        decoded = [model.unpack(value) for value in grid]; clock = np.linspace(0, 10, 201)
        ax.plot(clock, [row['T']['hhex_r'][0] for row in decoded], color='#D55E00', label='HHEX outlet')
        ax.plot(clock, [row['T']['chex'][0] for row in decoded], color='#0072B2', label='CHEX outlet')
        ax.axhline(model.c['cold_reservoir_K'], linestyle='--', color='#777777', linewidth=.9, label='Cold reservoir')
        for tick in (3.5, 5., 8.5): ax.axvline(tick, linestyle=':', color='#999999', linewidth=.7)
        ax.set_xlim(0, 10); ax.set_ylabel('Fluid temperature (K)')
        ax.set_title(f'Tc reservoir {model.c["cold_reservoir_K"]:.2f} K; measured Eq. 9 lift {lift:.4f} K')
    axes[0].legend(loc='center right'); axes[1].set_xlabel('Time within terminal cycle (s)')
    style(axes); save(fig, output, 'conditional_boundary_outlet_temperatures')


def run(output):
    if output.exists(): raise FileExistsError('Never overwrite an independently reviewed point')
    if sha256(CURRENT) != CURRENT_SHA or sha256(STEADY) != STEADY_SHA: raise ValueError('Changed completed execution')
    current, parent = read(CURRENT), read(STEADY)
    if not current['collection_complete'] or current['natural_exit_code'] != 0 or not current['thermal_periodic_ten_cycle_subset']:
        raise ValueError('Not a completed thermal periodic point')
    plan, model = load_plan(Path(current['plan_path']), current['plan_sha256'])
    old_model = reconstruct(parent['network_contract'])
    if invariant_projection(model.c) != invariant_projection(old_model.c): raise ValueError('Boundary pair changed another physical parameter')
    if current['metric_cp_J_kgK'] != parent['metric_cp_J_kgK']: raise ValueError('Metric heat-capacity basis changed')
    thermal_window(parent['cycle_reviews'], 83, 92); thermal_window(current['cycle_reviews'], 92, 101)
    prior_data = read_profiles(RAW, RAW_SHA)
    new_data = read_profiles(Path(current['raw']['path']), current['raw']['sha256'])
    initial = model.initial_state()
    np.testing.assert_array_equal(actual_endpoint(new_data, 0.), initial)
    budget = saved_budget(model, new_data['diagnostic_coordinates_NOT_OP'], independent_energy(model, initial))
    declared = np.array([row['temperature_target_K'] for row in model.c['native_storage_mapping']])
    initial_error = float(abs(temperatures(model, model.unpack(initial))-declared).max())
    if initial_error > 1e-10: raise ValueError('Wrong actual cold construction')
    checkpoint = current['latest_checkpoint']
    state, metadata = read_checkpoint(Path(checkpoint['path']), model, current['contract_sha256'], checkpoint['sha256'])
    np.testing.assert_array_equal(state['state'], actual_endpoint(new_data, 1010.))
    for key in ('accepted_steps', 'RHS_evaluations'):
        if state[key] != current['result'][key]: raise ValueError('Checkpoint lost cumulative integration history')
    if state['completed_cycles'] != 101 or metadata['origin']['plan_sha256'] != current['plan_sha256']:
        raise ValueError('Wrong verified terminal checkpoint epoch')
    models, profiles, records = (old_model, model), (prior_data, new_data), (parent, current)
    snapshots, stresses = [], []
    for item, data, execution in zip(models, profiles, records):
        end = execution['cycle_reviews'][-1]['time_s']
        snapshots.append({name: phase_snapshot(item, data, end-10.+offset)
            for name, offset in (('before_hot_blow', 3.5), ('before_cold_blow', 8.5))})
        grid = observed_cycle(item, data['time_s'], data['diagnostic_coordinates_NOT_OP'], end)
        stresses.append(sampled_stress(item, grid))
    old_metric, new_metric = parent['metric_window'], current['metric_window']
    lifts = (old_metric['Eq9_lift_K'], new_metric['Eq9_outlet_lift_K'])
    next_trial = proposed_next_temperature((old_model.c['cold_reservoir_K'], lifts[0]), (model.c['cold_reservoir_K'], lifts[1]))
    provenance = execution_provenance((Path(__file__).name, 'Prepare_HeatDriveECC_CaloricBoundaryPoint.py',
        'Run_HeatDriveECC_CaloricBoundaryPoint.py', 'Review_HeatDriveECC_CurrentCaloric.py'))
    output.mkdir(parents=True); plots(output, models, profiles, records, snapshots, lifts)
    review = dict(schema='heatdrive_ecc_ambient_boundary_readback_v1', **provenance, collection_complete=True,
        source_execution=dict(path=str(CURRENT), sha256=CURRENT_SHA), source_C92_execution=dict(path=str(STEADY), sha256=STEADY_SHA),
        source_raw=current['raw'], actual_C0_initial_max_temperature_error_K=initial_error,
        independent_saved_budget=budget, same_physical_family_projection=True,
        metrics=current['metric_window'], sampled_terminal_cycle_stress=stresses,
        actual_terminal_before_blow_snapshots=dict(C92=snapshots[0], C101=snapshots[1]),
        latest_checkpoint=checkpoint, actual_checkpoint_readback=dict(all150_physical_coordinates_match_terminal_observation=True,
            all150_numerical_low_parts_restored=True, nonzero_numerical_low_parts=int(np.count_nonzero(state['summation_remainder'])),
            cumulative_counts_match=True, completed_cycles=101),
        distinct_actual_periodic_windows=dict(C92=[83, 92], C101=[92, 101]),
        shared_thermal_periodic_budget_but_not_full_model_qualification=True,
        conditional_zero_lift_next_trial=next_trial,
        no_ordinary_fresh_C100_repeat_needed_for_a_small_boundary_change_without_first_designing_legal_state_transport=True,
        boundary_transport_requirement='Preserve the current150 coordinates, all remainders, clock, buffer and history; a finite temperature ramp requires an explicit reservoir reaction term, not overwriting a bus temperature or importing this state into changed physics',
        figures={path.name: dict(sha256=sha256(path), bytes=path.stat().st_size) for path in sorted(output.iterdir())},
        no_new_simulations=True, all_engineering_mechanism_gates_evaluated=False,
        material_identification_or_pressure_pump_hardware_qualification=False,
        zero_outlet_lift_endpoint_solved=False, zero_load_endpoint_solved=False,
        production_recovery_allowed=False, qualified_outer_solve=False, Table4_reproduction_claim=False)
    write(output/'boundary_point_review.json', review)
    print(json.dumps(dict(output=str(output), review_sha256=sha256(output/'boundary_point_review.json'),
        independent_saved_budget=budget, measured_lift_K=lifts[1], SCP_W_g=new_metric['Eq10_SCP_W_g'],
        proposed_next_temperature=next_trial, actual_before_cold_blow_SE_max=[row['before_cold_blow']['SE_xM_max'] for row in snapshots],
        checkpoint_readback=review['actual_checkpoint_readback'], Table4_reproduction_claim=False)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--output', type=Path, required=True)
    run(p.parse_args().output.resolve())
