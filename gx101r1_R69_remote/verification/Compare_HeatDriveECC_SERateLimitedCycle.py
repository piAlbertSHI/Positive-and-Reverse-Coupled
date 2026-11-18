"""Separate stable flow quality from delivery and define the next timing problem."""
import argparse
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_SEPistonCapacityC1 import displaced_mass_terms
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save
from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def frozen_density_volume_cap(rho,dt,nominal,rms):
    """Cauchy-Schwarz bound on sum(q/rho) at fixed positive native face density."""
    rho=np.asarray(rho)
    if rho.ndim!=1 or not len(rho) or not np.isfinite(rho).all() or rho.min()<=0 or min(dt,nominal)<=0 or rms<0:
        raise ValueError('Require a nonempty physical flow window')
    w=1./rho
    return float(dt*nominal*(w.sum()+rms*np.sqrt(len(w))*np.linalg.norm(w)))


def by_window(data,plan,review):
    dt=plan['step_s'];t=data['time'];check=plan['flow_readback'];rows=[]
    full_mL=1e6*plan['geometric_full_sweep_m3']
    for stage,side,a in ((2,'A',3.5),(4,'B',8.5)):
        x=lambda n,u:scalar(data,PISTON,n+'_'+side,u)
        q=-x('mdot','kg/s');r=x('face_rho','kg/m^3')
        terms=displaced_mass_terms(x('rho','kg/m^3'),x('cylinder','m^3'),x('elastic_volume','m^3'))
        i,k,l,z=[round(s/dt) for s in (a,a+check['settled_start_s'],a+check['settled_end_s'],a+1.5)]
        records=[]
        for name,h,b in (('start',i+1,k-1),('settled',k,l),('tail',l+1,z)):
            s=slice(h,b+1);st=terms[h-1:b]
            residual=float(abs(st.sum(axis=1)-dt*q[s]).max())
            if residual>1e-13:
                raise ValueError('Reported face flow does not match the measured mass displacement')
            records.append(dict(name=name,BE_left_right_s=[float(t[h-1]),float(t[b])],samples=b-h+1,
                observed_outward_mass_g=float(1e3*dt*q[s].sum()),observed_outward_face_volume_mL=float(1e6*dt*(q[s]/r[s]).sum()),
                observed_mass_terms_g=(1e3*st.sum(axis=0)).tolist(),mass_product_residual_max_kg=residual))
        phase=review['settled_flow'][stage-1]['explicit_boundary_sample_gate']
        if phase['samples']!=l-k+1:
            raise ValueError('The cap window is not the original settled gate')
        cap=1e6*frozen_density_volume_cap(r[k:l+1],dt,plan['nominal_mass_rate_kg_s'],phase['RMS_limit'])
        observed=sum(row['observed_outward_face_volume_mL'] for row in records)
        outside=records[0]['observed_outward_face_volume_mL']+records[2]['observed_outward_face_volume_mL']
        rows.append(dict(stage=stage,supply=side,windows=records,supply_face_volume_mL=observed,
            frozen_density_settled_volume_upper_bound_mL=cap,minimum_outside_settled_face_volume_for_nominal_mL=full_mL-cap,
            measured_outside_settled_face_volume_mL=outside,increase_needed_outside_volume_even_at_cap_mL=full_mL-cap-outside,
            observed_delivery_to_nominal_mL_shortfall=full_mL-observed))
    return rows


def compare(execution,digest,contract,review_file,review_sha,out):
    e=verified(execution,digest);r=verified(review_file,review_sha);spec=verified(contract,e['contract_sha256'])
    rate=verified(Path(spec['rate_limit_plan_path']),spec['rate_limit_plan_sha256'])
    old=verified(Path(rate['baseline_execution_path']),rate['baseline_execution_sha256'])
    review_path_old=Path(rate['baseline_readback_path'])
    r_old=verified(review_path_old,rate['baseline_readback_sha256'])
    if r['execution_sha256']!=digest or not r['rate_intervention_comparison']['admitted_as_single_cycle_rate_intervention']:
        raise ValueError('Require the admitted matched single-cycle experiment')
    plan=verified(Path(spec['blow_plan_path']),spec['blow_plan_sha256'])
    windows={};csvs={}
    for key,run,rev,rev_path in (('instantaneous',old,r_old,review_path_old),('rate_limited',e,r,review_file)):
        packet=run['packets']['drive'];p=Path(packet['path']);csv=rev_path.with_name('window_signals.csv')
        if sha256(p)!=packet['sha256'] or sha256(csv)!=rev['figure_source_csv_sha256']:
            raise ValueError('Changed comparison inputs')
        d=load(p);t=d[PISTON,'x']['time_s'];validate_grid(t,0,10,plan['step_s'])
        windows[key]=by_window(dict(time=t,drive=d),plan,rev)
        cols=np.genfromtxt(csv,names=True,delimiter=',')
        if not np.array_equal(t,cols['time_s']):
            raise ValueError('Comparison plots must use the actual common clock')
        csvs[key]=cols
    out.mkdir(parents=True)
    changes=[]
    for old_row,new_row in zip(windows['instantaneous'],windows['rate_limited']):
        change=[b['observed_outward_face_volume_mL']-a['observed_outward_face_volume_mL']
                for a,b in zip(old_row['windows'],new_row['windows'])]
        changes.append(dict(stage=new_row['stage'],start_settled_tail_volume_change_mL=change,total_change_mL=sum(change)))
    write(out/'delivery_and_timing_constraints.json',dict(schema='ecc_se_rate_matched_delivery_and_timing_v1',
        execution_sha256=digest,comparison_baseline_execution_sha256=rate['baseline_execution_sha256'],
        review_sha256=review_sha,comparison_baseline_review_sha256=rate['baseline_readback_sha256'],
        analysis_sha256=sha256(Path(__file__)),nominal_bed_void_sweep_mL=1e6*plan['geometric_full_sweep_m3'],
        term_order=['geometric_displacement','elastic_storage','density_accumulation'],cases=windows,
        signed_intervention_minus_nominal_wall=changes,
        volume_cap_scope='Illustrative necessary delivery if the measured face density were preserved and the original RMS gate were met; '
                         'peak gate, pressure, acceleration and coupled temperature still constrain any new waveform.',
        comparing_useful_delivery_to_nominal_sweep_not_a_paper_utilization_gate=True,
        motion_redesign_requires_pressure_and_end_rest=True,release_native_C20_or_Table4=False))
    plot(csvs,r,r_old,out)
    files={p.name:sha256(p) for p in sorted(out.iterdir()) if p.suffix in ('.png','.svg')}
    write(out/'figure_manifest.json',dict(figures=files,rate_review_sha256=review_sha,
        reference_review_sha256=rate['baseline_readback_sha256'],
        rate_CSV_sha256=r['figure_source_csv_sha256'],reference_CSV_sha256=r_old['figure_source_csv_sha256'],
        is_diagnostic_C1_not_paper_performance=True))
    print({'native_exchange':changes,'rate_volume_windows':windows['rate_limited']})


def plot(data,rate,base,out):
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.titlesize':11,
                         'legend.fontsize':8.5,'svg.fonttype':'none'})
    fig,panels=plt.subplots(2,2,figsize=(8.8,5.8),layout='constrained')
    fig.suptitle('Passive wall dynamics: matched native cold-cycle comparison')
    for k,(stage,start) in enumerate(((2,3.5),(4,8.5))):
        flow,p=panels[0,k],panels[1,k]
        for key,label,color,style in (('instantaneous','Instantaneous wall','#505050','--'),
                                      ('rate_limited','Rate-limited wall','#0072B2','-')):
            d=data[key];t=d['time_s'];u=t-start
            keep=(u>=.301-1e-12)&(u<=1.35+1e-12)
            flow.plot(u[keep],d[f'SE_{stage}_kg_s'][keep]*1e3,color=color,ls=style,lw=1.5,label=label)
            p.plot(t,d['p_'+('A' if k==0 else 'B')+'_Pa']*1e-6,color=color,ls=style,lw=1.35)
        flow.axhline(3.2,lw=.9,color='#A14D13',ls=':',label='3.2 g/s target')
        m=base['settled_flow'][stage-1]['explicit_boundary_sample_gate']['max_abs_relative_error']
        n=rate['settled_flow'][stage-1]['explicit_boundary_sample_gate']['max_abs_relative_error']
        title=('(a) Forward blow','(b) Reverse blow')[k]
        flow.set(title=f'{title} | peak error {100*m:.2f}% to {100*n:.2f}%',xlim=(.301,1.35),ylim=(2.82,3.35),
                 xlabel='Time from stage start (s)',ylabel='Inlet mass flow (g/s)')
        for a,b in ((3.5,5.),(8.5,10.)):
            p.axvspan(a,b,color='#E9F2EF',lw=0,zorder=0)
        p.axhline(.60,color='#A14D13',lw=.9,ls=':',label='Design lower bound')
        p.set(title=('(c) Chamber A','(d) Chamber B')[k],xlim=(0,10),ylim=(.57,1.07),xticks=[0,3.5,5,8.5,10],
              xlabel='Cycle time (s)',ylabel='Absolute pressure (MPa)')
    panels[0,0].legend(loc='lower right',frameon=False)
    panels[1,0].legend(loc='lower left',frameon=False)
    for a in panels.flat:
        a.title.set_ha('left');a.title.set_position((0.,1.))
    axes_style(panels.flat)
    save(fig,out,'fig01_matched_native_SE_wall_response')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('execution','contract','review','output'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--sha256',required=True);p.add_argument('--review-sha256',required=True)
    a=p.parse_args();compare(a.execution,a.sha256,a.contract,a.review,a.review_sha256,a.output)
