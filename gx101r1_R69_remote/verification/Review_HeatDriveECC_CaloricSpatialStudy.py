"""Re-read the five accepted fixed-Tc windows and make scoped comparison figures."""
import argparse
import csv
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import read_checkpoint
from HeatDriveECC_CaloricPeriodicity import observed_cycle, observed_drift
from HeatDriveECC_ProgrammedReservoir import ReservoirProgram
from Reference_HeatDriveECC_ConservativeTransport import advective_faces
from Review_HeatDriveECC_CurrentCaloric import independent_energy
from Review_HeatDriveECC_ReservoirBracket import axes_style, exact, save
from Run_HeatDriveECC_CaloricBoundaryPoint import saved_budget, thermal_pair_pass
from Run_HeatDriveECC_CaloricSpatialStudy import C101, PLAN, RECOVERY, spatial_contract, verify_arm_history
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write
from Run_HeatDriveECC_ProgrammedCycle import cold_endpoint
from Run_HeatDriveECC_ReservoirBracket import verified


def journal(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def verify_file(root, member, name):
    path = root/name
    if Path(member['path']).resolve() != path.resolve() or sha256(path) != member['sha256']:
        raise ValueError('Changed arm evidence: '+str(path))
    return path


def endpoint_inventory(model, start, stop):
    """Export measured storage terms; do not infer a missing port or pump power."""
    s, c = model.slices, model.c
    d = stop-start
    changes = {name: float(d[s[name]].sum()) for name in model.components}
    for name, material, suffix in (('solid_a', 'SMA', 'a'), ('solid_r', 'SE', 'r')):
        changes[name] = float(d[s[name]].sum())
        changes[name+'_chemical'] = float(-c['solid_mass_kg'][material]*c['materials'][material]['Delta_h_J_per_kg']
            *d[s['phase_'+suffix]].mean())
    for group, labels in (('buffer_H', ('SMA_compensator', 'SE_hot_buffer', 'SE_cold_buffer')),
                          ('bus_E', ('SHEX_wall', 'HHEX_wall', 'CHEX_wall', 'CHEX_load_sensor')),
                          ('water_chambers', ('SMA_pressure_chamber', 'SMA_return_chamber'))):
        changes.update(zip(labels, map(float, d[s[group]])))
    external = dict(hot_source_J=float(d[s['ledgers']][0]), ambient_including_leak_J=float(d[s['ledgers']][1]),
        applied_sensor_load_J=float(d[s['ledgers']][2]), cold_reservoir_J=float(d[s['cold_reservoir_heat']][0]))
    return dict(storage_change_J=changes, external_heat_J=external,
        storage_minus_external_J=math.fsum(changes.values())-math.fsum(external.values()),
        internal_mechanical_work_exchange_J=float(d[s['ledgers']][5:7].sum()),
        SE_buffer_mass_changes_kg=d[s['buffer_mass_change']].tolist(), pump_work_not_in_caloric_graph=True)


def checked_arm(name, model, root, execution, plan, prefix):
    arm = execution['arms'][name]
    if read(root/'arm_execution.json') != arm: raise ValueError('Arm has a conflicting terminal report')
    seal = verified(root/'arm_contract.json', arm['arm_contract_sha256'])
    if (seal['plan_sha256'] != execution['plan_sha256'] or seal['compiled_build_sha256'] != execution['build_sha256']
            or seal['cold_contract_sha256'] != arm['cold_contract_sha256']
            or model.c != verified(root/'cold_contract.json', seal['cold_contract_sha256'])):
        raise ValueError('Arm physical contract changed')
    cp = arm['latest_checkpoint']; obs = arm['bounded_observations']
    path = verify_file(root, cp, 'latest_cycle_checkpoint.npz')
    state, meta = read_checkpoint(path, model, arm['arm_contract_sha256'], cp['sha256'])
    with np.load(verify_file(root, obs, 'stage_ends_and_final_two_cycles_NOT_OP.npz'), allow_pickle=False) as data:
        raw = {k: data[k].copy() for k in data.files}
    np.testing.assert_array_equal(state['state'], exact(raw, state['time_s']))
    if prefix:
        source = seal['same_arm_inherited_checkpoint']
        if source != prefix[-1]['latest_checkpoint'] or meta['origin']['same_arm_recovery_checkpoint_sha256'] != source['sha256']:
            raise ValueError('Start and continuing checkpoint lineage differ')
    rows = prefix+journal(root/'cycles.jsonl')
    period = sum(model.c['stage_durations_s']); count = arm['completed_cycles']
    verify_arm_history(rows, count, period)
    if (meta['origin']['arm'] != name or state['completed_cycles'] != count or rows[-1] != arm['last_cycle']
            or state['accepted_steps'] != sum(r['local_accepted_steps'] for r in rows)
            or state['RHS_evaluations'] != sum(r['local_RHS_calls'] for r in rows)):
        raise ValueError('Latest state, reported count and actual journal differ')
    tail = rows[-plan['metric_cycles']:]; window = arm['metric_window']
    a, b = window['actual_window_s']; y0, y1 = exact(raw, a), exact(raw, b)
    if (window['cycles'] != [tail[0]['cycle'], tail[-1]['cycle']] or a != tail[0]['actual_start_time_s']
            or b != state['time_s'] or not all(thermal_pair_pass(r['sampled_drift'], r['phase_interpolant_comparison']) for r in tail)):
        raise ValueError('The asserted periodic metric window differs from the recorded actual window')
    measured = np.array([r['integrated_metrics_Gauss5'] for r in tail])
    duration = b-a; integrals = [math.fsum(col) for col in measured.T]
    eq9 = (integrals[0]-integrals[1])/duration; eq10 = integrals[2]/duration
    mass = model.c['solid_mass_kg']['SE']*1000.
    np.testing.assert_allclose([eq9, eq10, eq10/mass, integrals[3]/duration],
        [window[k] for k in ('Eq9_outlet_lift_K', 'Eq10_nominal_cp_W', 'Eq10_SCP_W_g', 'caloric_advective_W')], rtol=0, atol=1e-11)
    if mass != window['mass_basis_SE_g']: raise ValueError('SE reference mass changed')
    program = ReservoirProgram(0., period, plan['fixed_Tc_K'], plan['fixed_Tc_K'], model.bus_capacity[2])
    cv = cold_endpoint(model, program, y0, y1, a, b, integrals[3])
    np.testing.assert_allclose(list(cv.values()), list(window['CHEX_endpoint_heat'].values()), rtol=0, atol=1e-9)
    grid = [observed_cycle(model, raw['time_s'], raw['diagnostic_coordinates_NOT_OP'], end) for end in (b-period, b)]
    observed = observed_drift(model, *grid)
    if observed != rows[-1]['sampled_drift']: raise ValueError('Saved terminal sample statistics differ from the journal')
    budget = saved_budget(model, raw['diagnostic_coordinates_NOT_OP'], independent_energy(model, model.initial_state()))
    return raw, dict(window=window, terminal_sampled_drift=observed, checkpoint=cp, observation=obs,
        sampled_budget=budget, maximum_terminal_window_phase_pair=max(r['phase_interpolant_comparison']['max_phase_difference'] for r in tail),
        maximum_terminal_window_signed_buffer_error_kg=max(r['actual_signed_buffer_mass_max_error_kg'] for r in tail),
        storage_and_external_ledger=endpoint_inventory(model, y0, y1),
        equivalent_arms_or_Simulink_OP=False, fresh_cycles_total=count,
        integrated_step_phase_pairs_read_from_original_accepted_journal=True,
        nonzero_checkpoint_remainders=int(np.count_nonzero(state['summation_remainder'])),
        journal_sha256=sha256(root/'cycles.jsonl'), integrated_cycle_wall_s=math.fsum(r['wall_seconds'] for r in rows),
        terminal_arm_execution_sha256=sha256(root/'arm_execution.json'))


def cold_blow(model, raw, end):
    rows = []
    for t, y in zip(raw['time_s'], raw['diagnostic_coordinates_NOT_OP']):
        # The state is continuous at opening; take the active side of the flux map.
        if not end-1.5 <= t <= end: continue
        p = model.unpack(y); c = model.c
        h = p['h']; inlet = p['buffer_h'][1]; mr = c['mass_flow_kg_s']['SE']
        face = advective_faces(h['bed_r'], mr, inlet, inlet, order=c['advection_order'], limiter='MC')[-1]
        face_T = model.fluids['SE'].temperature(face/mr)
        rows.append((float(t-(end-1.5)), float(face_T), float(p['T']['chex'][0]), float(mr*h['chex'][0]-face)))
    if len(rows) != 31: raise ValueError('Require actual 50 ms measurements of the final cold blow')
    return np.array(rows)


def table(path, data):
    with path.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0])); writer.writeheader(); writer.writerows(data)


def emit_figures(output, summary, profiles):
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 9, 'svg.fonttype': 'none'})
    styles = {1: dict(color='#246295', marker='o', linestyle='--'), 2: dict(color='#A04E29', marker='s', linestyle='-')}
    fig, axs = plt.subplots(1, 2, figsize=(7.4, 3.0), layout='constrained')
    for order, label in ((1, 'Donor-cell'), (2, 'MC-limited')):
        cases = sorted((row for row in summary if row['flux_order'] == order), key=lambda r: r['cells'])
        for ax, key in zip(axs, ('Eq9_K', 'nominal_SCP_W_g')):
            ax.plot([r['cells'] for r in cases], [r[key] for r in cases], label=label, **styles[order])
    axs[0].axhline(0., color='#666666', lw=.7)
    axs[0].set_ylabel('(a) Outlet lift, Eq. 9 (K)'); axs[1].set_ylabel('(b) Nominal SCP (W/g active SE)')
    for ax in axs: ax.set(xlabel='Cells per bed', xticks=[21, 42, 84], xlim=(16, 89))
    axs[0].legend(frameon=False, loc='center right', bbox_to_anchor=(1., .63))
    fig.suptitle('Fixed cold reservoir: 304.065974 K | simulated 10-cycle means')
    axes_style(axs); save(fig, output, 'spatial_flux_comparison')
    fig, axs = plt.subplots(1, 2, figsize=(7.4, 3.0), layout='constrained')
    for order, name, label in ((1, 'donor21', 'Donor-cell'), (2, 'mc21', 'MC-limited')):
        t, inlet, _, power = profiles[name].T
        partial = styles[order].copy(); partial.update(markevery=5, ms=3.2)
        axs[0].plot(t, inlet, label=label, **partial); axs[1].plot(t, power, **partial)
    axs[0].set_ylabel('(a) SE exit-face temperature (K)'); axs[1].set_ylabel('(b) CHEX advective heat gain (W)')
    for ax in axs: ax.set(xlabel='Time after cold-blow opening (s)', xlim=(-.035, 1.535), xticks=np.arange(7)*.25)
    axs[0].legend(frameon=False); axes_style(axs)
    fig.suptitle('Last accepted cycle | same 21-cell grid and fixed reservoir')
    save(fig, output, 'same_grid_cold_blow')


def review(execution_path, digest, output):
    run = verified(execution_path, digest); plan = verified(PLAN, run['plan_sha256'])
    if not run['all_arms_thermal_periodic'] or run['failures'] or run['engineering_pressure_pump_and_Table4_qualified']:
        raise ValueError('Need all planned periodic thermal arms but no engineering release')
    base = verified(C101/'ambient_Tc_contract.json', plan['ambient_contract_sha256'])
    clearance = verified(execution_path.parent/'C48_recovery_clearance.json', run['recovery_clearance_sha256'])
    if sha256(RECOVERY) != clearance['recovery_plan_sha256']: raise ValueError('The recovery clearance changed')
    old = Path(clearance['source'])
    prior = old/'donor21/cycles.jsonl'
    if sha256(prior) != clearance['recover_arm']['journal_sha256']: raise ValueError('Original donor history changed')
    checked, profiles, rows = {}, {}, []
    for name, cells, order in plan['arms']:
        model = reconstruct(spatial_contract(base, cells, order, plan['fixed_Tc_K']))
        root = (old if name == 'mc84' else execution_path.parent)/name
        raw, result = checked_arm(name, model, root, run, plan, journal(prior) if name == 'donor21' else [])
        checked[name] = result
        window = result['window']
        profiles[name] = cold_blow(model, raw, window['actual_window_s'][1])
        rows.append(dict(arm=name, cells=cells, flux_order=order, first_cycle=window['cycles'][0], last_cycle=window['cycles'][1],
            Eq9_K=window['Eq9_outlet_lift_K'], nominal_SCP_W_g=window['Eq10_SCP_W_g'],
            nominal_Eq10_W=window['Eq10_nominal_cp_W'], advective_W=window['caloric_advective_W'],
            external_cold_reservoir_W=window['cold_source_boundary_W'], cold_CV_endpoint_minus_integral_J=
            -window['CHEX_endpoint_heat']['metric_minus_endpoint_advective_J']))
    data = {r['arm']: r for r in rows}
    effects = {}
    for label, low, high in (('donor_mesh_21_to_42', 'donor21', 'donor42'), ('MC_mesh_21_to_42', 'mc21', 'mc42'),
            ('MC_mesh_42_to_84', 'mc42', 'mc84'), ('advection_at_21', 'donor21', 'mc21'), ('advection_at_42', 'donor42', 'mc42')):
        effects[label] = {key: data[high][key]-data[low][key] for key in ('Eq9_K', 'nominal_SCP_W_g', 'advective_W')}
    output.mkdir(parents=True)
    table(output/'fixed_Tc_five_arm_metrics.csv', sorted(rows, key=lambda r: (r['flux_order'], r['cells'])))
    table(output/'actual_last_cold_blow.csv', [dict(arm=name, time_after_cold_blow_s=t, SE_face_T_K=tface,
        CHEX_exit_T_K=texit, net_advective_gain_W=q) for name, profile in profiles.items() for t, tface, texit, q in profile])
    emit_figures(output, rows, profiles)
    figures = {p.name: sha256(p) for p in sorted(output.iterdir())}
    report = dict(schema='heatdrive_ecc_spatial_readback_v1', execution_path=str(execution_path), execution_sha256=digest,
        independent_endpoint_and_journal_readback=checked, contrasts_at_same_fixed_Tc=effects,
        plot_and_table_sha256=figures, full_EOS_or_measured_hardware_qualification=False,
        numerical_order_inferred=False, Eq9_zero_lift_or_qualified_outer_solve=False, strict_paired_Table4=False)
    write(output/'spatial_readback.json', report)
    print(json.dumps(dict(readback_path=str(output/'spatial_readback.json'), contrasts=effects, figures=figures)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    review(args.execution, args.sha256, args.output)
