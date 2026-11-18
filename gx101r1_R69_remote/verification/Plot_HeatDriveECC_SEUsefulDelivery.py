"""Show the native useful-flow evidence separately from pressure and shaft travel."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save
from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Screen_HeatDriveECC_SEFullStroke import AUDIT, EXEC_SHA, READ_SHA, STAGES, packet


def plot(execution,sha,review,review_sha,out):
    current=verified(execution,sha);evaluated=verified(review,review_sha)
    reference=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    ref_path=AUDIT/'independent_readback'/'continuous_C1_review.json';ref=verified(ref_path,READ_SHA)
    gate=evaluated['matched_precharge_and_phase_program']
    if not gate['C1_diagnostic_capacity_conditions_met'] or evaluated['execution_sha256']!=sha:
        raise ValueError('Only the measured, matched native single-cycle result is plotted here')
    data={};style=(('rate','Prior motion','#51575A','--'),('full','Matched full-delivery trial','#0570A9','-'))
    for key,e,r,p in (('rate',reference,ref,ref_path),('full',current,evaluated,review)):
        drive=packet(e);source=p.with_name('window_signals.csv')
        if sha256(source)!=r['figure_source_csv_sha256']:
            raise ValueError('Changed native plot inputs')
        signals=np.genfromtxt(source,delimiter=',',names=True)
        if not np.array_equal(signals['time_s'],drive['time']):
            raise ValueError('Signals do not share the physical native grid')
        data[key]=(drive,signals)
    out.mkdir(parents=True)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.titlesize':11,'legend.fontsize':8.5,
                         'svg.fonttype':'none'})
    fig,p=plt.subplots(2,2,figsize=(8.5,5.9),layout='constrained',sharex='col')
    fig.suptitle('Native SE mass flow and useful liquid delivery')
    for j,(stage,start,_) in enumerate(STAGES):
        a=round(1000*start);b=a+1500;axis=p[0,j];vax=p[1,j];k=slice(a,b+1);side='AB'[j]
        flow_min=0.
        for key,label,color,ls in style:
            d,s=data[key];t=d['time'][k];u=t-start
            actual_flow=s[f'SE_{stage}_kg_s'][k]*1000.
            flow_min=min(flow_min,float(actual_flow.min()))
            axis.plot(u,actual_flow,color=color,ls=ls,lw=1.4,label=label)
            upstream=-scalar(d,PISTON,'mdot_'+side,'kg/s')[k]/scalar(d,PISTON,'face_rho_'+side,'kg/m^3')[k]
            delivered=np.r_[0.,np.cumsum(np.diff(t)*upstream[1:])]*1e6
            if key=='full' and abs(delivered[-1]-gate['whole_blow_port_and_bed_delivery'][j]['useful_supply_face_mL'])>1e-9:
                raise ValueError('Cumulative delivery does not equal the independently released value')
            vax.plot(u,delivered,color=color,ls=ls,lw=1.45)
        axis.axvspan(.301,1.35,color='#E8F1ED',lw=0.,zorder=0)
        axis.axhline(3.2,ls=':',color='#A24D10',lw=1.1,label='3.2 g/s reference')
        axis.axhline(5.,ls=':',color='#805A20',lw=.9,label='_nolegend_')
        goal=gate['whole_blow_port_and_bed_delivery'][j]['registered_dose_mL']
        vax.axhline(goal,ls=':',color='#A24D10',lw=1.05,label='4.593 mL design reference')
        axis.set_title(('(a) Forward blow','(b) Reverse blow')[j],loc='left',pad=7)
        axis.set(ylabel='Bed inlet flow (g/s)',ylim=(min(-.1,flow_min-.06),5.38))
        vax.set_title(('(c) Forward useful delivery','(d) Reverse useful delivery')[j],loc='left',pad=7)
        vax.set(ylabel='Supplied volume (mL)',
                xlabel='Time from stage start (s)',xlim=(0.,1.5),ylim=(-.08,5.1))
    p[0,0].legend(loc='lower center',frameon=False,ncol=2)
    p[1,0].legend(loc='upper left',frameon=False)
    axes_style(p.flat);save(fig,out,'fig01_native_full_blow_delivery')

    fig,a=plt.subplots(3,1,figsize=(7.7,6.1),layout='constrained',sharex=True)
    fig.suptitle('Absolute chamber pressures and shared actuator travel')
    for key,label,color,ls in style:
        _,d=data[key];t=d['time_s']
        for i,side in enumerate('AB'):
            a[i].plot(t,d['p_'+side+'_Pa']/1e6,color=color,ls=ls,lw=1.4,label=label)
        a[2].plot(t,d['x_m']*1e3,color=color,ls=ls,lw=1.4)
    for i,axis in enumerate(a):
        for _,start,_ in STAGES:axis.axvspan(start,start+1.5,color='#E8F1ED',lw=0.,zorder=0)
        if i<2:
            axis.set_title(f'({"ab"[i]}) Chamber {"AB"[i]}',loc='left',pad=7)
            axis.set(ylabel='Pressure (MPa)',ylim=(.57,1.30))
            axis.axhline(.60,ls=':',color='#A24D10',lw=1.)
        else:
            axis.axhline(gate['mechanical_stop_m']*1000.,ls=':',color='#A24D10',lw=1.)
            axis.set_title('(c) Shaft trajectory',loc='left',pad=7)
            axis.set(ylabel='Position (mm)',xlabel='Cycle time (s)',ylim=(-1.5,52.))
    a[0].legend(frameon=False,loc='lower left',bbox_to_anchor=(0.,.10),ncol=2)
    a[2].set(xlim=(0.,10.),xticks=[0,3.5,5,8.5,10])
    axes_style(a);save(fig,out,'fig02_native_full_stroke_and_pressure')
    write(out/'figure_manifest.json',dict(source_cycle_sha256=sha,source_cycle_readback_sha256=review_sha,
        prior_readback_sha256=READ_SHA,plot_source_sha256=sha256(Path(__file__)),
        figures={p.name:sha256(p) for p in sorted(out.iterdir())},is_transient_C1_not_periodic_performance=True))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('execution','review','output'):p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--sha256',required=True);p.add_argument('--review-sha256',required=True)
    a=p.parse_args();plot(a.execution,a.sha256,a.review,a.review_sha256,a.output)
