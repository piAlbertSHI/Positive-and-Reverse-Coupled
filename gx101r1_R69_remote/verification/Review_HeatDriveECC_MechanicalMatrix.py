"""Pairwise mechanical/energy effects and moving-surface evidence, not a gate."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_TensileCaloric import ablation_contract, reconstruct_ablation
from Run_HeatDriveECC_MechanicalMatrix import read, write, sources


ORDER = ('signed_sensible_REUSED', 'signed_elastic', 'tensile_sensible', 'tensile_elastic')
PAIRS = ((ORDER[0], ORDER[2]), (ORDER[2], ORDER[3]))
LABELS = {ORDER[0]: 'Signed / sensible', ORDER[1]: 'Signed / elastic storage',
    ORDER[2]: 'Tensile / sensible', ORDER[3]: 'Tensile / elastic storage'}
COLORS = {ORDER[0]: '#222222', ORDER[1]: '#D55E00', ORDER[2]: '#009E73', ORDER[3]: '#0072B2'}


def packet(name, row):
    root = Path(row['output'])
    execution = root/('current_caloric_execution.json' if name == ORDER[0] else 'mechanical_arm_execution.json')
    if sha256(execution) != row['execution_sha256']:
        raise ValueError('Changed execution: '+name)
    record = read(execution); raw = root/record['raw']['file']
    if sha256(raw) != row['raw_sha256'] or not record['collection_complete']:
        raise ValueError('Incomplete/changed raw: '+name)
    current_sources = sources()
    for file, expected in record['source_sha256'].items():
        # A passive decoder requires identical material/transport laws, not the
        # same optional restart interface in a historical producer's driver.
        if file.startswith('Reference_') and file in current_sources and current_sources[file] != expected:
            raise ValueError('Changed physical source: '+file)
    c = record['network_contract']
    if name == ORDER[0]:
        c = ablation_contract(c, 'bilateral_signed', 'sensible_only')
    model = reconstruct_ablation(c)
    with np.load(raw, allow_pickle=False) as f:
        profiles = {key: f[key].copy() for key in f.files}
    return model, profiles, dict(execution_path=str(execution), execution_sha256=sha256(execution),
        raw_path=str(raw), raw_sha256=sha256(raw), raw_bytes=raw.stat().st_size)


def endpoint(model, profiles, time=18.5):
    selected = np.flatnonzero(profiles['time_s'] == time)
    if len(selected) != 1:
        raise ValueError('Require one actual saved pre-cold-blow endpoint')
    y = profiles['diagnostic_coordinates_NOT_OP'][selected[0]]
    d, p, m = model.evaluate(y, 3)
    material = model.c['materials']['SE']; xr = p['xr']
    surface = material['T_As_K']+(material['T_Ms_K']-material['T_As_K'])*xr
    drive = material['C_A_Pa_per_K']*(p['Tr']-surface)-m['sigma_r_Pa']
    worst = int(np.argmax(xr)); mass = model.c['solid_mass_kg']['SE']/model.n
    latent = mass*material['Delta_h_J_per_kg']*d[model.slices['phase_r']][worst]
    work = m['mechanical_r_W'][worst]
    other = d[model.slices['solid_r']][worst]-latent-work
    result = dict(time_s=time, zero_based_SE_cell=worst, SE_xM=float(xr[worst]),
        SE_temperature_K=float(p['Tr'][worst]), moving_reduced_surface_K=float(surface[worst]),
        SE_stress_MPa=float(m['sigma_r_Pa']/1e6), unloading_drive_MPa=float(drive[worst]/1e6),
        declared_drive_width_MPa=model.c['kinetics']['drive_width_r_Pa']/1e6,
        SE_xM_rate_per_s=float(d[model.slices['phase_r']][worst]),
        local_latent_power_W=float(latent), local_full_mechanical_power_W=float(work),
        local_elastic_inventory_rate_W=float(m['elastic_r_rate_W'][worst]),
        local_other_heat_power_W=float(other),
        surface_is_the_existing_reduced_closure_not_identified_Af=True,
        no_universal_phase_completion_gate_introduced=True)
    if m['sigma_r_Pa'] == 0:
        demand = mass*(material['cp_J_per_kgK']*(material['T_As_K']-p['Tr'][worst])
            +material['Delta_h_J_per_kg']*xr[worst])
        result.update(conditional_heat_to_xM0_at_declared_surface_intercept_J=float(demand),
            conditional_heat_scope='Same linear cp/latent law, zero stress, no external mechanical work; not a new Af or full-cycle prediction')
    return result, p, drive


def series(model, profiles):
    rows = []
    for y in profiles['diagnostic_coordinates_NOT_OP']:
        p = model.unpack(y); m = model.mechanics(p['xa'], p['xr'])
        rows.append([m['sigma_r_Pa']/1e6, p['xr'].max(), p['Tr'].mean(),
            m['elastic_a_J'].sum()+m['elastic_r_J'].sum(), *m['beam_position_interval_m'], p['Ta'].mean()])
    return np.asarray(rows)


def format_axes(axes):
    for ax in np.asarray(axes).ravel():
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', color='#DDDDDD', linewidth=.5)
        ax.tick_params(direction='out')


def stages(ax):
    for tick in (13.5, 15, 18.5):
        ax.axvline(tick, color='#999999', linewidth=.7, linestyle=':')
    ax.set_xlim(10, 20)
    ax.set_xticks([10, 13.5, 15, 18.5, 20], ['0', '3.5', '5', '8.5', '10'])


def save(fig, output, name):
    fig.savefig(output/(name+'.png'), dpi=300)
    fig.savefig(output/(name+'.pdf'))
    plt.close(fig)


def run(matrix_path, expected_sha, output):
    if sha256(matrix_path) != expected_sha:
        raise ValueError('Changed completed matrix review')
    matrix = read(matrix_path)
    if not matrix['collection_complete'] or output.exists():
        raise ValueError('Require a complete matrix and a new review directory')
    packets = {name: packet(name, matrix['arms'][name]) for name in ORDER}
    clocks = packets[ORDER[0]][1]['time_s']
    for _, profiles, _ in packets.values():
        np.testing.assert_array_equal(profiles['time_s'], clocks)
    endpoints = {name: endpoint(model, profiles)[0] for name, (model, profiles, _) in packets.items()}
    power = {name: matrix['arms'][name]['diagnostic_Eq10_W'] for name in ORDER}
    baseline = power[ORDER[0]]
    effects = dict(contact_at_sensible_W=power[ORDER[2]]-baseline,
        contact_at_sensible_percent=100*(power[ORDER[2]]/baseline-1),
        elastic_at_signed_W=power[ORDER[1]]-baseline,
        elastic_at_signed_percent=100*(power[ORDER[1]]/baseline-1),
        elastic_at_tensile_W=power[ORDER[3]]-power[ORDER[2]],
        elastic_at_tensile_percent=100*(power[ORDER[3]]/power[ORDER[2]]-1),
        joint_percent=100*(power[ORDER[3]]/baseline-1),
        interaction_W=power[ORDER[3]]-power[ORDER[2]]-power[ORDER[1]]+baseline)
    output.mkdir(parents=True)
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.labelsize': 11,
        'axes.titlesize': 11, 'legend.fontsize': 9, 'lines.linewidth': 1.6,
        'pdf.fonttype': 42, 'svg.fonttype': 'none', 'axes.unicode_minus': False})
    lines = {name: series(model, p) for name, (model, p, _) in packets.items()}
    fig, axes = plt.subplots(2, 1, figsize=(6.8, 6.0), layout='constrained')
    for name in PAIRS[0]:
        t = packets[name][1]['time_s']; selected = t >= 10
        style = '--' if name == ORDER[2] else '-'
        axes[0].plot(t[selected], lines[name][selected, 0], color=COLORS[name], linestyle=style, label=LABELS[name])
        axes[1].plot(t[selected], 1000*lines[name][selected, 4], color=COLORS[name], linestyle=style)
        if name == ORDER[2]:
            axes[1].fill_between(t[selected], 1000*lines[name][selected, 4], 1000*lines[name][selected, 5],
                color=COLORS[name], alpha=.22, label='Admissible slack interval\n(no unique stroke)')
    axes[0].set_ylabel('SE axial stress (MPa)'); axes[0].axhline(0, color='#777777', linewidth=.7)
    axes[0].set_title('(a) Contact boundary only; sensible-only control'); axes[0].legend(loc='upper right')
    axes[1].set_title('(b) Kinematic solution and set-valued slack interval')
    axes[1].set_ylabel('Admissible beam coordinate (mm)'); axes[1].set_xlabel('Time within cycle 2 (s)')
    axes[1].set_ylim(-.5, 20)
    axes[1].legend(loc='upper right')
    format_axes(axes)
    for ax in axes: stages(ax)
    save(fig, output, 'contact_boundary_C2')

    fig, axes = plt.subplots(2, 1, figsize=(6.8, 5.8), layout='constrained')
    for name in (ORDER[0], ORDER[1]):
        t = packets[name][1]['time_s']; selected = t >= 10
        axes[0].plot(t[selected], lines[name][selected, 3], color=COLORS[name],
            label=LABELS[name]+(' (implied only)' if name == ORDER[0] else ' (stored)'))
    axes[0].set_title('(a) Elastic energy at unchanged signed compatibility')
    axes[0].set_ylabel('SMA + SE elastic energy (J)'); axes[0].legend(loc='upper right')
    selected = clocks >= 10
    for column, label, color in ((6, 'SMA', '#0072B2'), (2, 'SE', '#D55E00')):
        delta = lines[ORDER[1]][:, column]-lines[ORDER[0]][:, column]
        axes[1].plot(clocks[selected], delta[selected], color=color, label=label)
    axes[1].axhline(0, color='#777777', linewidth=.7)
    axes[1].set_title('(b) Mean temperature: stored minus sensible-only')
    axes[1].set_ylabel('Mean temperature difference (K)'); axes[1].set_xlabel('Time within cycle 2 (s)')
    axes[1].legend(loc='lower right')
    format_axes(axes)
    for ax in axes: stages(ax)
    save(fig, output, 'elastic_storage_C2')

    fig, axes = plt.subplots(2, 2, figsize=(8.1, 5.9), layout='constrained')
    for col, pair in enumerate(PAIRS):
        inset = axes[1, col].inset_axes([.57, .40, .40, .52])
        for name in pair:
            model, profiles, _ = packets[name]; _, p, drive = endpoint(model, profiles)
            z = (np.arange(model.n)+.5)/model.n
            axes[0, col].plot(z, p['xr'], marker='o', markersize=3, color=COLORS[name], label=LABELS[name])
            axes[1, col].plot(z, drive/1e6, marker='o', markersize=3, color=COLORS[name])
            cold_end = z >= .7
            inset.plot(z[cold_end], drive[cold_end]/1000, marker='o', markersize=2, color=COLORS[name], linewidth=1)
        inset.set_xlim(.7, 1.); inset.set_xticks([.75, 1.]); inset.tick_params(labelsize=7)
        inset.set_title('Cold end (kPa)', fontsize=8, pad=3)
        inset.grid(axis='y', color='#DDDDDD', linewidth=.5)
        axes[0, col].set_title('(a) Contact only' if col == 0 else '(b) Storage at tensile boundary')
        axes[0, col].set_ylim(-.02, .42); axes[0, col].legend(loc='upper left')
        axes[1, col].axhline(0, color='#777777', linewidth=.7)
        axes[1, col].set_xlabel('SE cell position, z / L')
        for ax in axes[:, col]: ax.set_xlim(0, 1)
    axes[0, 0].set_ylabel('SE martensite fraction')
    axes[1, 0].set_ylabel('Reverse drive (MPa)')
    fig.suptitle('Actual pre-cold-blow endpoint, cycle 2 at 8.5 s; not a completion gate', fontsize=11)
    format_axes(axes); save(fig, output, 'SE_unload_surface_C2')
    figures = {p.name: dict(sha256=sha256(p), bytes=p.stat().st_size) for p in sorted(output.iterdir())}
    review = dict(schema='heatdrive_ecc_mechanical_effect_analysis_v1',
        matrix_path=str(matrix_path), matrix_sha256=expected_sha,
        reviewer_source_sha256=sha256(Path(__file__)), input_evidence={name: row[2] for name, row in packets.items()},
        observed_window=dict(cycles=[1, 2], seconds=[0, 20], fixed_cold_K=276.95,
            SE_mass_kg=packets[ORDER[0]][0].c['solid_mass_kg']['SE'], not_periodic_performance=True),
        transient_structural_effects=effects, actual_pre_cold_blow_snapshots=endpoints,
        conclusions=[
            'Both contact and solid-energy assumptions have measurable effects at unchanged inputs; this is not a parameter fit',
            'Removing compressive stress does not complete SE unloading; the cold-end residual increases in this C2 comparison',
            'A small positive reverse drive still produces unloading; do not describe the saved endpoint as exactly stopped',
            'The tensile cold end lies close to the moving reduced surface, below its full-austenite intercept; heat/work and material-surface definitions must be distinguished from kinetic prefactors',
            'The conditional local heat demand is not a heating recommendation, identified Af, required completion gate or prediction for a longer cycle',
            'No cold C2 result selects a final material law or qualifies outer solve, steady performance, pressure/pump work or Table4'],
        figures=figures, no_scientific_gate_added_or_relaxed=True, production_recovery_allowed=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False)
    write(output/'mechanical_effect_analysis.json', review)
    print(json.dumps(dict(output=str(output), analysis_sha256=sha256(output/'mechanical_effect_analysis.json'),
        transient_effects=effects, new_simulations=0, Table4_reproduction_claim=False)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('matrix', 'output'): parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--matrix-sha256', required=True)
    args = parser.parse_args(); run(args.matrix.resolve(), args.matrix_sha256, args.output.resolve())
