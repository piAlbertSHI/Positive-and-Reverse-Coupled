"""Separate free-cold warmup, source correction, and numerical verification."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_CurrentCaloric import packet,temperatures,independent_energy,read


def build(free20,free2,fixed2,output):
    if output.exists():raise FileExistsError('Never overwrite a current caloric figure set')
    e,m,t,y,p=packet(free20);a,ma,ta,ya,pa=packet(free2);b,mb,tb,yb,pb=packet(fixed2)
    if e['cycles']!=20 or a['cycles']!=2 or b['cycles']!=2 or not np.array_equal(ta,tb):raise ValueError('Wrong actual comparison windows')
    allowed={'cold_boundary_mode','cold_reservoir_K','temperature_source_mapping','boundary_correction','limitations'}
    ca,cb=a['network_contract'],b['network_contract']
    changed={k for k in ca.keys()|cb.keys() if ca.get(k)!=cb.get(k)}
    if changed!=allowed:raise ValueError('Unregistered physical parameter changed in the cold-boundary contrast')
    output.mkdir(parents=True);files=[]
    def register(path):files.append(dict(path=str(path),bytes=path.stat().st_size,sha256=sha256(path)))
    def save(fig,name):
        for extension in ('png','svg'):
            path=output/(name+'.'+extension);fig.savefig(path,dpi=300);register(path)
        plt.close(fig)
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.titlesize':10,
        'axes.spines.top':False,'axes.spines.right':False,'svg.fonttype':'none','savefig.facecolor':'white'})
    blue,orange,green='#0072B2','#D55E00','#009E73'
    rows=e['cycle_observations'];cycles=np.array([r['cycle'] for r in rows]);ends=np.array([r['stage_ends'][-1]['bus_temperature_K'] for r in rows])
    hotlow=np.array([r['stage_ends'][0]['SE_xM_range'] for r in rows]);coldhigh=np.array([r['stage_ends'][2]['SE_xM_range'] for r in rows])
    endpoint_T=[]
    for cycle in cycles:
        index=np.flatnonzero(t==cycle*10)
        if len(index)!=1:raise ValueError('Missing actual full-cycle endpoint')
        endpoint_T.append(temperatures(m,p[int(index[0])]))
    drift=np.max(abs(np.diff(np.array(endpoint_T),axis=0)),axis=1)
    fig,axes=plt.subplots(2,2,figsize=(8.6,6.0),layout='constrained')
    ax=axes[0,0];ax.plot(cycles,ends[:,2],color=blue,label='Cold sink');ax.plot(cycles,ends[:,3],color=orange,ls='--',label='Cold load')
    ax.axhline(m.c['initial']['bus_T_K'][2],color='#777777',ls=':',lw=.8,label='Initial cold temperature')
    ax.set(title='(a) Free cold-boundary temperatures',ylabel='Temperature (K)');ax.legend(frameon=False,fontsize=7.5)
    ax=axes[0,1];ax.fill_between(cycles,hotlow[:,0],hotlow[:,1],color=blue,alpha=.16);ax.plot(cycles,hotlow[:,0],color=blue,label='Before hot blow: minimum')
    ax.fill_between(cycles,coldhigh[:,0],coldhigh[:,1],color=orange,alpha=.16);ax.plot(cycles,coldhigh[:,1],color=orange,ls='--',label='Before cold blow: maximum')
    ax.set(title='(b) SE phase before each blow',ylabel='Martensite fraction',ylim=(-.03,1.03));ax.legend(frameon=False,fontsize=7.2,loc='center right')
    ax=axes[1,0];selected=rows[-10:];powers=np.array([r['integrated_metrics_Gauss5'] for r in selected])/10
    for j,label,color,style in ((2,'Eq.10: constant-cp stream',blue,'-'),(3,'Caloric enthalpy stream',orange,'--'),(4,'Cold-load link sensor',green,':')):
        ax.plot(cycles[-10:],powers[:,j],color=color,ls=style,label=label)
    ax.set(title='(c) Transient cycle-mean cooling terms',ylabel='Power (W)');ax.legend(frameon=False,fontsize=7.3)
    ax=axes[1,1];ax.semilogy(cycles[1:],drift,color=blue,marker='o',ms=2.5);ax.axhline(.05,color=orange,ls='--',lw=1,label='0.05 K endpoint criterion')
    ax.set(title='(d) All 97 temperature endpoints',ylabel='Maximum cycle drift (K)');ax.legend(frameon=False,fontsize=7.5)
    for ax in axes.flat:ax.set_xlabel('Completed cycle');ax.grid(axis='y',alpha=.16)
    fig.suptitle('Free cold-boundary control | 20 continuous transient cycles, not fixed-Tc performance',fontsize=10)
    save(fig,'Fig01_free_cold_C20_warmup_and_scope')
    cold_a=np.array([q['bus_T'][2] for q in pa]);cold_b=np.array([q['bus_T'][2] for q in pb])
    reaction=yb[:,mb.slices['cold_reservoir_heat']][:,0]
    energy_b=np.array([independent_energy(mb,z) for z in yb]);other=np.array([z[mb.slices['ledgers']][:3].sum() for z in yb])
    omitted=energy_b-energy_b[0]-other;included=omitted-reaction
    phase_difference=max(float(abs(q[k]-r[k]).max()) for q,r in zip(pa,pb) for k in ('xa','xr'))
    temperature_difference=max(float(abs(temperatures(ma,q)-temperatures(mb,r)).max()) for q,r in zip(pa,pb))
    fig,axes=plt.subplots(2,2,figsize=(8.6,5.9),layout='constrained')
    axes[0,0].plot(ta,cold_a,color=blue,label='Free cold boundary');axes[0,0].plot(tb,cold_b,color=orange,ls='--',label='Fixed reservoir')
    axes[0,0].set(title='(a) Actual cold-sink temperature',ylabel='Temperature (K)');axes[0,0].legend(frameon=False,fontsize=8)
    axes[0,1].plot(tb,reaction,color=orange);axes[0,1].set(title='(b) Fixed-reservoir reaction heat',ylabel='Cumulative heat into model (J)')
    for material,key,color in (('SMA','Ta',blue),('SE','Tr',green)):
        delta=np.array([np.mean(r[key])-np.mean(q[key]) for q,r in zip(pa,pb)])
        axes[1,0].plot(ta,delta,color=color,label=material+' solid mean')
    axes[1,0].set(title='(c) Fixed minus free: solid response',ylabel='Temperature difference (K)');axes[1,0].legend(frameon=False,fontsize=8)
    ax=axes[1,1];values=[omitted[-1],included[-1]]
    ax.bar([0,1],values,color=[orange,blue],width=.55);ax.set_xticks([0,1],['Cold source\nomitted','Complete\nboundary']);ax.set(title='(d) Endpoint energy accounting',ylabel='Unaccounted energy (J)')
    for j,v in enumerate(values):ax.annotate(f'{v:.3g}',(j,v),xytext=(0,5),textcoords='offset points',ha='center',fontsize=8)
    ax.margins(y=.22)
    for ax in (axes[0,0],axes[0,1],axes[1,0]):ax.set(xlabel='Cold-start elapsed time (s)',xlim=(0,20),xticks=[0,5,10,15,20])
    for ax in axes.flat:ax.grid(axis='y',alpha=.16);ax.ticklabel_format(axis='y',style='plain',useOffset=False)
    fig.suptitle('Cold-source constraint correction | same declared cold material and inventory, two cycles',fontsize=10)
    save(fig,'Fig02_fixed_cold_source_and_energy_boundary')
    path=output/'free_C20_cycle_summary.csv'
    with path.open('w',encoding='ascii',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['cycle','cold_sink_K','cold_load_K','SE_before_hot_blow_min_xM','SE_before_cold_blow_max_xM','all97_endpoint_temperature_drift_K'])
        writer.writerows((int(cycle),ends[j,2],ends[j,3],hotlow[j,0],coldhigh[j,1],'' if j==0 else drift[j-1]) for j,cycle in enumerate(cycles))
    register(path)
    path=output/'fixed_free_C2_source_comparison.csv'
    with path.open('w',encoding='ascii',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['time_s','free_cold_sink_K','fixed_cold_sink_K','fixed_external_reservoir_heat_J','energy_residual_without_cold_source_J','complete_energy_residual_J'])
        writer.writerows(zip(ta,cold_a,cold_b,reaction,omitted,included))
    register(path)
    summary=dict(schema='heatdrive_ecc_current_caloric_boundary_contrast_figures_v1',analysis_sha256=sha256(Path(__file__)),
        source_executions={str(root/'current_caloric_execution.json'):sha256(root/'current_caloric_execution.json') for root in (free20,free2,fixed2)},
        source_raw_sha256=[r['raw']['sha256'] for r in (e,a,b)],files=files,
        source_modes=['free_cold_C20_control','free_cold_C2_control','fixed_cold_C2_control'],
        physical_contract_changed_fields=sorted(changed),common_material_inventory_and_initial_states_except_source_constraint=True,
        fixed_free_C2_max_all_temperature_difference_K=temperature_difference,fixed_free_C2_max_phase_difference=phase_difference,
        fixed_C2_thermostat_heat_J=float(reaction[-1]),fixed_C2_without_source_energy_residual_J=float(omitted[-1]),
        fixed_C2_complete_energy_residual_max_J=float(abs(included).max()),
        figures_are_thermal_reference_not_native_Simscape_or_piston_results=True,
        steady_performance_or_validation_claimed=False)
    (output/'figure_and_boundary_contrast_manifest.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(summary))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('free20','free2','fixed2','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();build(a.free20.resolve(),a.free2.resolve(),a.fixed2.resolve(),a.output.resolve())
