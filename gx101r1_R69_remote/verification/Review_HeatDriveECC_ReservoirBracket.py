"""Independent saved-state review and figures for the measured thermal bracket."""
import argparse
import csv
from pathlib import Path
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import read_checkpoint
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Run_HeatDriveECC_CaloricBoundaryPoint import saved_budget
from Run_HeatDriveECC_ReservoirBracket import INTERRUPTED, load_source, verified
from Run_HeatDriveECC_MechanicalMatrix import write


EXECUTION = Path('<local-path>')
EXECUTION_SHA = 'B553320F2EBA53D16F1AC25697AD94A82701E5B97F160D8F97B41278E0005978'


def exact(data, clock):
    hit = np.flatnonzero(data['time_s'] == clock)
    if len(hit) != 1: raise ValueError('Require one actual stage boundary observation')
    return data['diagnostic_coordinates_NOT_OP'][hit[0]]


def checked_trial(model, trial, role):
    raw, checkpoint = trial['raw'], trial['latest_checkpoint']
    path = Path(raw['path']); root = EXECUTION.parent/role
    if path.parent.resolve() != root.resolve() or sha256(path) != raw['sha256']:
        raise ValueError('Changed or misplaced unique bounded observations')
    digest = trial['program_contract_sha256']
    program = verified(root/'program_contract.json', digest)
    if program['cold_program'] != trial['cold_program'] or not trial['thermal_periodic_ten_cycle_subset']:
        raise ValueError('Require the completed held point')
    with np.load(path, allow_pickle=False) as f:
        data = {key: f[key].copy() for key in f.files}
    checks = saved_budget(model, data['diagnostic_coordinates_NOT_OP'], independent_energy(model, model.initial_state()))
    state, meta = read_checkpoint(Path(checkpoint['path']), model, digest, checkpoint['sha256'])
    if state['completed_cycles'] != trial['terminal_cycle'] or meta['origin']['stage'] != 'fixed_hold':
        raise ValueError('Wrong program checkpoint authority')
    np.testing.assert_array_equal(exact(data, state['time_s']), state['state'])
    rows = [json.loads(line) for line in (root/'cycles.jsonl').read_text(encoding='utf-8').splitlines()]
    rows = rows[-10:]; first, last = trial['metric_window']['cycles']
    if ([r['cycle'] for r in rows] != list(range(first, last+1)) or len(rows) != 10
            or not all(r['thermal_periodic_pair_pass'] and r['fixed_hold_cycle'] for r in rows)
            or rows[-1]['latest_checkpoint'] != checkpoint):
        raise ValueError('The ten individual fixed hold windows do not match the verdict')
    powers = np.asarray([r['integrated_metrics_Gauss5'][:3] for r in rows])
    lift = (powers[:, 0]-powers[:, 1])/10.
    np.testing.assert_allclose([lift.mean(), powers[:, 2].mean()/10.],
        [trial['metric_window']['Eq9_outlet_lift_K'], trial['metric_window']['Eq10_nominal_cp_W']], rtol=0, atol=1e-11)
    return data, state, dict(independent_saved_budget=checks, all_150_terminal_coordinates_match=True,
        nonzero_compensation_coordinates=int(np.count_nonzero(state['summation_remainder'])),
        observed_ten_lifts_K=lift.tolist(), checkpoint_sha256=checkpoint['sha256'], full_engineering_qualification=False)


def loading_observations(model, data, clock):
    mass = model.c['solid_mass_kg']['SE']; material = model.c['materials']['SE']
    rows = []
    for stage, offset in enumerate((3.5, 5., 8.5, 10.), 1):
        y = exact(data, clock-10.+offset); d, p, h = model.evaluate(y, stage)
        x = p['xr']; i = int(np.argmin(x))
        drive = h['sigma_r_Pa']-material['C_M_Pa_per_K']*(p['Tr']-material['T_As_K']-(material['T_Ms_K']-material['T_As_K'])*x)
        rows.append(dict(stage=stage, actual_end_s=clock-10.+offset, relative_end_s=offset,
            SE_martensite_fraction=x.tolist(), SE_phase_min=float(x.min()), SE_phase_mean=float(x.mean()),
            SE_phase_max=float(x.max()), SMA_phase_range=[float(p['xa'].min()), float(p['xa'].max())],
            SE_stress_MPa=float(h['sigma_r_Pa']/1e6), SE_minimum_xM_cell_zero_based=i,
            SE_solid_K_at_cell=float(p['Tr'][i]), SE_resident_fluid_K_at_cell=float(p['T']['bed_r'][i]),
            SE_forward_drive_MPa_at_cell=float(drive[i]/1e6), SE_signed_rate_per_s_at_cell=float(d[model.slices['phase_r']][i]),
            hypothetical_latent_equivalent_to_uniform_martensite_J=mass*material['Delta_h_J_per_kg']*float(np.mean(1.-x))))
    return rows


def save(fig, output, name):
    for ext in ('png', 'svg'): fig.savefig(output/(name+'.'+ext), dpi=300)
    plt.close(fig)


def axes_style(axes):
    for ax in axes:
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', color='#DDDDDD', linewidth=.5)
        ax.tick_params(direction='out')


def figures(output, points, loading):
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.labelsize': 11,
        'axes.titlesize': 11, 'legend.fontsize': 9, 'lines.linewidth': 1.5, 'svg.fonttype': 'none'})
    col = ('#0072B2', '#D55E00', '#009E73')
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 4.1), layout='constrained')
    for point, color, marker in zip(points, col, ('o', '^', 's')):
        x = point['cold_reservoir_K']; y = point['Eq9_K']
        low, high = point['Eq9_ten_cycle_bounds_K']
        axes[0].errorbar(x, y, yerr=[[y-low], [high-y]], fmt=marker, color=color, markersize=6, capsize=2)
        axes[1].plot(x, point['nominal_cp_SCP_W_g'], marker=marker, color=color, linestyle='none',
            label=f'C{point["end_cycle"]} ({x:.5g} K)')
    axes[0].axhline(0, linewidth=.8, color='#666666')
    axes[0].set_title('(a) Simulated outlet-lift sign bracket')
    axes[0].set_ylabel('Eq. 9 outlet lift (K)')
    axes[1].set_ylabel('Nominal-cp Eq. 10 SCP (W/g)')
    axes[1].set_title('(b) Conditional cooling performance')
    axes[1].legend(loc='lower right')
    for ax in axes:
        ax.set_xlabel('Cold reservoir temperature (K)'); ax.set_xlim(303.02, 304.42)
    axes[0].annotate('C186: -2.19 mK', xy=(points[2]['cold_reservoir_K'], points[2]['Eq9_K']),
        xytext=(-12, 23), textcoords='offset points', ha='right', arrowprops=dict(arrowstyle='-', color=col[2]))
    axes_style(axes); save(fig, output, 'measured_near_zero_lift')

    fig, axes = plt.subplots(1, 2, figsize=(8.4, 3.65), layout='constrained')
    for ax, pair, heading, labels, scale in ((axes[0], loading[:2], '(a) Loading and hot blow', ('Before hot blow', 'After hot blow'), 1.),
                                             (axes[1], loading[2:], '(b) Unloading and cold blow', ('Before cold blow', 'After cold blow'), 1e9)):
        for row, color, marker, label in zip(pair, col, ('o', 's'), labels):
            phase = row['SE_martensite_fraction']; z = (np.arange(len(phase))+.5)/len(phase)
            ax.plot(z, scale*np.asarray(phase), color=color, marker=marker, markersize=3, label=label)
        ax.set_title(heading); ax.set_xlabel('SE cell position, z / L'); ax.set_xlim(0, 1)
        ax.legend(loc='lower right' if ax == axes[0] else 'upper left')
    axes[0].set_ylabel('SE martensite fraction'); axes[0].set_ylim(.75, 1.02)
    axes[1].set_ylabel('SE martensite fraction (x 10^-9)'); axes[1].set_ylim(-.25, 5.2)
    axes_style(axes); save(fig, output, 'C186_phase_changes_across_blows')


def run(output):
    if output.exists(): raise FileExistsError('Require a fresh readback destination')
    source = verified(EXECUTION, EXECUTION_SHA)
    _, model, _, parent, _ = load_source()
    trials = (source['first_trial'], source['interior_trial'])
    if not source['measured_all_ten_lifts_inside_conditional_near_zero_band'] or source['strict_zero_lift_endpoint_solved']:
        raise ValueError('Require measured conditional near-zero, not a different result')
    readbacks = [checked_trial(model, item, role) for item, role in zip(trials, ('first_trial', 'interior_trial'))]
    clearance = (EXECUTION.parent/'C114_recovery_clearance.json')
    recovery = verified(clearance, trials[0]['recovered_from']['recovery_clearance_sha256'])
    verified_state = recovery['inherited_complete_checkpoint']
    old, _ = read_checkpoint(INTERRUPTED/'first_trial/latest_cycle_checkpoint.npz', model,
        recovery['evidence_sha256']['first_trial/program_contract.json'], verified_state['sha256'])
    np.testing.assert_array_equal(exact(readbacks[0][0], 1140.), old['state'])
    np.testing.assert_array_equal(exact(readbacks[1][0], 1700.), readbacks[0][1]['state'])
    archived_parent = parent['metric_window']
    points = [dict(end_cycle=101, cold_reservoir_K=303.15, Eq9_K=archived_parent['Eq9_outlet_lift_K'],
        Eq9_ten_cycle_bounds_K=source['actual_thermal_sign_bracket']['positive_lift_range_K'],
        nominal_cp_SCP_W_g=archived_parent['Eq10_SCP_W_g'])]
    for item in trials:
        m = item['metric_window']
        points.append(dict(end_cycle=item['terminal_cycle'], cold_reservoir_K=item['cold_program']['target_K'],
            Eq9_K=m['Eq9_outlet_lift_K'], Eq9_ten_cycle_bounds_K=m['Eq9_per_cycle_range_K'], nominal_cp_SCP_W_g=m['Eq10_SCP_W_g']))
    if not max(points[1]['Eq9_ten_cycle_bounds_K']) < 0. < min(points[0]['Eq9_ten_cycle_bounds_K']):
        raise ValueError('Window signs no longer bracket the thermal root')
    target = trials[1]; model_cooling = target['metric_window']['Eq10_nominal_cp_W']; mass_g = target['metric_window']['mass_basis_SE_g']
    loading = loading_observations(model, readbacks[1][0], target['terminal_time_s'])
    miss = 'hypothetical_latent_equivalent_to_uniform_martensite_J'
    output.mkdir(parents=True); figures(output, points, loading)
    with (output/'measured_thermal_points.csv').open('x', encoding='utf-8', newline='') as stream:
        fields = ('end_cycle', 'cold_reservoir_K', 'Eq9_K', 'Eq9_min_K', 'Eq9_max_K', 'nominal_cp_SCP_W_g')
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
        for point in points:
            writer.writerow(dict(**{key: point[key] for key in fields if key in point},
                Eq9_min_K=point['Eq9_ten_cycle_bounds_K'][0], Eq9_max_K=point['Eq9_ten_cycle_bounds_K'][1]))
    report = dict(schema='heatdrive_ecc_programmed_reservoir_readback_v1', execution_sha256=EXECUTION_SHA, review_source_sha256=sha256(Path(__file__)),
        no_new_simulation=True, independently_read_back=[x[2] for x in readbacks], source_boundary_coordinates_bitwise_match=True,
        measured_points=points, C186_stage_phase=loading, direct_latent_equivalent_at_before_hot_blow_J=loading[0][miss],
        direct_latent_equivalent_at_after_hot_blow_J=loading[1][miss],
        same_law_latent_released_during_hot_blow_J=loading[0][miss]-loading[1][miss],
        Table4_reference_SCP_difference_W_g=.64-points[-1]['nominal_cp_SCP_W_g'],
        Table4_reference_nominal_cooling_difference_J_per_cycle=(.64*mass_g-model_cooling)*10.,
        no_claim_this_latent_equivalent_is_an_SCP_bound_or_a_parameter_fit=True,
        observation='Most of the martensite missing at hot-blow entry transforms during that blow under the current law. That does not identify the SCP discrepancy or validate the closure.',
        full_engineering_qualification=False, qualified_outer_solve=False, strict_Table4_reproduction=False,
        figures={p.name: dict(bytes=p.stat().st_size, sha256=sha256(p)) for p in output.iterdir() if p.suffix in ('.svg', '.png')})
    final = output/'programmed_reservoir_review.json'; write(final, report)
    print(json.dumps(dict(review_sha256=sha256(final), max_abs_near_zero_lift_K=max(map(abs, points[-1]['Eq9_ten_cycle_bounds_K'])),
        latent_before_hot_J=report['direct_latent_equivalent_at_before_hot_blow_J'], latent_after_hot_J=report['direct_latent_equivalent_at_after_hot_blow_J'],
        conditional_reference_gap_J_per_cycle=report['Table4_reference_nominal_cooling_difference_J_per_cycle'], Table4_reproduction=False)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args().output.resolve())
