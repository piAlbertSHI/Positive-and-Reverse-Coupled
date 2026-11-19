"""Audit and plot the measured 20-cycle native trajectory, without a new solve."""
import argparse
import csv
from math import fsum
from pathlib import Path

import numpy as np

from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Review_HeatDriveECC_SEPrechargedC2 import temperatures
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import Chain, REPO, info, rolling_thermal, sha256


BUFFER = 'SMA_common_buffer'
PISTON_PAIR = 'SE_piston_liquid_and_elastic_stocks'
RMS_FIELDS = (
    ('temperature_endpoint','last_cycle_endpoint_drift_K','Endpoint temperature'),
    ('temperature_p99','last_cycle_same_phase_temperature_p99_drift_K','Temperature P99'),
    ('temperature_rms','last_cycle_same_phase_temperature_rms_drift_K','Temperature RMS'),
    ('phase_mean_extrema','last_cycle_phase_drift','Phase extrema'),
    ('phase_p99','last_cycle_same_phase_phase_p99_drift','Phase P99'),
    ('phase_rms','last_cycle_same_phase_phase_rms_drift','Phase RMS'),
)


def earlier_records(chain):
    base = chain.base
    c2 = verified(REPO/base['reference_review_relative_path'],base['reference_review_sha256'])
    c3 = verified(REPO/'outputs_storage_audit/SE_native_C3_20261118/cycle3_scoped_review.json',
                  'A59E3864B065031F3B9FF31D7D747DC2CBDF0D5E82CF11BDD88556D7A4822EF2')
    out = []
    for rec in c2['checked_cycle_windows']:
        body = verified(Path(rec['review_path']),rec['review_sha256'])
        out.append((body,{} if rec['cycle']==1 else c2['same_phase_readback'],None,None))
    out.append((c3['observed_mechanism_and_design'],c3['same_phase_C2_to_C3_drift'],None,None))
    return out


def cycle_data(chain):
    rows = earlier_records(chain)
    for n,link in enumerate(chain.reviews,4):
        r = verified(Path(link['path']),link['sha256'])
        pair = r['same_phase_C3_to_C4_drift'] if n==4 else r['consecutive_pair_drift']
        roll = r.get('rolling_thermal_screen')
        rows.append((r['observed_mechanism_and_design'],pair,roll,r['control_volume_ledger']))
    result = []
    for n,(record,pair,roll,ledger) in enumerate(rows,1):
        m = record['transient_EQ9_EQ10']
        d = pair.get('legacy_formula_on_observed_beds_and_sink_stocks',{})
        if not record['observed_scope_pass'] or not record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met']:
            raise ValueError(f'C{n} lacks mechanism approval for this figure')
        r = dict(cycle=n,absolute_window_s=[(n-1)*10,n*10],mechanism_pass=True,
              Eq9_K=m['Eq9_fixed_downstream_port_lift_K'],Eq10_W=m['Eq10_measured_pipe_flow_declared_cp_W'],
              Eq10_W_per_g=m['Eq10_diagnostic_W_per_g'],CHEX_sensor_W=m['all_cycle_CHEX_sensor_W'],
              active_SE_mass_g=m['active_SE_solid_mass_g'],pair={k:v['value'] for k,v in d.items()},
              rolling={k:v['value'] for k,v in roll['current_rolling_limits'].items()} if roll else {},
              energy_boundaries=record['energy_boundaries'])
        if ledger:
            r['inventories_J'] = {k:v['endpoint_energy_change_J'] for k,v in ledger['inventory_rows'].items()}
        result.append(r)
    return result


def endpoint_values(data):
    path = next(p for p,k in data['native'] if p.endswith('/SMACommonCompensator') and k=='stored_energy')
    data_out = {}
    for name in ('T_I','stored_mass','stored_energy','volume'):
        r = data['native'][path,name]
        data_out['buffer_'+name] = dict(unit=r['unit'],ends=r['values'][[0,-1],0].tolist())
    for side in 'AB':
        for name,unit in (('T','K'),('stored_mass','kg'),('stored_energy','J')):
            x = scalar(data,PISTON,f'{name}_{side}',unit)
            data_out[f'piston_{side}_{name}'] = dict(unit=unit,ends=x[[0,-1]].tolist())
    return data_out


def original_window_index(chain, sink_paths):
    p = chain.reference[2]
    opts = Path(p['source_root'])/'CV_options.mat'
    if sha256(opts)!=p['source_options_sha256']:
        raise ValueError('Independent MATLAB check must use the actual frozen options')
    segments = []
    for link in chain.reviews[-10:]:
        r = verified(Path(link['path']),link['sha256'])
        e = verified(Path(r['execution_path']),r['execution_sha256'])
        segments.append(dict(absolute_ticks=r['absolute_cycle_ticks'],
                             packets={g:e['packets'][g] for g in ('workspace','storage')}))
    if len(segments)!=10 or any(a['absolute_ticks'][1]!=b['absolute_ticks'][0]
                                for a,b in zip(segments,segments[1:])):
        raise ValueError('Require ten measured consecutive cycle packets')
    return dict(schema='ecc_se_native_rolling_window_index_v1',
                absolute_ticks=[segments[0]['absolute_ticks'][0],segments[-1]['absolute_ticks'][1]],
                sample_step_s=.001,sink_paths=sink_paths,options=info(opts,p['source_options_sha256']),
                segments=segments,production_recovery_allowed=False)


def original_sink_paths(labels):
    sinks = {}
    for p in labels[42:]:
        name = ('SHEX' if p.endswith('/SHEX/HotSinkMass') else
                'HHEX' if p.endswith('/HotSinkMass') else 'CHEX' if p.endswith('/ColdSinkMass') else None)
        if name is None or name in sinks:
            raise ValueError('Unexpected original thermal endpoint mapping')
        sinks[name] = p
    if set(sinks)!={'SHEX','HHEX','CHEX'}:
        raise ValueError('Missing an originally observed thermal sink')
    return sinks


def prepare(a):
    chain = Chain(a.registration,a.registration_sha256)
    chain.resume(info(a.progress,a.progress_sha256))
    final = verified(a.final,a.final_sha256)
    if (chain.progress()!=final['final_verified_progress'] or final['status']!='registered_bound_reached' or
            chain.progress()['latest_mechanism_passed_cycle']!=20):
        raise ValueError('Require the same completed C20 batch and sealed evidence')
    r,e,_,data = chain.previous
    rolling = rolling_thermal(chain.history,chain.limits)
    if rolling!=r['rolling_thermal_screen']:
        raise ValueError('Reconstructed native periodicity differs from the sealed run')
    rows = cycle_data(chain)
    last10 = rows[-10:]
    names = tuple(last10[-1]['inventories_J'])
    total = {k:fsum(row['inventories_J'][k] for row in last10) for k in names}
    final_dU = rows[-1]['inventories_J']
    partition = lambda g: (g[BUFFER]+g[PISTON_PAIR])/fsum(g.values())
    window = dict(sum_native_inventory_change_J=total,within_two_large_inventories_fraction=partition(total),
                  final_cycle_inventory_change_J=final_dU,final_cycle_two_inventory_fraction=partition(final_dU))
    _,_,_,labels = temperatures(data)
    sinks = original_sink_paths(labels)
    by_path = {p:name for name,p in sinks.items()}
    drift = np.diff(np.stack([row['T'] for row in chain.history[-10:]]),axis=0)**2
    groups = {'SMA bed':slice(0,21),'SE bed':slice(21,42)}
    for j,p in enumerate(labels[42:],42):
        groups[by_path[p]+' sink'] = slice(j,j+1)
    shares = {k:float(drift[:,:,cols].sum()/drift.sum()) for k,cols in groups.items()}
    if not np.isclose(sum(shares.values()),1,rtol=0,atol=1e-13):
        raise ValueError('Temperature drift attribution does not partition the observed coordinates')
    summary = dict(schema='ecc_se_native_c20_diagnostic_summary_v1',chain_final=info(a.final,a.final_sha256),
        sealed_progress=info(a.progress,a.progress_sha256),current_operating_point=chain.progress()['last_candidate'],
        chronological_source_reviews=chain.reviews,cycles=rows,
        rolling_thermal=rolling,temperature_squared_drift_share=shares,inventory_window=window,
        current_inventory_endpoints=endpoint_values(data),absolute_window_s=[100,200],unqualified_ten_cycle_means={
            k:fsum(row[k] for row in last10)/10 for k in ('Eq9_K','Eq10_W','Eq10_W_per_g','CHEX_sensor_W')},
        all_observed_mechanisms_pass=True,scientific_steady_state_pass=False,table4_eligible=False,
        performance_claim='Measured native transient; the ten cycles were not taken after periodic steady state.',
        section='The inventory partition is an observed energy budget; it does not establish a parameter sensitivity.')
    a.output.mkdir()
    index = a.output/'thermal_window_index.json'
    write(index,original_window_index(chain,sinks))
    sp = a.output/'diagnostic_summary.json';write(sp,summary)
    columns = [s[0] for s in RMS_FIELDS]
    with (a.output/'cycle_metrics.csv').open('x',encoding='utf-8',newline='') as stream:
        writer = csv.writer(stream)
        fields = ('cycle','Eq9_K','Eq10_W','Eq10_W_per_g','CHEX_sensor_W','active_SE_mass_g')
        writer.writerow([*fields,*('pair_'+k for k in columns),*('rolling_'+k for k in columns)])
        for row in rows:
            writer.writerow([*(row[k] for k in fields),*(row[f].get(k,'') for f in ('pair','rolling') for k in columns)])
    print(dict(index_sha256=sha256(index),summary_sha256=sha256(sp),inventory_window=window,
               temperature_squared_drift_share=shares,unqualified_ten_cycle_means=summary['unqualified_ten_cycle_means']))


def plot(a):
    from Review_HeatDriveECC_ReservoirBracket import axes_style, plt

    s = verified(a.summary,a.summary_sha256)
    q = verified(a.matlab_check,a.matlab_check_sha256)
    if (q['schema']!='ecc_se_native_original_thermal_recheck_v1' or q['index_sha256']!=sha256(a.index) or
            q['absolute_ticks']!=[100000,200000] or q['sample_count']!=100001 or
            q['original_evaluator_sha256']!=sha256(REPO/'Evaluate_HeatDriveECC_Periodicity.m') or
            q['simulation_executed'] or not q['joined_values_not_interpolated_or_edited']):
        raise ValueError('Require the unchanged original MATLAB check on this observed window')
    original,current = q['original_statistics'],s['rolling_thermal']['current_rolling_limits']
    for name,field,_ in RMS_FIELDS:
        if abs(original[field]-current[name]['value'])>3e-12:
            raise ValueError('Native roll and original verifier disagree: '+name)
    if original['periodic_steady_state']!=s['rolling_thermal']['public_periodic_pass'] or original['periodic_steady_state']:
        raise ValueError('This figure pack is for the genuine C20 transient only')
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.labelsize':9.5,'axes.titlesize':10.5,
                         'legend.fontsize':8,'pdf.fonttype':42})
    blue,green,red,gray = '#196596','#0E795F','#AE5632','#515961'
    a.output.mkdir()

    def save(fig,name):
        for ext in ('png','pdf'): fig.savefig(a.output/f'{name}.{ext}',dpi=300)
        plt.close(fig)

    rows = s['cycles'];n = np.array([r['cycle'] for r in rows])
    def series(category,key):
        return [r[category].get(key,np.nan) for r in rows]

    fig,ax = plt.subplots(1,3,figsize=(11.3,3.55),layout='constrained')
    for axis,key,unit,title in zip(ax[:2],('temperature_rms','phase_rms'),('K','1'),
                                    ('(a) Same-phase temperature','(b) Same-phase fraction')):
        axis.semilogy(n,series('pair',key),'o-',ms=3.4,lw=1.4,color=blue,label='Adjacent cycles')
        axis.semilogy(n[9:],series('rolling',key)[9:],'s-',ms=3.4,lw=1.5,color=red,label='Last 10 cycles')
        axis.axhline(current[key]['limit'],color=gray,ls='--',lw=1,label='Original limit')
        axis.set(xlabel='Cycle',ylabel=f'RMS difference ({unit})',title=title,xticks=[5,10,15,20],xlim=(1.8,20.5))
    ax[0].legend(frameon=False,loc='upper right')
    value = [current[name]['value']/current[name]['limit'] for name,_,_ in RMS_FIELDS]
    ax[2].barh(range(6),value,color=[red if x>1 else green for x in value],height=.55)
    ax[2].axvline(1,color=gray,ls='--',lw=1)
    ax[2].set(title='(c) C11-C20 rolling gate',yticks=range(6),yticklabels=[s[2] for s in RMS_FIELDS],
              xlabel='Observed / limit',xlim=(0,1.58))
    ax[2].invert_yaxis()
    for j,x in enumerate(value): ax[2].text(x+.032,j,f'{x:.2f}',va='center',fontsize=8)
    axes_style(ax);save(fig,'fig01_native_c20_periodicity')

    fig,ax = plt.subplots(1,3,figsize=(10.25,3.15),layout='constrained')
    for axis,key,label,title in zip(ax,('Eq9_K','Eq10_W','Eq10_W_per_g'),
            ('Outlet lift (K)','Cooling rate (W)','Specific cooling power (W/g)'),
            ('(a) Eq. 9','(b) Cooling boundaries','(c) Eq. 10 / SE mass')):
        axis.plot(n,[r[key] for r in rows],'o-',color=blue,ms=3.5,lw=1.45,label='Eq. 10' if key=='Eq10_W' else None)
        axis.set(xlabel='Cycle',ylabel=label,title=title,xticks=[1,5,10,15,20],xlim=(.5,20.5))
    ax[1].plot(n,[r['CHEX_sensor_W'] for r in rows],'s--',color=green,ms=3.15,lw=1.35,label='CHEX wall sensor')
    ax[1].legend(frameon=False,loc='lower right')
    fig.suptitle('Native transient only | Active SE mass: 41.817 g',fontsize=10.5)
    axes_style(ax);save(fig,'fig02_native_c20_transient_performance')

    fig,ax = plt.subplots(1,2,figsize=(8.45,3.3),layout='constrained')
    subset = rows[7:]
    b = np.array([r['inventories_J'][BUFFER] for r in subset])
    p = np.array([r['inventories_J'][PISTON_PAIR] for r in subset])
    rest = np.array([fsum(r['inventories_J'].values()) for r in subset])-b-p
    for y,color,label in ((b,blue,'SMA buffer'),(p,red,'SE chambers'),(rest,gray,'Other inventories')):
        ax[0].plot(n[7:],y,'o-',color=color,ms=3.4,lw=1.4,label=label)
    ax[0].axhline(0,color='.5',lw=.7)
    ax[0].set(title='(a) Storage per cycle',xlabel='Cycle',ylabel='Endpoint energy change (J)',xticks=[8,11,14,17,20])
    ax[0].legend(frameon=False,loc='center right')
    parts=s['temperature_squared_drift_share']
    val=[100*x for x in parts.values()]
    ax[1].barh(range(len(parts)),val,color=[blue,green,gray,gray,gray],height=.57)
    ax[1].set(title='(b) C11-C20: observed temperature',xlabel='Share of squared difference (%)',
              yticks=range(len(parts)),yticklabels=list(parts),xlim=(0,max(val)*1.22))
    ax[1].invert_yaxis()
    for j,x in enumerate(val): ax[1].text(x+1,j,f'{x:.1f}',va='center',fontsize=8)
    axes_style(ax);save(fig,'fig03_native_c20_storage_tail')
    write(a.output/'figure_manifest.json',dict(summary=info(a.summary,a.summary_sha256),
          checked_original_MATLAB=info(a.matlab_check,a.matlab_check_sha256),window_index=info(a.index),
          generator_sha256=sha256(Path(__file__)),native_transient_only=True,table4_eligible=False,
          figures={f.name:sha256(f) for f in sorted(a.output.iterdir())}))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action',required=True)
    first,second = (sub.add_parser(k) for k in ('prepare','plot'))
    for group,paths,digests in ((first,('registration','progress','final','output'),('registration','progress','final')),
                                (second,('summary','matlab-check','index','output'),('summary','matlab-check'))):
        for name in paths: group.add_argument('--'+name,type=Path,required=True)
        for name in digests: group.add_argument('--'+name+'-sha256',required=True)
    a=p.parse_args()
    (prepare if a.action=='prepare' else plot)(a)
