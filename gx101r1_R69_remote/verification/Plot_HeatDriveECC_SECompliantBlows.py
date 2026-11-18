"""Plot the accepted separate native blows, with a distinct interlock close-up."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def plot(readback, digest, output):
    review = verified(readback,digest)
    if not review['both_local_stage_probes_admitted'] or review['full_device_cycle_computed']:
        raise ValueError('Expected two locally admitted independent native blows')
    csv_path = readback.with_name('stage_observation.csv')
    if sha256(csv_path)!=review['observation_csv_sha256']:
        raise ValueError('Trace source changed')
    data = np.genfromtxt(csv_path,delimiter=',',names=True)
    output.mkdir(parents=True)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.labelsize':10,
                         'axes.titlesize':11,'legend.fontsize':8,'svg.fonttype':'none'})
    blue, green, orange = '#0072B2','#007D67','#BA4A12'
    fig, a = plt.subplots(2,2,figsize=(8.5,5.25),sharex=True,sharey='row',layout='constrained')
    fig.suptitle('Separate native SE blow tests on the coupled flow paths')
    close, b = plt.subplots(1,2,figsize=(8.5,3.58),sharex=True,sharey=True,layout='constrained')
    close.suptitle('Deliberate closed-valve request and physical shaft response')
    for j,r in enumerate(review['cases']):
        stage=r['stage'];d=data[data['stage']==stage];t=d['elapsed_s']
        name=f'Stage {stage}: '+('cold to hot' if stage==2 else 'hot to cold')
        flow=r['flow'];ax=a[0,j]
        target=1e3*flow['reference_kg_s'];bound=flow['instant_limit']
        ax.fill_between([.301,1.350],target*(1-bound),target*(1+bound),color='#DCECE7',
                        label='Settled-window tolerance')
        ax.axhline(target,color='#596068',ls='--',lw=1.)
        ax.plot(t,1e3*d['inlet_kg_s'],color=blue,label='Active inlet')
        ax.set(title=name,xlim=(0,1.5))
        a[1,j].plot(t,1e-6*d['p_A_Pa'],color=green,label='Chamber A')
        a[1,j].plot(t,1e-6*d['p_B_Pa'],color=orange,label='Chamber B')
        a[1,j].set(xlabel='Time from stage start (s)')
        b[j].axvspan(20,45,color='#ECEEEB',lw=0,zorder=0)
        b[j].plot(t*1e3,d['requested_speed_m_s']*1e3,color=orange,ls='--',label='Requested')
        b[j].plot(t*1e3,d['actual_speed_m_s']*1e3,color=green,label='Actual shaft')
        b[j].set(xlim=(0.,65.),ylim=(-3.7,3.7),xlabel='Time from stage start (ms)',title=name)
    a[0,0].set_ylabel('Inlet mass flow (g/s)')
    a[1,0].set_ylabel('Absolute pressure (MPa)')
    a[0,0].legend(loc='lower center',frameon=False,ncol=2)
    a[1,0].legend(loc='lower center',frameon=False,ncol=2)
    b[0].set_ylabel('Axial speed (mm/s)')
    b[0].legend(loc='lower left',frameon=False,ncol=2)
    axes_style([*a.flat,*b])
    save(fig,output,'fig01_native_flow_and_pressure_by_blow')
    save(close,output,'fig02_closed_valve_interlock_challenge')
    record = dict(schema='ecc_native_se_compliant_blows_figures_v1',review_sha256=digest,
        source_csv_sha256=review['observation_csv_sha256'],figures={p.name:sha256(p) for p in sorted(output.iterdir())},
        paper_steady_state_results=False)
    write(output/'figure_manifest.json',record)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--review',type=Path,required=True)
    p.add_argument('--sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    args = p.parse_args()
    plot(args.review,args.sha256,args.output)
