"""Read back the four wall-closure cases and plot thermal and native diagnostic evidence."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_CaloricSpatialStudy import checked_arm, table
from Review_HeatDriveECC_ReservoirBracket import axes_style, exact, save
from Run_HeatDriveECC_CaloricWallStudy import PLAN, ROUTE, factors
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


CASES = ('local_MC42','SMA_wall','SE_wall','both_walls')


def make_figures(output, records, loss, stroke):
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'svg.fonttype':'none'})
    fig, axes = plt.subplots(1,2,figsize=(7.6,3.1),layout='constrained')
    names = ('Local','SMA only','SE only','Both beds')
    for ax, key, label, scale in zip(axes, ('lift_K','SCP_W_g'), ('(a) Outlet temperature lift, Eq. 9 (mK)',
            '(b) Cooling power, Eq. 10 (mW/g SE)'), (1000.,1000.)):
        first = records[0][key]*scale
        values = [(r[key]*scale-first) for r in records]
        ax.bar(names,values,color=['#999999','#5976A3','#138176','#313F58'],width=.57)
        ax.axhline(0.,color='#777777',lw=.65)
        ax.set_ylabel('Change from local law')
        ax.set_title(label,loc='left',fontsize=9,pad=7)
        ax.set_ylim(-.045*max(values),1.2*max(values))
        for i,v in enumerate(values): ax.annotate(f'{v:+.2f}',(i,v),xytext=(0,4),textcoords='offset points',ha='center')
    fig.suptitle('Active bed wall law only: MC42, fixed cold reservoir, ten-cycle means')
    axes_style(axes); save(fig,output,'active_bed_wall_contrasts')

    fig, axes = plt.subplots(1,2,figsize=(7.6,3.2),layout='constrained')
    scopes = ('shared_C141_C150','single_compensator_cold_C2'); tick = ['Shared C141-150','Single comp. C1-2']
    x = np.arange(2); bottom = np.zeros(2)
    for key,label,col in (('SMA_bed_pipe_friction_W','SMA bed pipes','#246295'),('SMA_exchanger_pipe_friction_W','Exchanger pipes','#B16433'),
            ('SMA_unallocated_W','Other / unallocated','#A1A9B1')):
        value = np.array([loss[s]['mean_pump_and_wall_friction'][key] for s in scopes])
        axes[0].bar(x,value,.55,bottom=bottom,label=label,color=col);bottom += value
    axes[0].set(xticks=x,xticklabels=tick,ylabel='(a) SMA hydraulic power (W)',ylim=(0,17.5))
    axes[0].legend(frameon=False,loc='upper left',fontsize=8)
    for i, (route,label,color) in enumerate((('SE2','Stage-2 route','#246295'),('SE4','Stage-4 route','#B16433'))):
        groups = [[r for r in stroke if r['scenario']==s and r['route']==route] for s in scopes]
        active = np.array([np.mean([float(r['active_B_volume_m3'])*1e6 for r in group]) for group in groups])
        total = np.array([np.mean([float(r['whole_B_volume_m3'])*1e6 for r in group]) for group in groups])
        xp=x+(-.16 if i==0 else .16)
        axes[1].scatter(xp,active,marker='o' if i==0 else 's',color=color,label=label,zorder=3)
        axes[1].vlines(xp,active,total,color=color,lw=1.2,zorder=2)
        axes[1].scatter(xp,total,marker='_',s=125,color=color,zorder=3)
    axes[1].set(xticks=x,xticklabels=tick,xlim=(-.4,1.4),ylim=(4.16,4.48),ylabel='(b) Volume at SE source B (mL/cycle)')
    axes[1].legend(frameon=False,loc='upper left',fontsize=8)
    fig.suptitle('Native measured windows | marker to cap: outside-blow delivery')
    axes_style(axes); save(fig,output,'native_SMA_loss_and_SE_delivery')


def review(path, digest, output):
    run=verified(path,digest); plan=verified(PLAN,run['plan_sha256'])
    if (not run['all_wall_thermal_test_arms_complete'] or run['failures'] or run['production_recovery_allowed']
            or run['prior_states_imported'] or run['Table4_reproduction_claim']):
        raise ValueError('Require all four accepted diagnostic cases, not an engineering release')
    loss=verified(ROUTE,plan['route_loss_review_sha256'])
    with (ROUTE.parent/'SE_mass_and_volume_by_stroke.csv').open(encoding='utf-8',newline='') as f:
        if sha256(Path(f.name)) != loss['tables'][Path(f.name).name]: raise ValueError('Changed native stroke table')
        strokes=list(csv.DictReader(f))
    checked, rows = {}, []
    reference_root=Path(plan['baseline_root']); initial=None
    for name in CASES:
        folder=reference_root if name=='local_MC42' else path.parent/name
        c=reconstruct(verified(folder/'cold_contract.json',run['arm_results'][name]['cold_contract_sha256']))
        seal=verified(folder/'arm_contract.json',run['arm_results'][name]['arm_contract_sha256'])
        raw, info=checked_arm(name if name!='local_MC42' else 'mc42',c,folder,
            dict(arms={folder.name:run['arm_results'][name]},plan_sha256=seal['plan_sha256'],build_sha256=seal['compiled_build_sha256']),plan,[])
        entry=exact(raw,0.);np.testing.assert_array_equal(entry,c.initial_state())
        if initial is None: initial=entry
        else: np.testing.assert_array_equal(entry,initial)
        w=info['window']; end=w['actual_window_s'][1]
        phase=[exact(raw,end-delta)[c.slices['phase_r']] for delta in (6.5,5.,1.5,0.)]
        info['SE_phase_at_actual_stage_ends']=[dict(stage=i+1,mean=float(x.mean()),min=float(x.min()),max=float(x.max()))
            for i,x in enumerate(phase)]
        checked[name]=info
        rows.append(dict(arm=name,cycle_first=w['cycles'][0],cycle_last=w['cycles'][1],lift_K=w['Eq9_outlet_lift_K'],
            Eq10_W=w['Eq10_nominal_cp_W'],SCP_W_g=w['Eq10_SCP_W_g'],advective_W=w['caloric_advective_W'],
            cold_source_W=w['cold_source_boundary_W'],hot_input_W=w['source_net_heat_W'],SE_mass_g=w['mass_basis_SE_g']))
    effects=factors(run['arm_results'])
    if effects != run['comparative_effects']: raise ValueError('Factorial readback differs')
    output.mkdir(parents=True)
    table(output/'accepted_wall_windows.csv',rows)
    make_figures(output,rows,loss['summary'],strokes)
    figures={p.name:sha256(p) for p in sorted(output.iterdir())}
    write(output/'wall_and_route_readback.json',dict(schema='heatdrive_ecc_bed_wall_derived_evidence_v1',source_sha256=digest,
        same_actual_cold_state=True,checkpoints_and_independent_CV_readback=checked,factorial=effects,plots_and_table=figures,
        source_native_route_sha256=sha256(ROUTE),engineering_periodicity_or_COP_qualified=False,strict_Table4=False))
    print(figures)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True)
    p.add_argument('--sha256',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();review(a.run,a.sha256,a.output)
