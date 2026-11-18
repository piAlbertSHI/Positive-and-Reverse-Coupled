"""Plot measured cross-cycle delivery separately from chamber and phase history."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save
from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def plot(execution, digest, review, review_digest, contract, output):
    e = verified(execution, digest)
    result = verified(review, review_digest)
    spec = verified(contract, e['contract_sha256'])
    if result['completed_cycles'] != 2 or result['execution_sha256'] != digest:
        raise ValueError('Require the independent readback of this native C2')
    parent = Path(spec['admitted_C1_readback_path'])
    verified(parent, spec['admitted_C1_readback_sha256'])
    duplicate = all(x['equal_trace_keys'] == x['trace_keys'] for x in result['matched_cold_C1_observed_prefix'].values())
    paths = [parent.with_name('window_signals.csv') if duplicate else review.with_name('cycle_01_signals.csv'),
             review.with_name('cycle_02_signals.csv')]
    q = e['packets']['drive']
    packet = Path(q['path'])
    if sha256(packet) != q['sha256']:
        raise ValueError('The native shaft/port packet changed')
    drive = load(packet)
    records = []
    for j, (p, window) in enumerate(zip(paths, result['checked_cycle_windows'])):
        base = verified(Path(window['review_path']), window['review_sha256'])
        if sha256(p) != base['figure_source_csv_sha256']:
            raise ValueError('The checked plotting input changed')
        signals = np.genfromtxt(p, names=True, delimiter=',')
        idx = slice(j*10000, (j+1)*10000+1)
        clock = signals['time_s']
        if not np.array_equal(clock, np.arange(10001)*.001):
            raise ValueError('Wrong cycle plot grid')
        traces = dict(time=clock, drive={k:dict(v, time_s=clock, values=v['values'][idx]) for k,v in drive.items()})
        records.append((signals, traces, base['matched_precharge_and_phase_program']))

    output.mkdir(parents=True)
    plt.rcParams.update({'font.family':'DejaVu Sans', 'font.size':10., 'axes.titlesize':11.,
                         'legend.fontsize':8.5, 'svg.fonttype':'none'})
    curves = [('Cycle 1', '#525A5D', '--'), ('Cycle 2', '#0570A9', '-')]
    fig, a = plt.subplots(2, 2, figsize=(8.7, 5.9), layout='constrained', sharex='col')
    flow_min, flow_max = 0., 5.
    for j, (stage, start, side, title) in enumerate(((2, 3.5, 'A', 'Forward'), (4, 8.5, 'B', 'Reverse'))):
        i = round(1000*start); idx = slice(i, i+1501); goal = None
        for (s, d, r), (label, color, ls) in zip(records, curves):
            t = s['time_s'][idx]; flow = s[f'SE_{stage}_kg_s'][idx]*1000.
            flow_min = min(flow_min, float(flow.min()))
            flow_max = max(flow_max, float(flow.max()))
            v = (-scalar(d, PISTON, 'mdot_'+side, 'kg/s')/scalar(d, PISTON, 'face_rho_'+side, 'kg/m^3'))[idx]
            delivered = 1e6*np.r_[0., np.cumsum(np.diff(t)*v[1:])]
            check = r['whole_blow_port_and_bed_delivery'][j]
            goal = check['registered_dose_mL']
            if abs(delivered[-1]-check['useful_supply_face_mL']) > 1.e-9:
                raise ValueError('Cumulative volume does not match the independent flow ledger')
            a[0,j].plot(t-start, flow, color=color, ls=ls, lw=1.45, label=label)
            a[1,j].plot(t-start, delivered, color=color, ls=ls, lw=1.45)
        a[0,j].set(title=f'{title} blow: Stage {stage}', ylabel='Bed inlet flow (g/s)')
        a[0,j].axvspan(.301, 1.35, color='#E7F1ED', lw=0., zorder=0)
        a[0,j].axhline(3.2, ls=':', lw=1.05, color='#966320', label='3.2 g/s design flow')
        a[0,j].axhline(5., ls='-.', lw=.9, color='#966320', label='5 g/s design ceiling')
        a[1,j].set(ylabel='Net supplied volume (mL)', xlabel='Time from stage start (s)',
                   xlim=(0., 1.5), ylim=(-.16, 5.15))
        a[1,j].axhline(goal, ls=':', lw=1.05, color='#966320', label='4.593 mL design dose')
    for ax in a[0]:
        ax.set_ylim(flow_min-.18, flow_max+.3)
    handles, labels = a[0,0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc='outside upper center', ncols=4)
    a[1,0].legend(frameon=False, loc='upper left')
    axes_style(a.flat); save(fig, output, 'fig01_cross_cycle_delivery')

    fig, a = plt.subplots(2, 2, figsize=(8.7, 5.7), layout='constrained', sharex=True)
    for (s, _, _), (label, color, ls) in zip(records, curves):
        t = s['time_s']
        for j, side in enumerate('AB'):
            a[0,j].plot(t, s[f'p_{side}_Pa']/1e6, color=color, ls=ls, lw=1.4, label=label)
        for j, bed in enumerate(('SMA', 'SE')):
            a[1,j].plot(t, s[bed+'_xM'], color=color, ls=ls, lw=1.4)
    for j, side in enumerate('AB'):
        a[0,j].set(title=f'Chamber {side}', ylabel='Absolute pressure (MPa)', ylim=(.57, 1.32))
        a[0,j].axhline(.6, ls=':', lw=1.05, color='#966320', label='Lower design bound')
        a[1,j].set(title=f'{("SMA", "SE")[j]} bed', ylabel='Mean martensite fraction', ylim=(-.05, 1.05),
                   xlabel='Cycle time (s)')
    for axes in a.flat:
        axes.set(xlim=(0., 10.), xticks=[0,3.5,5,8.5,10])
        for start in (3.5, 8.5):
            axes.axvspan(start, start+1.5, color='#E7F1ED', lw=0., zorder=0)
    a[0,0].legend(frameon=False, loc='upper right')
    axes_style(a.flat); save(fig, output, 'fig02_cross_cycle_pressure_and_phase')
    write(output/'figure_manifest.json', dict(execution_sha256=digest, readback_sha256=review_digest,
        native_drive_sha256=q['sha256'], source_csv={str(p):sha256(p) for p in paths},
        plot_source_sha256=sha256(Path(__file__)), reused_matching_frozen_C1_CSV=duplicate,
        figures={p.name:sha256(p) for p in sorted(output.iterdir())}, only_two_cold_transient_cycles=True))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('execution', 'review', 'contract', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--sha256', required=True); p.add_argument('--review-sha256', required=True)
    args = p.parse_args()
    plot(args.execution, args.sha256, args.review, args.review_sha256, args.contract, args.output)
