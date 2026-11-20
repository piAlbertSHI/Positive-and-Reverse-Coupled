"""Diagnose native dependent coordinates and screen the one downstream edit."""
import argparse
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE
from Review_HeatDriveECC_SMARoutedColdProbe import peak, read_trace
from Run_HeatDriveECC_HHEXOrderFixture import MODEL, actual_rows, checked_inputs
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, sha256, verify_protected


def gradients(table,T,P):
    """Right-end bilinear slopes of the same native liquid property table."""
    tg,pg=table.grid;v=table.values
    i=np.clip(np.searchsorted(tg,T,side='right')-1,0,len(tg)-2)
    j=np.clip(np.searchsorted(pg,P,side='right')-1,0,len(pg)-2)
    ht= tg[i+1]-tg[i]
    hp=pg[j+1]-pg[j]
    xt,xp=(T-tg[i])/ht,(P-pg[j])/hp
    return (((v[i+1,j]-v[i,j])*(1-xp)+(v[i+1,j+1]-v[i,j+1])*xp)/ht,
            ((v[i,j+1]-v[i,j])*(1-xt)+(v[i+1,j+1]-v[i+1,j])*xt)/hp)


def old_defect(ex,stock,table):
    reports=[]
    for r,t,p in actual_rows(ex):
        arms={}
        for name,n in (('Upstream',1),('Downstream',1),('Segmented',4)):
            rows=[];pressures=[]
            for i in range(n):
                path=f'{MODEL}/{name}_Stock{i+1:02d}'
                get=lambda k,u: read_trace(p,path,k,u,t)
                T,P,V,M,E=(get(k,u) for k,u in (('T_I','K'),('p_I','Pa'),('volume','m^3'),
                                                               ('stored_mass','kg'),('stored_energy','J')))
                pressures.append(P)
                dt=np.diff(t)
                mass=dt*(get('mdot_A','kg/s')+get('mdot_B','kg/s'))[1:]
                energy=dt*(get('Phi_A','W')+get('Phi_B','W')+get('Q_H','W'))[1:]
                c=stock['compliance_m3_Pa']/n
                rho=table['rho']((T,P));u=table['u']((T,P))
                rt,rp=gradients(table['rho'],T,P);ut,up=gradients(table['u'],T,P)
                mt,mp=V*rt,V*rp+c*rho
                et,ep=mt*u+M*ut+stock['auxiliary_capacity_J_K']/n,mp*u+M*up+c*P
                doi=lambda a,b: np.diff(T)*a[1:]+np.diff(P)*b[1:]
                s={}
                for key,q,delta,jac in (('mass_kg',mass,np.diff(M),doi(mt,mp)),('energy_J',energy,np.diff(E),doi(et,ep))):
                    g,sized=q-delta,jac-delta
                    s[key]=dict(actual_endpoint_defect=float(g.sum()),
                        differential_EOS_prediction=float(sized.sum()),
                        actual_endpoint_cumulative_max_abs=float(abs(np.cumsum(g)).max()),
                        differential_error_to_endpoint_error_l2_ratio=float(np.linalg.norm(q-jac) /
                                                                           max(np.linalg.norm(g),1.e-40)))
                rows.append(s)
            A=np.stack(pressures,axis=1)
            arms[name]=dict(pressure_time_span_Pa=np.ptp(A,axis=0).tolist(),
                            common_pressure_spread_max_Pa=float(np.ptp(A,axis=1).max()),stocks=rows)
        reports.append(dict(step_s=r['step_s'],arms=arms))
    return reports


def pressure_enclosure(table, T, P, nominal, C, anchor, mass, probe_pressures, box):
    """Preserve measured relative pressures (except the moved port) and total charge."""
    q=np.column_stack((P,probe_pressures))
    lo,hi=box[0]-q.min(1),box[1]-q.max(1)

    def state(delta):
        p=P+delta[:,None]
        v=nominal+C*(p-anchor)
        return (table['rho']((T,p))*v).sum(axis=1),p,v

    ml,_,vl=state(lo)
    mh,_,vh=state(hi)
    if np.any(lo>=hi) or min(vl.min(),vh.min())<=0 or np.any(ml>mass) or np.any(mh<mass):
        raise ValueError('Fixed observed temperatures and relative pressures do not enclose the original charge')
    for _ in range(54):
        mid=(lo+hi)*.5
        left=state(mid)[0]<mass
        lo,hi=np.where(left,mid,lo),np.where(left,hi,mid)
    offset=(lo+hi)*.5;m,p,v=state(offset)
    err=peak(m-mass)
    probes=probe_pressures+offset[:,None]
    if err>1e-15 or np.any(p<box[0]) or np.any(p>box[1]) or np.any(probes<box[0]) or np.any(probes>box[1]):
        raise ValueError('Conditional pressure root did not respect its mass or physical boundaries')
    return dict(conditional_mass_residual_kg=err,common_added_pressure_range_Pa=[float(offset.min()),float(offset.max())],
        predicted_stock_pressure_ranges_Pa=np.stack((p.min(0),p.max(0)),axis=1).tolist(),
        predicted_pump_face_pressure_ranges_Pa=np.stack((probes.min(0),probes.max(0)),axis=1).tolist(),
        positive_volume_min_mL=float(v.min()*1e6),
        limits_are_actual_native_pressure_box_Pa=box, conditional_algebraic_not_a_new_coupled_simulation=True)


def coupled_readback(x,t,p,stock):
    e=x['e'];routes={r['block_path']:r for r in x['design']['routes']}
    fields=e['control_volumes']['endpoint_chamber_paths']
    get=lambda q,k,u: read_trace(p,q,k,u,t)
    read=lambda k,u: np.stack([get(f,k,u) for f in fields],axis=1)
    T,P,M=(read(k,u) for k,u in (('T_I','K'),('p_I','Pa'),('stored_mass','kg')))
    if np.ptp(M.sum(1))>1e-15:
        raise ValueError('The actual SMA charge is not constant')
    blocks={z['block_path']:z for z in e['control_volumes']['storage_blocks']}
    nominal=[];anchor=[];C=[]
    for i,k in enumerate(fields):
        row=routes.get(k)
        if row is None:
            block=blocks[k];volume=block['mask_parameters']['volume']
            if (block['source_file']!='ecc_inventory_endpoint.conservative_chamber' or volume['unit']!='m^3'
                    or peak(M[:,i]-x['table']['rho']((T[:,i],P[:,i]))*volume['value'])>1e-15):
                raise ValueError('The compiled pump-specific fixed volume contract changed')
        nominal.append(row['nominal_volume_m3'] if row else volume['value'])
        C.append(row['compliance_m3_Pa'] if row else 0.)
        anchor.append(row['p0_Pa'] if row else 0.)
    name=stock['block_path'];j=fields.index(name)
    fresh=P.copy()
    m=e['model_path']
    model=Path(m).stem
    sig=lambda n: get(model,n,'model-signal')[:,0]
    fresh[:,j]=sig('cv_hhex_sma_b_P_Pa')
    if peak(P[:,j]-sig('cv_hhex_sma_a_P_Pa'))>1e-6:
        raise ValueError('The source stock is no longer on the stage-3 pipe A face')
    probes=1e6*np.stack([sig('pump_pressure_sma_port_'+q+'_MPa') for q in 'ab'],axis=1)
    out=pressure_enclosure(x['table'],T,fresh,np.array(nominal),np.array(C),np.array(anchor),float(M[0].sum()),
                           probes,x['design']['pressure_design']['original_pressure_box_Pa'])
    return dict(out,stock_paths=fields,observed_snapshot_span_s=t[[0,-1]].tolist(),preserved_charge_kg=float(M[0].sum()),
         imposed_HHEX_B_minus_A_pressure_range_Pa=[float((fresh[:,j]-P[:,j]).min()),float((fresh[:,j]-P[:,j]).max())],
         no_temperature_or_flow_state_advanced=True)


def wiring(x,stock,valve):
    raw=wire_nets(record(x['e']['topology']),**LIQUID_WIRE)
    model=Path(x['e']['model_path']).stem
    only_root=lambda a: {k for k in a if k.split(':')[0].count('/')==1}
    def net(*expected):
        group,=(set(r) for r in raw if set(expected).issubset(r))
        return only_root(group)
    s,h=stock['block_path'],stock['pipe_temperature_proxy_path']
    v=valve['block_path']+':B'
    moved_probe=model+'/SMAStage3V6HHEXSideFluidTempSensor:A'
    a=net(h+':A',s+':A')
    b=net(s+':B',model+'/SMA_V2_HHEX_to_pump:A')
    c=net(h+':B',v,moved_probe)
    after=[(a-{s+':A'})|(b-{s+':B'}),(c-{v,moved_probe})|{s+':B'},{v,moved_probe,s+':A'}]
    if set.union(a,b,c)!=set.union(*after) or sum(map(len,after))!=len(set.union(*after)) or min(map(len,after))<2:
        raise ValueError('Relocation changed the observed root terminal set')
    return dict(previous_root_nets=list(map(sorted,(a,b,c))),target_root_nets=list(map(sorted,after)),
                HHEX_A_B_probes_stay_on_actual_pipe_faces=True,
                V6_probe_stays_on_the_valve_face=moved_probe,no_source_block_or_stock_recipe_changes=True)


def main(a):
    p=verified(a.inputs,a.inputs_sha256)
    if p['schema']!='ecc_sma_hhex_order_coupled_screen_inputs_v1' or p['production_recovery_allowed'] or p['table4_eligible']:
        raise ValueError('Only the registered read-only pressure screening is allowed')
    rr=p['V6_registration']
    req=argparse.Namespace(registration=REPO/rr['repo_path'],registration_sha256=rr['sha256'])
    s,_,x,source,stock,*_=checked_inputs(req)
    old=s['preceding']
    r=record(p['V6_readback'])
    ex=record(r['execution'])
    if (r['registration']['sha256']!=rr['sha256'] or not r['matched_fixture_physics_pass']
            or not r['comparison']['Downstream']['positive_late_outlet_and_tail_gain_both_steps']
            or r['full_cycle_eligible'] or r['production_recovery_allowed'] or ex['V6_fixed_observed_opening']!=1):
        raise ValueError('The one relocated circuit did not meet its bounded fixture scope')
    check=dict()
    for row in (*ex['runs'],*record(old['execution'])['runs']):
        check[row['packet']['path']]=row['packet']['sha256']
    verify_protected(check)
    t0=next(iter(x['full'].values()))['time_s']
    readback=[coupled_readback(x,t0,x['full'],stock),coupled_readback(x,*source,stock)]
    diagnosis=old_defect(record(old['execution']),stock,x['table'])
    out=Path(s['fresh_output_root'])/'coupled_order_screen.json'
    verify_protected(x['protected'])
    write(out,dict(schema='ecc_sma_hhex_order_coupled_screen_v1',inputs=info(a.inputs,a.inputs_sha256),
        prior_fixed_terminal_fixture=old['review'],accepted_V6_fixed_boundary_fixture=p['V6_readback'],
        old_differential_coordinate_diagnosis=diagnosis,conditional_relocation_mass_pressure_enclosure=readback,
        root_edit_contract=wiring(x,stock,s['outlet_valve']),full_coupled_simulation_called=False,
        failure_endpoint_tolerance_changed=False,from_history_state_imported=False,
        production_recovery_allowed=False,Table4_eligible=False))
    print('FINAL_JSON='+str(out)+' SHA256='+sha256(out))
    return 0


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--inputs',type=Path,required=True)
    cli.add_argument('--inputs-sha256',required=True)
    raise SystemExit(main(cli.parse_args()))
