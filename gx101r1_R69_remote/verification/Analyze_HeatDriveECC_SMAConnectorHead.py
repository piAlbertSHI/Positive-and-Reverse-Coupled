"""Separate observed valve head from a conditional finite-connector friction screen."""
import argparse
import json
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_HHEXFiniteBundle import fluid_transport, haaland
from Probe_HeatDriveECC_SENativeSlowCycleMap import slx_parameters
from Run_HeatDriveECC_HHEXBundleContinuation import CYCLE, RESULT, checked_native, source_context
from Run_HeatDriveECC_HHEXDownstreamC3 import NATIVE
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMAPlacementOpenFixture import cuts
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, arm_packets, info, record, same_record, sha256, verify_protected


def span(x):
    return [float(x.min()), float(x.max())]


def head_screen(cut, table, diameter, reference, split, side, ticks):
    sl = slice(*ticks)
    q = cut['feed'][sl, side, 0]
    T, p = cut['temperature'][sl], cut['p'][sl]
    rho, mu = (table[k]((T, p)) for k in ('rho', 'mu'))
    area = np.pi*diameter**2/4
    re = q[:, None]*diameter/(area*mu)
    if np.any(re < 4000):
        raise ValueError('Smooth turbulent screen is restricted to settled through-flow')
    per_m = haaland(re, diameter, 0.)*q[:, None]**2/(2*rho*area**2*diameter)
    ref = per_m.sum(axis=1)*reference
    alt = per_m.sum(axis=1)*split
    measured = p[:, 1]-p[:, 0]
    return_valve = p[:, 1]-cut['exit_pressure'][sl, side]
    if np.any(measured <= 0) or np.any(return_valve <= 0):
        raise ValueError('Unexpected signed settled pressure loss')
    return dict(native_ticks_inclusive=[ticks[0], ticks[1]-1], feed_mass_rate_kg_s=span(q),
        observed_pump_B_to_A_rise_Pa=span(measured), observed_return_valve_and_face_drop_Pa=span(return_valve),
        measured_return_branch=('V1 to SHEX stock:B', 'V2 to HHEX pipe:A')[side], Reynolds_number=span(re),
        shared_two_piece_straight_pipe_loss_Pa=span(ref), split_active_pipe_loss_Pa=span(alt),
        matched_loss_arm_lengthless_difference_Pa=span(ref-alt),
        split_straight_pipe_loss_fraction_of_existing_pump_head=span(alt/measured))


def main(a):
    reg = info(a.registration, a.registration_sha256)
    registered = record(reg)
    root = Path(registered['fresh_output_root']).resolve()
    m = info(root/'open_fixture_result.json', a.fixture_result_sha256)
    z = record(m)
    if (not same_record(reg, z['registration']) or not z['reference_pass'] or not z['directional_effect_resolved']
            or z['native_hydraulics_of_new_geometry_validated'] or z['production_recovery_allowed']):
        raise ValueError('Expected the passed open comparison, not a native pressure-validated fixture')
    r = registered['C5_registration']
    c = source_context(info(REPO/r['repo_path'], r['sha256']))
    src = z['source_C5']; orig = record(src)
    if not same_record(orig['registration'], c.reg) or not same_record(src, info(c.root/RESULT, src['sha256'])):
        raise ValueError('Wrong native measured comparator')
    ref = orig['cycle_matlab']['execution']
    e = checked_native(c, ref, CYCLE, c.window)
    _, raw, _ = arm_packets(e, c.root/CYCLE, *c.window, groups=NATIVE)
    native = local_cycle(c.x,common_rows(c.x,raw),c.window[0],c.window[0],c.shift)
    routes = {r['tag']:r for r in c.x['design']['routes']}
    cut, verification = cuts(native, routes)
    if verification != z['verified_cuts']['C5']:
        raise ValueError('Native cuts do not replay')
    model = slx_parameters(Path(e['model_path']))
    table = fluid_transport(model['SMA_ThermalLiquidSettings'])
    diameter = registered['diameter_m']
    area = np.pi*diameter**2/4
    counts = z['arms']['split_1ms']['common_branch_volumes_m3']
    before = z['arms']['shared_1ms']['common_branch_volumes_m3']
    L0, L1 = before[2]/area, (counts[2]+counts[0])/area
    if not np.isclose(sum(counts), sum(before), atol=1e-18, rtol=0) or not 0 < L1 < L0:
        raise ValueError('Geometry is not the matched-volume shared/split pair')
    source = Path(a.friction_source)
    if sha256(source) != a.friction_source_sha256 or 'Haaland' not in source.read_text(encoding='utf-8-sig'):
        raise ValueError('Changed installed friction reference')
    heads = {k: head_screen(cut, table, diameter, L0, L1, j, ticks) for j, (k, ticks) in enumerate(
        (('warm', (1000,3500)), ('cold', (6000,8500))))}
    verify_protected(c.x['protected'])
    write(a.output, dict(schema='ecc_sma_connector_placement_head_screen_v1', source_C5=src,
        open_fixture=m, friction_source=info(source,a.friction_source_sha256), geometry_lengths_m=dict(
            retained_total_straight_connector=sum(counts)/area, original_active_both_sides=2*L0, split_active_both_sides=2*L1),
        measured_and_conditional_head=heads, explicitly_pressure_transparent_lumped_chambers_in_original=True,
        smooth_straight_pipe_screen_excludes_minor_losses_and_changed_flow=True,
        matched_volume_not_matched_resistance=True, not_native_candidate_hydraulic_validation=True,
        production_recovery_allowed=False, Table4_eligible=False))
    print(json.dumps(info(a.output)))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--fixture-result-sha256',required=True)
    cli.add_argument('--friction-source',type=Path,required=True)
    cli.add_argument('--friction-source-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    main(cli.parse_args())
