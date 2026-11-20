"""Separate measured common force, conditional heat feasibility and early-release replay."""
import argparse
from pathlib import Path
from types import SimpleNamespace

import fitz
import h5py
import numpy as np

from Analyze_HeatDriveECC_ComponentStressMapping import read_image
from Analyze_HeatDriveECC_CoupledCVBalance import signal
from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Review_HeatDriveECC_SECompliantCycle import PISTON, SE_INLETS, check_producer, scalar
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, verify_protected


N = 21
DT = .001
A, B = 5000, 8499
REPLAY_SUBSTEPS = (1, 4)
COMPONENT_PROFILE_NAMES = ('temperature_prescribed_no_latent_feedback',
                           'conserve_sensible_and_latent_left_heat', 'conserve_sensible_and_latent_right_heat')
MAT_FIELDS = ('T_As_K', 'T_Ms_K', 'C_A_Pa_per_K', 'C_M_Pa_per_K', 'E_m_Pa', 'epsilon_T', 'rho_kg_per_m3',
              'cp_J_per_kgK', 'Delta_h_J_per_kg')
RATE_FIELDS = ('rate_r_stage3_unload_1_per_s', 'max_rate_1_per_s', 'drive_width_r_Pa',
               'phase_front_smoothing_1_per_s', 'se_unload_assist_Pa', 'se_unloading_work_J_per_kg')
GEOMETRY = ('S_a_m2', 'S_r_m2', 'L_a_m', 'L_r_m')
SIG = dict(xa='xM_SMA_21', x='xM_SE_21', temp='SE_T_21_K', sa='sigma_SMA_21_Pa', sr='sigma_SE_21_Pa',
           ea='epsilon_SMA_21', er='epsilon_SE_21', drive='drive_SE_21_Pa', rate='rate_xM_SE_21_per_s',
           q='Q_SE_constitutive_21_W')


def native_case(d, t):
    q, temp = (signal(d, k) for k in ('ECC_constitutive21_output', 'SE_Tx21_internal'))
    if q.shape != (10001, 252) or temp.shape != (10001, N):
        raise ValueError('Require the known logged native constitutive channel layout')
    groups = {k: q[A:B+1, i*N:(i+1)*N] for k, i in
              dict(xa=2, x=3, sa=4, sr=5, ea=6, er=7, drive=9, rate=11, q=1).items()}
    groups.update(temp=temp[A:B+1], time=t[A:B+1], options=d['options'],
                  observed_mass_flow_kg_s=np.column_stack([signal(d, k)[A:B+1, 0] for k in SE_INLETS]),
                  piston_velocity_m_s=scalar(d, PISTON, 'v', 'm/s')[A:B+1])
    return groups


def c200_cases(path):
    def values(group, keys):
        return {k: float(group[k][()].item()) for k in keys}
    with h5py.File(path, 'r') as h:
        p, opts = h['physical'], h['options']
        if (p['time_s'].shape != (1, 2000001) or any(p[k].shape != (N, 2000001) for k in SIG.values())
                or float(h['provenance/fixed_step_s'][()].item()) != DT
                or opts['schedule/stage_durations_s'][()].ravel().tolist() != [3.5, 1.5, 3.5, 1.5]):
            raise ValueError('Unexpected C200 native grid or fields')
        o = dict(geometry=values(opts['geometry'], GEOMETRY), constitutive=values(opts['constitutive'], RATE_FIELDS),
                 material={k: values(opts['material/'+k], MAT_FIELDS) for k in ('SMA', 'SE')})
        for cycle in range(191, 201):
            a, b = (cycle-1)*10000+A, (cycle-1)*10000+B
            view = slice(a, b+1)
            if not (p['stage_id'][0, view] == 3).all():
                raise ValueError('Frozen time window is not strictly prior to stage 4')
            d = {k: p[tag][:, view].T for k, tag in SIG.items()}
            yield cycle, dict(d, time=p['time_s'][0, view], options=o, piston_velocity_m_s=None,
                observed_mass_flow_kg_s=np.column_stack([p[k][0, view] for k in
                                                          ('mdot_SE_stage2_in_kgps', 'mdot_SE_stage4_in_kgps')]))


def material_scales(options):
    g, a, r = (options['geometry'], options['material']['SMA'], options['material']['SE'])
    c = options['constitutive']
    if (any(c[k] != 0. for k in RATE_FIELDS[3:]) or not r['T_As_K'] > r['T_Ms_K']
            or min(c[k] for k in RATE_FIELDS[:3]) <= 0.):
        raise ValueError('Expected the same clean reduced reverse branch without assistance')
    volume = g['S_r_m2']*g['L_r_m']/N
    m = volume*r['rho_kg_per_m3']
    return g, a, r, c, volume, m*r['cp_J_per_kgK'], m*r['Delta_h_J_per_kg']


def reverse_rate(x, T, r, c, sigma=0.):
    p = r['C_A_Pa_per_K']*(T-(r['T_As_K']+(r['T_Ms_K']-r['T_As_K'])*x))-sigma
    g = -np.expm1(-np.maximum(p, 0.)/c['drive_width_r_Pa'])
    return -np.minimum(c['rate_r_stage3_unload_1_per_s']*g*x, c['max_rate_1_per_s'])


def observed_heat(data):
    t, x, T, q, observed = (data[k] for k in ('time', 'x', 'temp', 'q', 'drive'))
    validate_grid(t, float(t[0]), float(t[-1]), DT)
    if (len(t) != B-A+1 or any(data[k].shape != x.shape or not np.isfinite(data[k]).all() for k in SIG)
            or x.min() < -1e-10 or x.max() > 1.+1e-10):
        raise ValueError('Bad actual stage-3 grid or nodal data')
    g, a, r, c, volume, C, latent = material_scales(data['options'])
    xa, sa, sr, ea, er = (data[k] for k in ('xa', 'sa', 'sr', 'ea', 'er'))
    ratio = g['S_r_m2']/g['S_a_m2']
    denom = g['L_a_m']*ratio/a['E_m_Pa']+g['L_r_m']/r['E_m_Pa']
    predicted = (g['L_a_m']*a['epsilon_T']*(1-xa.mean(1))-g['L_r_m']*r['epsilon_T']*x.mean(1))/denom
    b = lambda z: float(np.max(abs(z)))
    force = b(g['S_a_m2']*sa-g['S_r_m2']*sr)
    travel = b(g['L_a_m']*ea.mean(1)-g['L_r_m']*er.mean(1))
    stress = b(sr-predicted[:, None])
    temp_shifted = r['C_A_Pa_per_K']*(T[:-1]-(r['T_As_K']+(r['T_Ms_K']-r['T_As_K'])*x[1:]))-sr[1:]
    drive_match = b(temp_shifted-observed[1:])
    rate_match = b(reverse_rate(x[1:], T[:-1], r, c, sr[1:])-data['rate'][1:])
    if force > 1e-8 or travel > 1e-10 or stress > 1e-4 or drive_match > 1e-4 or rate_match > 1e-9:
        raise ValueError('Logged common-force, compatibility or one-tick-lag inverse law did not match')
    dt = np.diff(t)[:, None]
    increments = C*np.diff(T, axis=0)
    heat = np.stack((increments-dt*q[:-1], increments-dt*q[1:]))
    since = np.concatenate((np.zeros((2, 1, N)), np.cumsum(heat, axis=1)), axis=1)
    modes = dict(max_force_residual_N=force, max_compatible_displacement_residual_m=travel,
                 max_reconstructed_SE_stress_error_Pa=stress, max_one_sample_shifted_drive_error_Pa=drive_match,
                 max_reverse_rate_error_per_s=rate_match, max_nonconstitutive_heat_left_right_difference_J=b(since[0]-since[1]))
    return modes, since, C, latent


def heat_screen(T0, x0, accumulated, C, latent, r, threshold):
    """A necessary first-passage balance with sigma >= 0 and monotonic unloading."""
    span = r['T_Ms_K']-r['T_As_K']
    target_T = r['T_As_K']+span*threshold
    required = C*(target_T-T0)+latent*(x0-threshold)
    # Use the more generous of both recorded boundary alignments and all prior instants.
    max_heat = accumulated.max(axis=(0, 1))
    gap = required-max_heat
    # Under this fixed heat history temperature must cross its own instantaneous surface.
    lower = (C*(r['T_As_K']-T0)-max_heat+latent*x0)/(latent-C*span)
    lower = np.clip(lower, 0., x0)
    bad = (x0>threshold)&(gap>1e-8)
    i = int(gap.argmax())
    return dict(nodes_without_enough_heat=np.flatnonzero(bad).tolist(), highest_deficit_zero_based=i,
                greatest_deficit_J=float(gap[i]), energy_required_at_zero_tension_J=required.tolist(),
                greatest_cumulative_sampled_heat_J=max_heat.tolist(),
                conditioned_lowest_possible_phase_floor_lower_bound=float(lower.max()),
                initial_temperature_K=T0.tolist(), initial_phase=x0.tolist(),
                required_at_zero_tension_T_K=target_T)


def replay_zero(data, accumulated, C, latent, threshold, sub):
    _, _, r, specs, _, _, _ = material_scales(data['options'])
    t, T = data['time'], data['temp']
    x0 = data['x'][0]
    x = np.tile(x0, (3, 1))
    phases = [x.copy()]
    for j in range(1, len(t)):
        h = (t[j]-t[j-1])/sub
        temps = np.vstack((T[j-1], T[0]+accumulated[:, j-1, :]/C+(latent/C)*(x[1:]-x0)))
        for _ in range(sub):
            f = reverse_rate(x, temps, r, specs)
            g = reverse_rate(x+.5*h*f, temps, r, specs)
            p = reverse_rate(x+.75*h*g, temps, r, specs)
            x = x+h*((2./9.)*f+g/3.+(4./9.)*p)
        phases.append(x.copy())
    phase = np.asarray(phases)
    if not np.isfinite(phase).all() or phase.min() < -1e-10 or np.max(np.diff(phase, axis=0))>1e-12:
        raise ValueError('Reverse-only replay left its physical phase or direction domain')
    rows = {}
    for i, name in enumerate(COMPONENT_PROFILE_NAMES):
        f = phase[:, i, :]
        ready = np.flatnonzero(f.max(1)<=threshold)
        temps = T[-1] if i==0 else T[0]+accumulated[i-1, -1]/C+(latent/C)*(f[-1]-x0)
        rows[name] = dict(final_max_phase=float(f[-1].max()), final_mean_phase=float(f[-1].mean()),
                          final_min_SE_temp_K=float(temps.min()),
                          first_all_node_ready_s=float(t[ready[0]]) if ready.size else None)
    hidden = C*(T[-1]-T[0])-latent*(phase[-1, 0]-x0)
    # The additional heat to enforce the observed temperature despite early transformation.
    rows[COMPONENT_PROFILE_NAMES[0]]['maximum_extra_heat_over_either_sample_ledger_J'] = float(
        (hidden-accumulated[:, -1].max(0)).max())
    return rows, phase


def diagnose(data, threshold, dynamics):
    witness, accumulated, C, latent = observed_heat(data)
    t, T, x, sigma = (data[k] for k in ('time', 'temp', 'x', 'sr'))
    g, _, r, _, vol, _, _ = material_scales(data['options'])
    sample = np.flatnonzero(sigma[:, 0]<=0.)
    sb = heat_screen(T[0], x[0], accumulated, C, latent, r, threshold)
    node = int(x[-1].argmax())
    report = dict(window_s=t[[0, -1]].tolist(), exact_observed_law=witness,
        conditional_heat_screen=sb, native_worst_last_phase=float(x[-1, node]),
        native_worst_last_node_zero_based=node, native_worst_last_actual_temp_K=float(T[-1, node]),
        measured_SE_stress_Pa_at_both_ends=sigma[[0, -1], 0].tolist(),
        first_nonpositive_recorded_stress_s=None if not sample.size else float(t[sample[0]]),
        measured_combined_chamber_inlet_abs_mass_kg=float(np.diff(t)@abs(data['observed_mass_flow_kg_s'][1:]).sum(1)),
        max_piston_velocity_m_s=None if data['piston_velocity_m_s'] is None else
                             float(np.max(abs(data['piston_velocity_m_s']))),
        conditional_instant_force_drop_at_stage_entry=dict(
            elastic_SE_displacement_scale_m=float(g['L_r_m']*sigma[0, 0]/r['E_m_Pa']),
            elastic_SE_energy_scale_J=float(N*vol*sigma[0, 0]**2/(2*r['E_m_Pa'])),
            not_injected_as_thermal_energy=True))
    if dynamics:
        coarse, fine = [replay_zero(data, accumulated, C, latent, threshold, v) for v in REPLAY_SUBSTEPS]
        discrepancy = float(np.max(abs(coarse[1]-fine[1])))
        report['optimistic_tensile_force_release_replay'] = dict(substeps=list(REPLAY_SUBSTEPS),
            results_fine=fine[0], maximum_phase_refinement_change=discrepancy,
            below_0p001_phase_resolution=bool(discrepancy <= .001),
            mechanics_or_external_work_solved=False, changed_wall_heat_recomputed=False)
    return report


def table2_scope(contract, pixels, hull, limit):
    if (hull['Table4_calibration_or_input'] or hull['stress_branch_identified'] or hull['Q01_material_identified']
            or contract['full_Table2_replay_completed'] or pixels['source_sha256'] != contract['primary_source']['sha256']):
        raise ValueError('Expected the qualified source observations, not identified material parameters')
    source = Path(pixels['source'])
    pdf = info(source, pixels['source_sha256'])
    verify_protected({pdf['path']: pdf['sha256']})
    temp = next(z for z in pixels['traces'] if z['quantity']=='SMA_temperature_C')
    x0, x20, y0, ytop = temp['axes_pixels_x0_x20_y0_ytop']
    scale = temp['axis_ordinate_top']/(y0-ytop)
    with fitz.open(source) as d:
        im = read_image(d, 6, (1541, 735))
    yval = scale*(y0-np.arange(im.shape[0]))
    colour = (im.max(2)<=125)&((im.max(2)-im.min(2))<=16)&((yval>=8.)&(yval<=26.))[:, None]
    m = contract['reported_material']
    threshold_K = m['SE_T_As_K']+(m['SE_T_Ms_K']-m['SE_T_As_K'])*limit
    segments = []
    for a, b in ((4.65, 4.95), (14.65, 14.95)):
        l, h = [round(x0+(x20-x0)*u/20) for u in (a,b)]
        y, x = np.nonzero(colour[:, l:h+1])
        if len(np.unique(x))<4 or np.ptp(y)>15:
            raise ValueError('Dashed Fig4 cold-end trace is not isolated in the preregistered pixel strip')
        T = [273.15+float(yval[y].min()-2*scale), 273.15+float(yval[y].max()+2*scale)]
        segments.append(dict(adjacent_pre_switch_span_s=[a,b], supported_columns=len(np.unique(x)),
            supporting_raw_rows=[int(y.min()),int(y.max())], cold_end_temperature_interval_K=T,
            adiabatic_sensible_minus_reverse_latent_headroom_at_zero_tension_J_kg=[
                m['cp_J_kgK']*(v-threshold_K)-m['latent_J_kg']*(1.-limit) for v in T]))
    g = hull['Table2_literal_contract']
    rows = [dict(center_image_time_s=p['phase']['image_time_s'], observed_SMA_xM_box=p['phase']['pixel_ordinate_extent_plus_one'],
                 observed_SMA_temperature_box_C=p['temperature_extent_C'],
                 conditional_common_force_box_N=[s*1e6*g['area_SMA_m2'] for s in p['tensile_stress_intersection_MPa']],
                 conditional_SE_stress_MPa=[s*g['area_SMA_m2']/g['area_SE_m2']
                                            for s in p['tensile_stress_intersection_MPa']]) for p in hull['pairs']]
    return dict(original_PDF=pdf, geometry=contract['reported_geometry'], published_reservoirs_K=contract['reported_reservoir_temperatures_K'],
        literal_rounded_area_ratio_SE_to_SMA=g['area_SE_m2']/g['area_SMA_m2'],
        digitized_only_adjacent_cold_end_Fig4=segments, existing_Fig3_to_5_SMA_constraints_mapped_to_common_force=rows,
        Fig4_scope='Cold-end dashed pixels near but not at the switch; two published repeated cycles, '
                   'joint with the Fig3/5 protocol but not a pointwise SE phase/stress trace.',
        adiabatic_scope='Fully loaded x0=1 and hypothetical zero force, not a reconstruction of the reported work, '
                        'actual heat path, or an inferred material parameter.', transferable_to_native_Table4=False)


def main(a):
    reg = info(a.plan, a.plan_sha256)
    plan = record(reg)
    if (plan['schema']!='ecc_SE_observed_force_heat_window_v1' or plan['window_indices']!=[A,B]
            or plan['replay_substeps']!=list(REPLAY_SUBSTEPS) or plan['Table4_or_restore_eligible']):
        raise ValueError('Require the bounded observed-path discrimination plan')
    refs = {k: dict(v, path=str(REPO/v['path'])) for k,v in plan['repository_inputs'].items()}
    prior = record(refs['phase_dose_contract'])
    ev = prior['evidence']
    v = ev['registration']
    post = ev['post_exit']
    source, _, keep, _, _, samples = observed_cases(SimpleNamespace(registration=REPO/v['path'],
        registration_sha256=v['sha256'], post_exit=Path(post['path']), post_exit_sha256=post['sha256']))
    base = record(refs['freeze'])
    C200, OP = (info(REPO/base[key+'_relative_path'], base[key+'_sha256']) for key in ('result','checkpoint'))
    keep.update({r['path']:r['sha256'] for r in [reg, C200, OP, *refs.values()]})
    verify_protected(keep)
    scope = record(refs['stage_sequencing'])
    limit = scope['cases']['downstream_C2']['SE_blow_phase_timing']['4']['phase_residual_screen_limit']
    if (scope['source']['sha256']!=source['sha256']
            or any(t[B]>=scope['cases'][name]['SE_blow_phase_timing']['4']['first_measured_piston_motion_s']
                   for name, (_,t) in samples.items())):
        raise ValueError('A native recorded window would overlap a moving cold blow')
    calculated = {label: diagnose(native_case(d,t), limit, label!='downstream_C1') for label,(d,t) in samples.items()}
    frozen = {str(c): diagnose(d, limit, c==200) for c,d in c200_cases(Path(C200['path']))}
    qian = table2_scope(*(record(refs[k]) for k in ('Table2','Q01_pixels','Q01_hull')), limit)
    keep[qian['original_PDF']['path']] = qian['original_PDF']['sha256']
    verify_protected(keep)
    c = commit()
    provenance = info(Path(__file__))
    check_producer(Path(__file__).name,c,provenance['sha256'])
    write(a.output, dict(schema='ecc_SE_observed_force_heat_resolution_v1', plan=reg, source_native_readback=source,
        producer=c, producer_source=provenance, phase_screen_diagnostic_limit=limit, frozen_mainline_result=C200,
        frozen_mainline_OP=OP, native=calculated, frozen_C191_to_C200=frozen, published_Table2=qian,
        heat_screen_scope='For any monotonic tensile force release, ignoring its nonpositive solid work and '
                          'freezing the nonconstitutive heat from the actual preblow witness. This is a sampled '
                          'necessary budget, not a universal impossibility across redesigned wall/flow/phase paths.',
        system_simulations_started=0, operating_point_loaded_or_saved=False, native_followup_qualification=False,
        physical_model_validated=False, strict_Table4=False))
    print('SE_FORCE_HEAT_WINDOW_SHA256='+info(a.output)['sha256'])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, required=True)
    cli.add_argument('--plan-sha256', required=True)
    cli.add_argument('--output', type=Path, required=True)
    main(cli.parse_args())
