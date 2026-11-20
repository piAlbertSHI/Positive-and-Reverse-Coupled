"""Bind the accepted C28 split packets to the original ten-cycle evaluator."""
import argparse
from math import fsum
from pathlib import Path

from Review_HeatDriveECC_SENativeSteadyAdmission import confirm
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256


def read_link(w):
    return verified(Path(w['path']), w['sha256'])


def prepare(a):
    native = verified(a.final,a.final_sha256)
    p = verified(a.registration,a.registration_sha256)
    review = read_link(native['accepted_cycle_review'])
    ready = verified(REPO/p['source_steady_review_relative_path'],p['source_steady_review_sha256'])
    old = read_link(ready['slow_inventory_review'])
    previous_index = read_link(old['index'])
    original = read_link(ready['original_thermal_recheck'])
    former = old['cycle_readback'][-1]
    if (native['schema'] != 'ecc_se_native_disk_advance_closeout_v1' or native['status'] != 'accepted_transient_C28'
            or native['c27_source_sha256'] != p['source_operating_point_sha256'] or native['production_recovery_allowed']
            or review['schema'] != 'ecc_se_native_disk_advance_cycle_readback_v1' or review['completed_cycle'] != 28
            or review['registration']['sha256'] != a.registration_sha256
            or review['rejected_diagnostic'] or len(review['diagnostic_gates']) != 15
            or not all(review['diagnostic_gates'].values()) or review['terminal_candidate']['sha256'] != sha256(
                Path(review['terminal_candidate']['path']))
            or original['index_sha256'] != old['index']['sha256'] or previous_index['absolute_ticks'] != [170000,270000]
            or former['cycle'] != 27 or former['review']['sha256'] != p['native_job']['parent_review_sha256']
            or review['piece_reviews'] != native['piece_reviews'] or len(review['piece_reviews']) != 3):
        raise ValueError('The accepted new cycle or its original ten-cycle history was substituted')
    bounds = p['segment_ticks']
    native_pieces = []
    for k,w in enumerate(review['piece_reviews'],1):
        row = read_link(w)
        e = verified(Path(row['execution_path']),row['execution_sha256'])
        if (row['segment_index'] != k or e['advance_piece_index'] != k
                or row['advance_registration_sha256'] != a.registration_sha256
                or row['absolute_ticks'] != bounds[k-1:k+1] or not all(row['prefix_checks'].values())
                or e['production_recovery_allowed'] or e['source_state_modified'] or not e['collection_complete']):
            raise ValueError('Incomplete or changed native piece')
        native_pieces.append(dict(absolute_ticks=row['absolute_ticks'],
                                  packets={g:e['packets'][g] for g in ('workspace','storage')}))
    index = dict(previous_index, schema='ecc_se_native_rolling_window_split_tail_v1',
                 absolute_ticks=[180000,280000], last_cycle_ticks=bounds,
                 segments=previous_index['segments'][1:]+native_pieces)
    a.output.mkdir()
    ip = a.output/'thermal_window_index.json'
    write(ip,index)
    current = review['slow_inventory']
    prior_tank, tank = former['SMA_buffer'], current['SMA_buffer']
    prior_net, net = former['including_chemical_J'], current['including_chemical_J']
    d1 = tank['delta_U_J']-prior_tank['delta_U_J']
    d2 = fsum(current['SE_chambers'][s]['delta_U_J']-former['SE_chambers'][s]['delta_U_J'] for s in 'AB')
    d3 = net-prior_net
    stocks = review['observed_mechanism_and_design']['native_balance']['components']
    m = review['observed_mechanism_and_design']['transient_EQ9_EQ10']
    delta_T = tank['temperature_K'][0]-prior_tank['temperature_K'][0]
    outcome = dict(evidence=info(a.final,a.final_sha256), cycle_review=native['accepted_cycle_review'],
        index=info(ip), current_bounded_candidate=review['terminal_candidate'],
        public_thermal_replay=review['rolling_thermal_screen'],
        cycle_readback=[former,dict(cycle=28,absolute_window_s=[270,280],
                     Eq9_K=m['Eq9_fixed_downstream_port_lift_K'], Eq10_W=m['Eq10_measured_pipe_flow_declared_cp_W'],
                     Eq10_W_per_g=m['Eq10_diagnostic_W_per_g'], **current)],
        stock_changes=dict(C28_minus_C27_including_chemical_J=d3, SMA_buffer_contribution_J=d1,
            SE_pair_contribution_J=d2, other_stocks_and_chemical_contribution_J=d3-d1-d2,
            final_cycle_positive_net_fraction_of_Eq10=net/(10*m['Eq10_measured_pipe_flow_declared_cp_W']),
            observed_absolute_native_stock_energy_changes_J=fsum(abs(r['endpoint_energy_change_J']) for r in stocks),
            observed_absolute_native_stock_mass_changes_kg=fsum(abs(r['endpoint_mass_change_kg']) for r in stocks),
            installed_SMA_buffer_net_change_slope_J_per_K=d1/delta_T,
            installed_SMA_buffer_liquid_replacement_fraction=tank['positive_mass_kg']/tank['mass_kg'][0],
            slope_is_local_observation_not_a_fixed_point_or_forecast=True),
        schema='ecc_se_native_split_C28_window_check_input_v1',
        independent_gate_required=True, periodicity_of_private_stocks_established=False)
    op = a.output/'inventory_change_readback.json'
    write(op,outcome)
    print(f'INDEX_SHA256={sha256(ip)} SUMMARY_SHA256={sha256(op)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode',required=True)
    for name, action, inputs in (('prepare',prepare,('registration','final')),('confirm',confirm,('summary','recheck'))):
        p = modes.add_parser(name)
        p.set_defaults(func=action)
        for k in inputs:
            p.add_argument('--'+k,type=Path,required=True)
            p.add_argument('--'+k+'-sha256',required=True)
        p.add_argument('--output',type=Path,required=True)
    a = parser.parse_args()
    a.func(a)
