"""Bounded readback of completed component, control-volume and numerical tests."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance
from Reference_HeatDriveECC_ConservativeTransport import conductive_faces
from Reference_HeatDriveECC_TensileCaloric import reconstruct_ablation
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_HeatLimitedComponent import fixture
from Run_HeatDriveECC_MechanicalMatrix import read, write


ROOT = Path(__file__).resolve().parents[1]
INPUTS = {
    'component': (Path('<local-path>'),
        '6776A982EC75D7EB650F2B1FC23D196ACEED79E133B6984A8EC19834FB2F6827'),
    'step': (Path('<local-path>'),
        '95151B0C3F6F68565B4A38593E193AFE15019163874F2AFF4F8430A091FE0AB7'),
    'tolerance': (Path('<local-path>'),
        'C0DDE517D89CF911FA40EF7ABAE530F9D78589D8AD1BD87AC8D6E19BED65C542'),
    'steady': (ROOT/'outputs_storage_audit/caloric_restart_steady_20261117/round_storage_closeout/se21_fixed_cold_caloric_steady_fromC51_20261117_r2/continuation_execution.json',
        '4C9B7D13E2EE28756511281C0E998BF52F95B973A2D2E0BDA131EC4CEF075A84')}


def verified(path, expected):
    if sha256(path) != expected:
        raise ValueError('Changed input evidence: '+str(path))
    return read(path)


def profiles(path, expected):
    if sha256(path) != expected:
        raise ValueError('Changed bounded observations: '+str(path))
    with np.load(path, allow_pickle=False) as data:
        return {key: data[key].copy() for key in data.files}


def endpoint(data, clock):
    selected = np.flatnonzero(data['time_s'] == clock)
    if len(selected) != 1:
        raise ValueError('Need one exact actual stage endpoint; no retiming/interpolation')
    return data['diagnostic_coordinates_NOT_OP'][selected[0]]


def checked_ledger(row, terms, supplied, budget=1e-8):
    residual = float(sum(row[key] for key in terms)-row[supplied])
    if not np.isfinite(residual) or abs(residual) > budget:
        raise ValueError('Declared endpoint control-volume budget failed')
    row['endpoint_balance_residual_J'] = residual
    return row


def sma_half(model, first, last, duration, heating):
    """Use only the active circuit and explicitly shared sink bodies."""
    delta = last-first; s, c = model.slices, model.c
    ledger = delta[s['ledgers']]
    exchanger = 'shex' if heating else 'hhex_a'
    water = sum(float(delta[s[name]].sum()) for name in ('bed_a', exchanger, 'water_chambers'))
    water += float(delta[s['buffer_H']][0])
    latent = c['solid_mass_kg']['SMA']*c['materials']['SMA']['Delta_h_J_per_kg']*float(delta[s['phase_a']].mean())
    leak = c['chex_leak_UA_W_K']*(c['ambient_K']-c['cold_reservoir_K'])*duration
    row = dict(active_water_storage_change_J=water,
        SMA_sensible_storage_change_J=float(delta[s['solid_a']].sum()),
        SMA_chemical_storage_change_J=-latent, minus_SMA_mechanical_work_J=-float(ledger[5]),
        shared_bus_storage_change_J=float(delta[s['bus_E']][0 if heating else 1]),
        inactive_SE_HHEX_storage_change_J=0. if heating else float(delta[s['hhex_r']].sum()),
        external_heat_J=float(ledger[0] if heating else ledger[1]-leak))
    terms = tuple(key for key in row if key != 'external_heat_J')
    return checked_ledger(row, terms, 'external_heat_J')


def se_dwell(model, first, last):
    delta = last-first; s, c = model.slices, model.c
    latent = c['solid_mass_kg']['SE']*c['materials']['SE']['Delta_h_J_per_kg']*float(delta[s['phase_r']].mean())
    row = dict(SE_sensible_storage_change_J=float(delta[s['solid_r']].sum()),
        resident_fluid_storage_change_J=float(delta[s['bed_r']].sum()),
        SE_chemical_storage_change_J=-latent, minus_SE_mechanical_work_J=-float(delta[s['ledgers']][6]),
        external_heat_J=0.)
    return checked_ledger(row, tuple(key for key in row if key != 'external_heat_J'), 'external_heat_J')


def actual_heat_partition(evidence):
    execution = verified(Path(evidence['execution_path']), evidence['execution_sha256'])
    data = profiles(Path(evidence['raw_path']), evidence['raw_sha256'])
    model = reconstruct_ablation(execution['network_contract'])
    state = endpoint(data, 18.5); derivative, p, mechanical = model.evaluate(state, 3)
    c, s = model.c, model.slices; cell = 20; item = model.components['bed_r']
    faces = conductive_faces(p['Tr'], c['materials']['SE']['k_W_per_mK']*item['solid_area_m2']/(item['length_m']/model.n))
    axial = float((faces[:-1]-faces[1:])[cell])
    fluid = float(c['se_natural_h_W_m2K']*item['surface_m2']/model.n*(p['T']['bed_r'][cell]-p['Tr'][cell]))
    latent = c['solid_mass_kg']['SE']/model.n*c['materials']['SE']['Delta_h_J_per_kg']*derivative[s['phase_r']][cell]
    reconstructed = float(derivative[s['solid_r']][cell]-latent-mechanical['mechanical_r_W'][cell])
    if abs(axial+fluid-reconstructed) > 1e-10 or mechanical['sigma_r_Pa'] != 0:
        raise ValueError('Actual zero-force thermal partition changed')
    return dict(time_s=18.5, zero_based_SE_cell=cell, resident_fluid_to_solid_W=fluid,
        axial_solid_conduction_W=axial, other_heat_W=reconstructed,
        resident_fluid_temperature_K=float(p['T']['bed_r'][cell]),
        resident_fluid_fraction=fluid/reconstructed,
        scope='Internal exchanges in the actual C2 snapshot, not free external system heat')


def c92_ledgers(record):
    model = reconstruct(record['network_contract'])
    path = Path('<local-path>')
    data = profiles(path, 'CE293B8B6D08279A2F116861A4F4832225A8EB32B50BDB57408FF95484110344')
    rows, dwells = [], []
    for cycle in range(83, 93):
        begin = (cycle-1)*10.
        first, middle, last = [endpoint(data, begin+offset) for offset in (0., 5., 10.)]
        for heating, left, right in ((True, first, middle), (False, middle, last)):
            rows.append(dict(cycle=cycle, half='heating' if heating else 'cooling',
                **sma_half(model, left, right, 5., heating)))
        for stage, offset in ((1, 0.), (3, 5.)):
            dwells.append(dict(cycle=cycle, stage=stage, start_s=begin+offset,
                **se_dwell(model, endpoint(data, begin+offset), endpoint(data, begin+offset+3.5))))
    first, last = endpoint(data, 820.), endpoint(data, 920.)
    delta = last-first; s, c = model.slices, model.c; ledger = delta[s['ledgers']]
    reaction = float(delta[s['cold_reservoir_heat']][0]); sensor = float(ledger[7])
    fluid_change = float(delta[s['chex']].sum()); bus_change = float(delta[s['bus_E']][2])
    leak = c['chex_leak_UA_W_K']*(c['ambient_K']-c['cold_reservoir_K'])*100.
    advective = reaction+sensor+leak-fluid_change-bus_change
    cold = dict(actual_window_s=[820., 920.], actual_cycles=[83, 92], duration_s=100.,
        mass_basis_SE_kg=c['solid_mass_kg']['SE'], external_cold_heat_J=reaction,
        CHEX_fluid_storage_change_J=fluid_change, cold_bus_storage_change_J=bus_change,
        sensor_link_heat_J=sensor, declared_leak_J=leak, endpoint_advective_heat_J=float(advective),
        legacy_Gauss_advective_heat_J=float(record['metric_window']['caloric_advective_power_W']*100.),
        legacy_nominal_cp_Eq10_heat_J=float(record['metric_window']['Eq10_power_W']*100.),
        SHEX_net_source_heat_J=float(ledger[0]), boundary_thermal_COP=reaction/float(ledger[0]),
        pump_electrical_or_full_system_COP_qualified=False,
        derivative_scope='Declared constant-density caloric graph only, not full-EOS pipe/wall/pump equivalence')
    return rows, dwells, cold, dict(path=str(path), sha256=sha256(path))


def save(fig, output, name):
    for extension in ('png', 'svg'):
        fig.savefig(output/(name+'.'+extension), dpi=300)
    plt.close(fig)


def format_axes(axes):
    for ax in np.asarray(axes).ravel():
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', color='#DDDDDD', linewidth=.5)
        ax.tick_params(direction='out')


def figures(output, component, raw, q0, rows, cold, numerical):
    colors = ('#222222', '#0072B2', '#009E73', '#D55E00')
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.labelsize': 11,
        'axes.titlesize': 11, 'legend.fontsize': 9, 'lines.linewidth': 1.6,
        'svg.fonttype': 'none', 'axes.unicode_minus': False})
    cases, times, values = component['cases'], raw['time_s'], raw['physical_coordinates']
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.7), layout='constrained')
    for factor, color in zip(component['heat_factors'], colors):
        index = next(i for i, row in enumerate(cases) if row['rate_factor'] == 1 and row['heat_factor'] == factor)
        axes[0].plot(times, values[index, :, 0], color=color, label=f'Q / Q* = {factor:g}')
    reference = next(i for i, row in enumerate(cases) if row['rate_factor'] == row['heat_factor'] == 1)
    for factor, color in ((.25, colors[1]), (4., colors[3])):
        index = next(i for i, row in enumerate(cases) if row['rate_factor'] == factor and row['heat_factor'] == 1)
        axes[1].plot(times[1:], 1e5*(values[index, 1:, 0]-values[reference, 1:, 0]), color=color, label=f'k / k* = {factor:g}')
    axes[0].set_title('(a) Heat intervention at fixed rate')
    axes[0].set_ylabel('SE martensite fraction'); axes[0].set_xlabel('Component time (s)')
    axes[0].legend(loc='lower left'); axes[0].set_xlim(0, 3.5)
    axes[1].set_title('(b) Rate intervention at fixed heat')
    axes[1].set_ylabel('Phase difference from k* (x 10^-5)')
    axes[1].set_xlabel('Component time (s, logarithmic)'); axes[1].set_xscale('log')
    axes[1].set_xlim(times[1], times[-1]); axes[1].axhline(0, color='#777777', linewidth=.7)
    axes[1].legend(); format_axes(axes)
    fig.suptitle(f'Independent zero-force cell; Q* = {q0:.4f} W, not whole-cycle heating', fontsize=11)
    save(fig, output, 'component_heat_vs_rate')

    heating = [row for row in rows if row['half'] == 'heating']
    keys = ('active_water_storage_change_J', 'SMA_sensible_storage_change_J',
        'SMA_chemical_storage_change_J', 'minus_SMA_mechanical_work_J', 'shared_bus_storage_change_J')
    amounts = [np.mean([row[key] for row in heating])/1000 for key in keys]
    fig, axes = plt.subplots(2, 1, figsize=(7.4, 6.3), layout='constrained')
    names = ['Resident water + chambers', 'SMA sensible storage', 'SMA chemical storage',
        'Minus SMA mechanical work', 'SHEX bus storage']
    axes[0].barh(names, amounts, color=[colors[1], colors[2], colors[2], colors[3], '#999999'])
    for j, amount in enumerate(amounts):
        label = f'{amount:.3f}' if abs(amount) >= .05 else f'{1000*amount:.3f} J'
        tiny = abs(amount) < .05
        left = amount >= 0 or tiny
        axes[0].annotate(label, xy=(0. if tiny else amount, j), xytext=(5 if left else -5, 0),
            textcoords='offset points', va='center', ha='left' if left else 'right', fontsize=9)
    axes[0].set_xlim(min(-.25, min(amounts)-.4), max(amounts)+1.)
    axes[0].invert_yaxis(); axes[0].axvline(0, color='#777777', linewidth=.7)
    axes[0].set_xlabel('Signed heat allocation (kJ per heating half-cycle)')
    supplied = np.mean([row['external_heat_J'] for row in heating])/1000
    axes[0].set_title(f'(a) C83-C92 mean source allocation; total = {supplied:.3f} kJ')
    cold_values = [cold[key]/100 for key in ('external_cold_heat_J', 'endpoint_advective_heat_J', 'legacy_nominal_cp_Eq10_heat_J')]
    labels = ['External cold-source reaction', 'Endpoint-derived advective enthalpy', 'Nominal-cp Eq. 10 diagnostic']
    axes[1].barh(labels, cold_values, color=[colors[1], colors[2], colors[3]])
    for j, amount in enumerate(cold_values):
        axes[1].text(amount+.08, j, f'{amount:.6f}', va='center', fontsize=9)
    axes[1].set_xlim(0, 12.7); axes[1].invert_yaxis()
    axes[1].set_title('(b) Same 820-920 s window; distinct metric definitions')
    axes[1].set_xlabel('Mean heat rate (W)'); format_axes(axes)
    save(fig, output, 'C92_control_volume_heat_allocation')

    fig, axes = plt.subplots(1, 2, figsize=(8.4, 3.9), layout='constrained')
    differences = numerical['adjacent_tolerance_comparisons']
    axes[0].semilogy([0, 1], [row['same_phase_temperature_max_K'] for row in differences], marker='o', color=colors[1])
    axes[0].set_xticks([0, 1], ['1e-8 vs 1e-9', '1e-9 vs 1e-10'])
    axes[0].set_xlabel('Adjacent rtol levels; all atol scaled equally')
    axes[0].set_ylabel('Maximum sampled temperature\ndifference (K)')
    axes[0].set_title('(a) Same intact C92 initial state')
    axes[0].set_xlim(-.25, 1.25)
    for key, color, label in (('Gauss5_cold_boundary', colors[3], 'Dense-output Gauss 5'),
                              ('RK_cold_boundary', colors[2], 'Actual RK stage weights')):
        errors = [abs(row[key]['metric_minus_endpoint_advective_J']) for row in numerical['metric_arms']]
        axes[1].semilogy([0, 1, 2], errors, marker='o', color=color, label=label)
    axes[1].set_xticks([0, 1, 2], ['1e-8', '1e-9', '1e-10'])
    axes[1].set_xlabel('rtol; maximum step 0.005 s')
    axes[1].set_ylabel('CHEX metric / endpoint discrepancy (J)')
    axes[1].set_title('(b) Integral-operator consistency')
    axes[1].legend(loc='center right'); format_axes(axes)
    save(fig, output, 'C93_temporal_and_flux_operator')


def run(output):
    if output.exists(): raise FileExistsError('Never overwrite a physical readback or figure epoch')
    records = {name: verified(*value) for name, value in INPUTS.items()}
    if not all(record['collection_complete'] for record in records.values()):
        raise ValueError('Require completed experiments, not failed or partial packets')
    _, q0, component_inputs = fixture()
    component = records['component']; raw_path = INPUTS['component'][0].with_name(component['raw']['file'])
    raw = profiles(raw_path, component['raw']['sha256'])
    partition = actual_heat_partition(component_inputs['source_raw_evidence'])
    rows, dwells, cold, steady_raw = c92_ledgers(records['steady'])
    step, tolerance = records['step'], records['tolerance']
    numerical_raw = []
    for name in ('step', 'tolerance'):
        for arm, row in records[name]['arms'].items():
            data = profiles(Path(row['raw_path']), row['raw_sha256'])
            numerical_raw.append(dict(study=name, arm=arm, path=row['raw_path'], sha256=row['raw_sha256'],
                arrays={key: list(value.shape) for key, value in data.items()}))
    metric_arms = [step['arms']['step_0.005'], tolerance['arms']['0.1'], tolerance['arms']['0.01']]
    numerical = dict(adjacent_tolerance_comparisons=[tolerance['arms'][scale]['same_clock_numerical_difference_not_periodicity']
        for scale in ('0.1', '0.01')], metric_arms=metric_arms,
        local_steps=[step['arms']['step_0.005']['accepted_steps']-records['steady']['result']['accepted_steps']]
            +[tolerance['arms'][scale]['local_accepted_steps'] for scale in ('0.1', '0.01')],
        observer_actual_accepted_path_bit_identical=step['original_driver_observer_all_accepted_trajectory_bit_identical'],
        caveat='Observed local temporal differences, not fixed-step order, spatial convergence or new ten-cycle qualification')
    provenance = execution_provenance((Path(__file__).name, 'Run_HeatDriveECC_HeatLimitedComponent.py',
        'Reference_HeatDriveECC_TensileCaloric.py', 'Run_HeatDriveECC_MechanicalMatrix.py'))
    output.mkdir(parents=True)
    figures(output, component, raw, q0, rows, cold, numerical)
    for name, table in (('SMA_half_cycle_control_volumes.csv', rows), ('SE_inactive_control_volumes.csv', dwells)):
        with (output/name).open('x', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(table[0])); writer.writeheader(); writer.writerows(table)
    report = dict(schema='heatdrive_ecc_heat_limited_boundary_review_v1', **provenance, collection_complete=True,
        reviewer_source_sha256=sha256(Path(__file__)), new_simulations=0,
        inputs={name: dict(path=str(path), sha256=digest) for name, (path, digest) in INPUTS.items()},
        component_raw=dict(path=str(raw_path), sha256=sha256(raw_path)), steady_raw=steady_raw, numerical_raw=numerical_raw,
        actual_C2_heat_partition=partition, C92_cold_boundary=cold,
        SMA_mean_halves={half: {key: float(np.mean([row[key] for row in rows if row['half'] == half]))
            for key in rows[0] if key not in ('cycle', 'half')} for half in ('heating', 'cooling')},
        SMA_half_cycle_max_balance_residual_J=max(abs(row['endpoint_balance_residual_J']) for row in rows),
        SE_inactive_max_balance_residual_J=max(abs(row['endpoint_balance_residual_J']) for row in dwells),
        numerical_summary=numerical,
        component_rate_factor_16x_phase_spread=component['fixed_heat_rate_factor_16x_final_phase_spread'],
        component_heat_factor_0_to_2_phase_spread=component['fixed_rate_heat_factors_0_to_2_final_phase_spread'],
        figures={path.name: dict(sha256=sha256(path), bytes=path.stat().st_size)
            for path in sorted(output.iterdir()) if path.suffix in ('.png', '.svg')},
        conclusions=[
            'Within this isolated same-law component, available heat dominates the tested reverse-rate prefactor range; this is not whole-system causal identification',
            'The actual C2 endpoint heat is supplied mostly by resident fluid, not a free external heater',
            'Declared C92 SMA active loops and flow-off SE solid/resident-fluid control volumes close without adding an unobserved external heat source',
            'Nominal-cp Eq10, actual enthalpy transport and external cold-source reaction are distinct, explicitly windowed metrics',
            'A dense-output quadrature discrepancy must not be compared directly with a physical RK discrete invariant budget',
            'Tighter error controls resolve local temporal differences; no fixed-step order, spatial or current hardware/material qualification follows',
            'Next structural experiments must distinguish resident inventory and recuperation effects from rate tuning; do not promote transient contact arms by SCP proximity'],
        no_physics_or_scientific_budget_changed=True, production_recovery_allowed=False,
        outer_solve_eligible=False, Table4_reproduction_claim=False)
    write(output/'heat_limited_boundary_review.json', report)
    print(json.dumps(dict(output=str(output), review_sha256=sha256(output/'heat_limited_boundary_review.json'),
        new_simulations=0, SMA_half_max_residual_J=report['SMA_half_cycle_max_balance_residual_J'],
        SE_dwell_max_residual_J=report['SE_inactive_max_balance_residual_J'], Table4_reproduction_claim=False)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args().output.resolve())
