"""Figures for the native cold transient; no steady or paper-performance plots."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def plot(review_file,digest,output):
    r=verified(review_file,digest)
    raw=review_file.with_name('window_signals.csv')
    if not r['C1_observed_scope_pass'] or sha256(raw)!=r['figure_source_csv_sha256']:
        raise ValueError('Expected the admitted single-cycle plotted data')
    d=np.genfromtxt(raw,names=True,delimiter=',');t=d['time_s']
    output.mkdir(parents=True)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.labelsize':10,
                         'axes.titlesize':11,'legend.fontsize':8.5,'svg.fonttype':'none'})
    blue,green,orange='#0072B2','#007D67','#BA4A12'
    fig,a=plt.subplots(3,1,figsize=(7.9,6.3),sharex=True,layout='constrained')
    fig.suptitle('First continuous SMA-SE cold cycle')
    a[0].plot(t,d['x_m']*1e3,color=green)
    a[0].set(ylabel='Shaft position (mm)',title='(a) Shared travel')
    a[1].plot(t,d['p_A_Pa']*1e-6,color=blue,label='Chamber A')
    a[1].plot(t,d['p_B_Pa']*1e-6,color=orange,label='Chamber B')
    a[1].set(ylabel='Pressure (MPa)',title='(b) Absolute chamber pressures')
    a[1].legend(frameon=False,ncol=2,loc='lower left')
    a[2].plot(t,d['SE_2_kg_s']*1e3,color=blue,label='Stage 2 inlet')
    a[2].plot(t,d['SE_4_kg_s']*1e3,color=orange,label='Stage 4 inlet')
    for start in (3.5,8.5):
        a[2].hlines(3.2,start+.301,start+1.35,ls='--',lw=1.2,color='#33383B')
    a[2].set(ylabel='SE flow (g/s)',xlabel='Time (s)',title='(c) Timed flow and 3.2 g/s settled-window target')
    a[2].legend(frameon=False,ncol=2,loc='upper left')
    for ax in a:
        for start,stop in ((3.5,5.),(8.5,10.)):
            ax.axvspan(start,stop,color='#E6F0EB',lw=0,zorder=0)
        ax.set(xlim=(0.,10.),xticks=[0,1,2,3.5,5,6,7,8.5,10])
        ax.title.set_ha('left')
        ax.title.set_position((0.,1.))
    axes_style(a)
    save(fig,output,'fig01_native_C1_motion_pressure_and_flow')

    fig,a=plt.subplots(1,2,figsize=(8.6,3.6),layout='constrained')
    fig.suptitle('Constitutive trajectory and native SE shaft power')
    a[0].plot(t,d['SMA_xM'],color=blue)
    a[0].plot(t,d['SE_xM'],color=orange)
    a[0].set(ylabel='Mean martensite fraction',title='(a) Two beds',ylim=(-.04,1.05))
    a[0].text(2.4,.085,'SMA',color=blue)
    a[0].text(2.45,.82,'SE',color=orange)
    a[1].plot(t,d['SE_shaft_W'],color=green)
    a[1].set(ylabel='Input power (W)',title='(b) Shaft force times velocity')
    for ax in a:
        for x in (3.5,5.,8.5):
            ax.axvline(x,lw=.8,ls=':',color='#70797D')
        ax.set(xlim=(0.,10.),xticks=[0,3.5,5,8.5,10],xlabel='Time (s)')
    axes_style(a)
    save(fig,output,'fig02_native_C1_phase_and_shaft')
    output_files={f.name:sha256(f) for f in sorted(output.iterdir())}
    write(output/'figure_manifest.json',dict(review_sha256=digest,CSV_sha256=sha256(raw),
          figures=output_files,paper_performance_or_periodicity=False))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--review',type=Path,required=True);p.add_argument('--sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();plot(a.review,a.sha256,a.output)
