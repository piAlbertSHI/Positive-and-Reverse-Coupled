"""Separated source-flow, transport, pressure and bed-temperature comparisons."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import load_case,signal,native_value
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_PrescribedSETransportCold import normalize
from Review_HeatDriveECC_CommonExpansionCost import read


def plot(review_path,output):
    if output.exists():raise FileExistsError('Never overwrite a diagnostic figure set')
    review=read(review_path)
    if not review['all_first_active_blow_selected_checks_pass']:raise ValueError('The observed equation subset did not pass')
    for path,expected in review['input_sha256'].items():
        if sha256(Path(path))!=expected:raise ValueError('Changed reviewed figure input')
    execution=read(Path(review['execution_path']));root=Path(review['execution_path']).parent
    reference=Path(execution['source_execution_path']).parent
    time=np.arange(5201)*.001;cases=[normalize(load_case(p,dict(arm='.')),time) for p in (reference,root)]
    curves=[]
    for data in cases:
        source=data['model']+'/SE_Stage2_PistonPressureSource'
        flow=-data['sources'][source,'mdot_A']['values'][:,0]*1000
        p=signal(data,'pump_pressure_se_stage2_port_a_MPa')[:,0]
        temperatures=np.mean([native_value(data,f"{data['model']}/SE/HoldPipe_{k:03d}",'T_I','K') for k in range(1,22)],axis=0)
        curves.append((flow,np.r_[0,np.cumsum(flow[1:])*.001],p,temperatures))
    output.mkdir(parents=True)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.titlesize':10,
        'axes.spines.top':False,'axes.spines.right':False,'svg.fonttype':'none','savefig.facecolor':'white'})
    fig,axes=plt.subplots(2,2,figsize=(8.6,6.0),layout='constrained')
    labels=('Pressure-boundary C2 reference','Prescribed mass-flow reference')
    for j,ax in enumerate(axes.flat):
        for i,values in enumerate(curves):
            ax.plot(time,values[j],color=('#0072B2','#D55E00')[i],ls=('-','--')[i],lw=1.15,label=labels[i])
        ax.axvspan(3.5,5,color='#bdbdbd',alpha=.13,zorder=-1)
        ax.set(xlim=(0,5.2),xlabel='Cold-start elapsed time (s)',xticks=[0,1,2,3,4,5])
        ax.grid(axis='y',alpha=.16);ax.ticklabel_format(axis='y',style='plain',useOffset=False)
    for ax,title,ylabel in zip(axes.flat,('(a) Actual source delivery B to A','(b) Full-window delivered mass',
            '(c) Absolute source A pressure','(d) Mean SE fluid temperature'),
            ('Mass flow rate (g/s)','Cumulative delivered mass (g)','Pressure (MPa)','Temperature (K)')):
        ax.set_title(title,loc='left');ax.set_ylabel(ylabel)
    axes[0,0].legend(frameon=False,fontsize=7.5,loc='upper left')
    fig.suptitle('First active SE blow | 0-5.2 s cold transient, not a steady performance result',fontsize=10)
    files=[]
    for extension in ('png','svg'):
        path=output/('Fig01_SE_actuator_boundary_comparison.'+extension);fig.savefig(path,dpi=300)
        files.append(dict(path=str(path),bytes=path.stat().st_size,sha256=sha256(path)))
    plt.close(fig)
    path=output/'plotted_actual_1ms_data.csv'
    with path.open('w',encoding='ascii',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['time_s']+[f'{name}_{metric}' for name in ('pressure','prescribed') for metric in ('flow_g_s','mass_g','pA_MPa','mean_SE_fluid_K')])
        writer.writerows(zip(time,*(v for case in curves for v in case)))
    files.append(dict(path=str(path),bytes=path.stat().st_size,sha256=sha256(path)))
    summary=dict(schema='heatdrive_ecc_transport_comparison_figure_v1',review_path=str(review_path),
        review_sha256=sha256(review_path),plot_source_sha256=sha256(Path(__file__)),files=files,
        all_plotted_values_are_actual_samples=True,interpolation_used=False,performance_or_piston_validation_claimed=False)
    (output/'figure_manifest.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('review','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();plot(a.review.resolve(),a.output.resolve())
