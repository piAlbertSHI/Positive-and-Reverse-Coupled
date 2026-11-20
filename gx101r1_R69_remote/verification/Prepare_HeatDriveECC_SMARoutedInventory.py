"""Size routed SMA hydraulic storage from a sealed cold reference, not SCP."""
import argparse
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE
from Review_HeatDriveECC_SESharedPistonFixture import native_scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256


MODEL = 'heatdrive_ecc_coupled_se21'
ROUTES = ('shex', 'hhex_sma')
VALVES = ('SMA_V1_SHEX_to_pump', 'SMA_V2_HHEX_to_pump')
NEW = ('SMA_SHEX_RoutedInventory', 'SMA_HHEX_RoutedInventory')
DT = .001
STOP_TICKS = 500


def paired_nets(original, current, change):
    old, new = (wire_nets(x, **LIQUID_WIRE) for x in (original, current))
    plans = []
    for tag, valve, name, branch in zip(ROUTES, VALVES, NEW, change['restored_wire_neighbors']):
        key = MODEL+'/'+valve+':A'
        [before], [now] = ([g for g in nets if key in g] for nets in (old, new))
        retired = branch['retired_leaf_key']
        peers = sorted(x for x in now if x.count('/')==1)
        if (set(before) != set(now) | {retired} or set(peers) != set(branch['remaining_wire_keys'])
                or len(peers)<3 or key not in peers):
            raise ValueError(f'{tag} does not have the registered original suction net')
        plans.append(dict(tag=tag, block_path=MODEL+'/'+name, former_stock_port=retired,
                          original_full_net=sorted(now), root_peers=peers, valve_port=key))
    return plans


def pressure_edges(density, T, P, low, high):
    """Keep the recorded 4-way relative pressure offsets; find feasible common head."""
    offset = P-P[:,1:2]
    lower = np.max(low-offset,axis=1)
    upper = np.min(high-offset,axis=1)
    if np.any(lower>=upper):
        raise ValueError('Recorded pressure offsets do not fit the candidate band')
    L, H = lower[:,None]+offset, upper[:,None]+offset
    # An exact band edge can round outside by a few ulps, not by a solver tolerance.
    eps = 8*np.spacing(float(np.max(high)))
    if max(float((low-L).max()),float((H-high).max()))>eps:
        raise ValueError('Pressure edge arithmetic does not close')
    L,H = np.maximum(low,L),np.minimum(high,H)
    return lower,upper,L,H,density((T,L)),density((T,H)),offset


def pressure_design(density, T, P, V, box, B_probe):
    if np.any(np.diff(density.values,axis=1)<=0) or np.any(density.values<=0):
        raise ValueError('Need positive pressure-monotone liquid EOS')
    p0 = P[0]
    lo,hi = box
    original = pressure_edges(density,T,P,np.full(4,lo),np.full(4,hi))
    _,_,L0,H0,rl,rh,_ = original
    m0 = float(density((T[0],p0))@V)

    def deficits(k):
        a = (rl*(V+k*(L0-p0))).sum(1)-m0
        b = m0-(rh*(V+k*(H0-p0))).sum(1)
        return dict(excess_at_floor_kg=float(a.max()),excess_tick=int(a.argmax()),
                    shortage_at_ceiling_kg=float(b.max()),shortage_tick=int(b.argmax()))

    B_upper = float(V[1]/max(p0[1]-L0[:,1]))
    # Even zero liquid in B cannot rescue a surplus in the three other rigid stocks.
    no_B = density((T[:,[0,2,3]],np.full((len(T),3),lo)))@V[[0,2,3]]-m0
    band = np.stack((p0+(lo-p0)/2,p0+(hi-p0)/2))
    a,b,L,H,rl2,rh2,offset = pressure_edges(density,T,P,*band)
    w = np.r_[0.,0.,V[2:]]
    lden = -(rl2*(L-p0))@w
    hden = (rh2*(H-p0))@w
    if min(lden.min(),hden.min())<=0:
        raise ValueError('Half-margin band does not bracket the two routed reference faces')
    required = np.max(np.stack(((rl2@V-m0)/lden,(m0-rh2@V)/hden)),axis=0)
    k = float(np.nextafter(required.max(),np.inf))
    C = k*w
    if k<=0 or np.any(V+C*(lo-p0)<=0):
        raise ValueError('No positive-volume two-route design on this shared normalized law')

    def mass(p):
        q = p[:,None]+offset
        return (density((T,q))*(V+C*(q-p0))).sum(1)

    for _ in range(54):
        mid=(a+b)/2
        below=mass(mid)<m0
        a,b=np.where(below,mid,a),np.where(below,b,mid)
    q=(a+b)[:,None]/2+offset
    v=V+C*(q-p0)
    err=float(abs(mass((a+b)/2)-m0).max())
    if (err>1e-15 or np.any(v<=0) or np.any(q<lo) or np.any(q>hi)):
        raise ValueError('Constructed mass witness violates its nominal scope')
    return dict(original_pressure_box_Pa=box, reference_pressures_Pa=p0.tolist(),
                original_B_fixture=deficits(np.array([0.,B_probe,0.,0.])),
                exclusive_positive_B_slope_m3_Pa=B_upper,
                positive_B_upper_limit=deficits(np.array([0.,B_upper,0.,0.])),
                rigid_three_stock_floor_even_if_B_empty_kg=float(no_B.max()),
                rigid_three_stock_floor_tick=int(no_B.argmax()),
                relative_strain_per_Pa=k, fixed_cavity_compliance_m3_Pa=C.tolist(),
                used_half_one_sided_window_Pa=band.tolist(),
                witness_pressure_ranges_Pa=np.stack((q.min(0),q.max(0)),axis=1).tolist(),
                witness_volume_ranges_m3=np.stack((v.min(0),v.max(0)),axis=1).tolist(),
                witness_mass_residual_kg=err, limiting_tick=int(required.argmax()))


def stock_restart_free_recipe(old, m0, E0, p0, table):
    """Keep mass and extended energy; leave old static load at a fixed datum."""
    fields = lambda k: np.array([r[k] for r in old])
    Tref = fields('reference_temperature_K')
    M = m0*fields('initial_mass_kg')/fields('initial_mass_kg').sum()
    pa = fields('p_environment_Pa')
    area = fields('tank_area_m2')
    Ca = area*fields('auxiliary_depth_m')*table['rho']((Tref,pa))*table['cp']((Tref,pa))
    def coordinates(offset):
        T = Tref+offset
        V = M/table['rho']((T,p0))
        # No motion of this preload datum; only the new wall potential can vary.
        datum=(pa+M*fields('gravity_m_s2')/(2*area))*V
        U=M*table['u']((T,p0))
        return T,V,datum,Ca*offset,U
    def mismatch(offset):
        _,_,d,e,u = coordinates(offset)
        return float((d+e+u).sum()-E0)
    offset=brentq(mismatch,-.1,.1,xtol=2e-14)
    T,V,datum,aux,U=coordinates(offset)
    if abs(mismatch(offset))>1e-8:
        raise ValueError('Independent cold-energy reconstruction failed')
    return [dict(nominal_volume_m3=float(V[i]), p0_Pa=float(p0[i]), T0_K=float(T[i]),
                 mass0_kg=float(M[i]), liquid_U0_J=float(U[i]), auxiliary_T_reference_K=float(Tref[i]),
                 auxiliary_capacity_J_K=float(Ca[i]), auxiliary_U0_J=float(aux[i]),
                 frozen_preload_datum_J=float(datum[i]), E0_J=float(datum[i]+aux[i]+U[i]))
            for i in range(2)], float(offset)


def prepare(registry):
    if registry['schema']!='ecc_sma_routed_inventory_design_inputs_v1':
        raise ValueError('Unknown design contract')
    inputs=registry['inputs']
    data={key:verified(REPO/row['path'],row['sha256']) for key,row in inputs.items()}
    ref,old,bound = (data[k] for k in ('reference','old_inventory','original_bounds'))
    if (not ref['collection_complete'] or ref['window_s']!=[0,20] or ref['complete_state_imported']
            or ref['topologies']['tl_sha256']!=inputs['current_tl']['sha256']
            or ref['contract_sha256']!=inputs['native_program']['sha256']
            or bound['original_model']['sha256']!=ref['model_sha256']):
        raise ValueError('Reference, model boundary, and original program are not the same arm')
    ref_arm, = (r for r in data['old_execution']['cases'] if r['law']=='full_EOS')
    if ref_arm['CV_packet']['contract_file_sha256']['tl_topology']!=inputs['original_tl']['sha256']:
        raise ValueError('Original route map is not the hashed full-EOS arm')
    change = ref['control_volumes']['common_SMA_compensator']['change']
    if ref['control_volumes']['common_SMA_compensator']['design_sha256'] != inputs['old_inventory']['sha256']:
        raise ValueError('Wrong legacy stock formation record')
    plans = paired_nets(data['original_tl'],data['current_tl'],change)
    w=ref['packets']['storage']
    storage_path=Path(w['path'])
    if sha256(storage_path)!=w['sha256']:
        raise ValueError('Changed native storage')
    obs=load(storage_path)
    time=np.arange(20001)*DT
    def series(name, leaf, unit):
        r=obs[name,leaf]
        if r['values'].shape!=(len(time),1) or not np.allclose(r['time_s'],time,rtol=0,atol=8*np.spacing(time[-1])):
            raise ValueError(f'{name}/{leaf}: not the native C2 clock')
        return native_scalar(r['values'][:,0],r['unit'],unit)
    g=bound['geometry']
    params,=(r['parameters'] for r in ref['control_volumes']['settings_tables'] if r['block_path']==g['fluid_settings'])
    tab=energy_tables(params)
    pump=g['chambers_at_pump_AB']
    hx=[next(r['block_path'] for r in ref['control_volumes']['hex_channel_records'] if r['tag']==tag) for tag in ROUTES]
    p=np.column_stack([series(name,'p_I','Pa') for name in pump+hx])
    T=np.column_stack([series(name,'T_I','K') for name in pump+hx])
    oldstocks=old['original_buffers']
    if [r['block_path']+':A' for r in oldstocks]!=[r['former_stock_port'] for r in plans]:
        raise ValueError('Cold stock identities do not match the actual nets')
    common=g['compensator']
    m0=float(series(common,'stored_mass','kg')[0])
    E0=float(series(common,'stored_energy','J')[0])
    recipe,dT=stock_restart_free_recipe(oldstocks,m0,E0,p[0,2:],tab)
    B = data['fixture_receipt']
    r4 = data['fixture_execution']
    executed, = (x for x in B['roots'][3]['evidence_and_generated_models'] if x['path']=='inline_B_fixture_execution.json')
    if (not B['local_component_scope_pass'] or B['qualified_for_coupled_recovery_or_table4']
            or not r4['collection_complete'] or executed['sha256']!=inputs['fixture_execution']['sha256']):
        raise ValueError('Incorrect fixture scope')
    T[0,2:]=[r['T0_K'] for r in recipe]
    vol=np.array(g['chamber_volumes_m3']+[r['nominal_volume_m3'] for r in recipe])
    result=pressure_design(tab['rho'],T,p,vol,bound['C28']['original_pressure_box_Pa'],r4['geometry']['compliance_m3_Pa'])
    if result['rigid_three_stock_floor_even_if_B_empty_kg']<=0:
        raise ValueError('This design does not show the stated reason to distribute the wall displacement')
    for row,coords,pipe,c in zip(plans,recipe,hx,result['fixed_cavity_compliance_m3_Pa'][2:]):
        row.update(coords)
        row.update(compliance_m3_Pa=c, pipe_temperature_proxy_path=pipe, area_m2=old['compensator']['port_area_m2'])
    return dict(schema='ecc_sma_routed_inventory_cold_prefix_v1',reference=inputs['reference'],
                native_program=inputs['native_program'],sources=inputs,baseline_storage=info(storage_path,w['sha256']),
                pressure_design=result, retired=common, routes=plans,
                actual_common_mass0_kg=m0,actual_common_E0_J=E0,common_recipe_temperature_offset_K=dT,
                start_s=0,stop_s=STOP_TICKS*DT,step_s=DT,
                proxy_admission_scope='Four cold-reference pressure offsets and two HX cell temperatures are conditional design loads, not new solved stock histories.',
                joint_intervention_not_factorial=True, preserve_actual_SMA_pump_power_mode=True,
                full_cycle_eligible=False, production_recovery_allowed=False, table4_eligible=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('registration','output'):
        parser.add_argument('--'+k,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    a=parser.parse_args()
    p=prepare(verified(a.registration,a.registration_sha256))
    p.update(registration=info(a.registration,a.registration_sha256),producer=info(Path(__file__)))
    write(a.output,p)
    print(f'FINAL_JSON={a.output} SHA256={sha256(a.output)}')
