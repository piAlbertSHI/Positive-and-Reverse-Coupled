"""Conservative local cold-half replay with two explicitly separate thermal interventions."""
import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import h5py
import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal, storage
from Analyze_HeatDriveECC_HHEXDownstreamWarmMargin import observed_cases
from Analyze_HeatDriveECC_HHEXStageSequencing import hhex_ports, isolated_net, sustained_index
from Analyze_HeatDriveECC_UniformPipeOperator import NATIVE_SOURCES
from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_TLDomainInventory import literal_vector
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, check_producer
from Review_HeatDriveECC_SMARoutedColdProbe import peak
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, sha256, verify_protected


N=21
DT=.001
NAMES=('observed_control','no_stock_delay','contact_units_normalized','both','double_film_at_native_contact')
MODELS=np.array([0,0,1,1,2])
SUPPLY=np.array([0.,1.,0.,1.,0.])
FLOW_MIN=.005
WINDOW=slice(5000,10000)  # Last point on the cold side of the 20 s event.
CONDUCTION_SHA='14BDCCA38DF0766B927ED04469A56A8DEFB7183E060618239CC4323C3BBCD0C6'


def film_inputs(model):
    with ZipFile(model) as z:
        root=ET.fromstring(z.read('simulink/systems/system_root.xml'))
        b,=(b for b in root.iter('Block') if b.get('Name')=='SMA_ThermalLiquidSettings')
        water={q.get('Name'):q.text for q in b.iter('P')}
        rows=[];thermal=[];controls={}
        for s in z.namelist():
            if not s.startswith('simulink/systems/') or not s.endswith('.xml'):
                continue
            blocks={b.get('Name',''):{q.get('Name'):q.text for q in b.iter('P')}
                    for b in ET.fromstring(z.read(s)).iter('Block')}
            for n,p in blocks.items():
                if n.startswith('HoldPipe_') and p.get('area')=='sma_article_pipe_fa':
                    rows.append((n,p));controls=blocks
                if n.startswith('HoldThermalGate_') and p.get('area')=='sma_pipe_fa':
                    thermal.append((n,p))
    if {n for n,_ in rows}!={f'HoldPipe_{i:03}' for i in range(1,N+1)} or len(rows)!=N:
        raise ValueError('Require the actual 21 shared SMA pipe blocks')
    names=('Re_lam','Re_tur','roughness','roughness_unit','Dh','length','Nu_lam','SourceFile')
    keys={tuple(p[k] for k in names) for _,p in rows}
    fields,=keys
    if fields[3:]!=('m','sma_article_pipe_Dh','sma_article_pipe_segment_l','sma_article_Nu',
                    'foundation.thermal_liquid.elements.pipe'):
        raise ValueError('Unexpected transport source or geometry expressions')
    canonical=('foundation.thermal.elements.conduction','foundation.enum.ConductionWallGeometry.Planar',
               'foundation.enum.ConstantVariableTabulated.Variable','sma_pipe_fa','m^2','1','m')
    props=('SourceFile','wall_geometry','thermal_type','area','area_unit','thickness','thickness_unit')
    if ({n for n,_ in thermal}!={f'HoldThermalGate_{i:03}' for i in range(1,N+1)} or len(thermal)!=N
            or {tuple(p[k] for k in props) for _,p in thermal}!={canonical}
            or controls['SharedSMAActiveThermalGate']['Function']!='max'
            or controls['HoldThermalGateCommandPS']['Unit']!='W/(K*m)'):
        raise ValueError('Saved commands do not feed the actual planar material conductivity')
    names=[]
    for stage in ('Hold','Cooldown'):
        x=controls[stage+'ThermalGateCommandFromWorkspace']
        if x['Interpolate']!='off':
            raise ValueError('Need actual zero-order-hold gate data')
        names.append(x['VariableName'])
    return tuple(map(float,fields[:3])),water,tuple(names)


def gate_schedule(workspace, hash_commands, names, t):
    base=Path(workspace['path'])
    verify_protected({str(base):workspace['sha256']})
    profiles=[]
    with h5py.File(base,'r') as f:
        face_area=float(f['sma_pipe_fa'][()].item())
        for name in names:
            x=f[name+'_time_s'][()].ravel().astype('<f8')
            v=f[name+'_values'][()].ravel().astype('<f8')
            if (x.shape!=v.shape or np.any(np.diff(x)<=0.) or np.any(v<=0) or not np.isfinite(v).all()
                    or t[0]<x[0] or t[-1]>x[-1]
                    or hashlib.sha256(x.tobytes()+v.tobytes()).hexdigest().upper()!=hash_commands[name]):
                raise ValueError('Archived numeric gate waveforms do not match the observed command')
            profiles.append(v[np.searchsorted(x,np.nextafter(t,np.inf),side='right')-1])
    return np.maximum(*profiles),face_area


def h_value(table,t,p):
    return table['u']((t,p))+p/table['rho']((t,p))


def invert_h(table,h,p):
    lo,hi=(np.full_like(h,k) for k in table['u'].grid[0][[0,-1]])
    if np.any(h<h_value(table,lo,p)) or np.any(h>h_value(table,hi,p)):
        raise ValueError('Measured advective inlet enthalpy outside the registered liquid domain')
    for _ in range(40):
        mid=(lo+hi)*.5
        left=h_value(table,mid,p)<h
        lo,hi=np.where(left,mid,lo),np.where(left,hi,mid)
    return (lo+hi)*.5


def wall_coefficients(flow, tf, ti, p, table, settings, shape, mask, gate, area_factor):
    """Actual pure directional finite-NTU branch plus radial conduction; frozen properties."""
    area,dh,length,nu=shape
    low,high,rough=mask
    grid=table['rho'].grid[0]
    if (settings['SourceFile']!='foundation.thermal_liquid.utilities.thermal_liquid_settings'
            or settings['table_dimensions']!='1' or settings['T_TLU_unit']!='K'
            or settings['k_TLU_2_unit']!='mW/m/K' or settings['nu_TLU_2_unit']!='mm^2/s'
            or not np.array_equal(literal_vector(settings['T_TLU']),grid)):
        raise ValueError('Unsupported saved water transport units')
    kvec=1e-3*literal_vector(settings['k_TLU_2'])
    nuvec=1e-6*literal_vector(settings['nu_TLU_2'])
    def properties(t):
        k=np.interp(t,grid,kvec)
        mu=np.interp(t,grid,nuvec)*table['rho']((t,p))
        pr=mu*table['cp']((t,p))/k
        return k,mu,pr
    k,mu,pr=properties(tf)
    ki,mui,pri=properties(ti)
    km,mum,prm=(k+ki)/2,(mu+mui)/2,(pr+pri)/2
    reynolds=flow*dh/(area*mum)
    if np.any(flow*dh/(area*mu)<=low/100):
        raise ValueError('The directional wall law was applied inside the flow-reversal blend')
    r=np.maximum(reynolds,1000.)
    f=(-1.8*np.log10(6.9/r+(rough/(3.7*dh))**1.11))**-2/8.
    nut=f*(r-1000.)*prm/np.maximum(1e-6,1.+12.7*np.sqrt(f)*(prm**(2./3.)-1.))
    u=np.clip((reynolds-low)/(high-low),0.,1.)
    nusselt=nu+(nut-nu)*u*u*(3.-2.*u)
    surface=area_factor*4.*area*length/dh
    power_capacity=flow*prm*km/mum
    gc=power_capacity*(-np.expm1(-np.minimum(30.,nusselt*km*surface/dh/power_capacity)))
    gd=k*surface/dh
    scale=gate/(gate+gc+gd)
    return gc*scale,gd*scale


def observe(d,t,design,model,workspace,commands):
    path=d['model']
    paths=[f'{path}/SMA/HoldPipe_{i:03}' for i in range(1,N+1)]
    route,=tuple(r for r in design['routes'] if r['tag']=='hhex_sma')
    stock,hexpipe=route['block_path'],route['pipe_temperature_proxy_path']
    hhex_ports(d,stock,hexpipe,True)
    nets=wire_nets(d['tl'],**LIQUID_WIRE)
    isolated_net(nets,path+'/SMA_V6_SMA_to_HHEX:A',paths[-1]+':B')
    for a,b in zip(paths,paths[1:]):
        isolated_net(nets,a+':B',b+':A')

    def get(p,k,u):
        return native_value(d,p,k,u)[WINDOW]

    def bed(k,u):
        return np.stack([get(p,k,u) for p in paths],axis=1)

    t=t[WINDOW]
    q=bed('mdot_B','kg/s')
    out=-bed('mdot_A','kg/s')
    phi=bed('Phi_B','W')
    ba=-get(stock,'mdot_A','kg/s')
    bh=-get(hexpipe,'mdot_B','kg/s')
    active=np.flatnonzero((q.min(1)>=FLOW_MIN)&(ba>=FLOW_MIN)&(bh>=FLOW_MIN))
    if active.size==0:
        raise ValueError('No directionally supported HHEX flow after reversal')
    k0=int(active[0])
    if not np.array_equal(active,np.arange(k0,len(t))) or peak(q-out)>1e-11 or peak(q[:,1:]-out[:,:-1])>1e-11:
        raise ValueError('Require actual continuous reverse routing after the existing 5 g/s inversion floor')
    if np.abs(np.diff(t)-DT).max()>1e-12 or k0==0:
        raise ValueError('Unexpected native cold-half clock or initial reversal')
    a=slice(k0,None)
    lookup,=set(d['assignment'][p] for p in paths)
    if lookup!=path+'/SMA_ThermalLiquidSettings':
        raise ValueError('SMA bed does not use the inspected saved liquid settings')
    table=d['tables'][lookup]
    thermal=wire_nets(d['thermal'])
    masses={r['path']:float(r['M'][0]) for r in storage(d) if r['path'] in paths}
    m=np.array([masses[p] for p in paths])
    options=d['options'];b=options['branch']
    lengths={r['mask_parameters']['length']['value'] for r in d['contract']['storage_blocks'] if r['block_path'] in paths}
    areas={r['mask_parameters']['area']['value'] for r in d['contract']['storage_blocks'] if r['block_path'] in paths}
    if lengths!={b['sma_pipe_length_m']/N} or areas!={b['sma_pipe_flow_area_m2']}:
        raise ValueError('Compiled fluid volume does not match the held geometry')
    shape=(b['sma_pipe_flow_area_m2'],b['sma_pipe_hydraulic_diameter_m'],next(iter(lengths)),b['sma_pipe_Nu'])
    for i,p in enumerate(paths,1):
        isolated_net(thermal,p+':H',f'{path}/SMA/HoldThermalGate_{i:03}:A')
    ta=signal(d,'SMA_Tx21_internal')[WINDOW]
    tr=signal(d,'SE_Tx21_internal')[WINDOW]
    raw=signal(d,'ECC_constitutive21_output')[WINDOW]
    p=bed('p_I','Pa')[a];tf=bed('T_I','K')[a]
    ti=invert_h(table,phi[a]/q[a],p)
    actual=bed('Q_H','W')[a]
    coeff=[]
    mask,props,names=film_inputs(model)
    k_command,face_area=gate_schedule(workspace,commands,names,t)
    if face_area!=shape[0]*b.get('sma_hydraulic_area_scale',1.):
        raise ValueError('Actual planar geometry is inconsistent with the measured runtime')
    conductivity=k_command[a,None]
    gate=conductivity*face_area  # Real planar thickness is exactly 1 m.
    for scale,g in ((1.,gate),(1.,conductivity),(2.,gate)):
        gc,gd=wall_coefficients(q[a],tf,ti,p,table,props,shape,mask,g,scale)
        coeff.append(np.stack((gc,gd)))
    nominal=np.stack([gc*(ta[a]-ti)+gd*(ta[a]-tf) for gc,gd in coeff])
    baseline=nominal[0]
    base_mag=np.linalg.norm(actual)
    norm_error=float(np.linalg.norm(baseline-actual)/base_mag)
    if norm_error>.10:
        raise ValueError(f'Frozen-wall reconstruction error is {norm_error:.6g}, above the predeclared 10% applicability bound')
    mass_before_floor=float(DT*np.maximum(q[1:k0,-1],0.).sum())
    mass_after_floor=float(DT*q[a,-1].sum())
    # Both traces represent delivered specific enthalpy, not a guessed temperature offset.
    h_stock=get(stock,'Phi_A','W')[a]/(-ba[a])
    h_hex=get(hexpipe,'Phi_B','W')[a]/(-bh[a])
    mismatch=(phi[a,-1]/q[a,-1])-h_stock
    if np.linalg.norm(q[a,-1]*mismatch)>0.02*np.linalg.norm(q[a,-1]*(h_hex-h_stock)):
        raise ValueError('Inlet includes a change not attributable to the observed HHEX stock')
    du=table['u'].grid[0]
    index=np.clip(np.searchsorted(du,tf,side='right')-1,0,du.size-2)
    left,right=du[index],du[index+1]
    cv=(table['u']((right,p))-table['u']((left,p)))/(right-left)
    cp=table['cp']((tf,p))
    cp_port=table['cp']((ti,p))
    bmeta={v['block_path']:v['mask_parameters'] for v in d['contract']['storage_blocks']}
    capacity=[]
    for material in ('SMA','SE'):
        for k in range(1,N+1):
            params=bmeta[f'{path}/{material}/Subsystem2/NodeMass_{k:02}']
            capacity.append(float(convert(params['mass']['value'],params['mass']['unit'],'kg')*
                convert(params['sp_heat']['value'],params['sp_heat']['unit'],'J/(K*kg)')))
    on=k_command[a]==k_command[a].max()
    resistance_share=coeff[0].sum(0)/gate
    data=dict(t=t,a=k0,ta=ta,tr=tr,x=raw[:,42:84],q_material=raw[:,:42],
        m=m,flow=q[a],tf=tf,ti=ti,cv=cv,cp=cp,cp_port=cp_port,
        observed_solid_capacity_J_per_K=np.asarray(capacity),
        thermo_bounds=table['u'].grid[0][[0,-1]],g=np.stack(coeff),force_wall=nominal-nominal[:1],
        boundary_h_delta=h_hex-h_stock,options=options)
    scope=dict(actual_absolute_window_s=t[[0,-1]].tolist(),first_supported_reverse_boundary_s=float(t[k0]),
        pre_floor_positive_mass_kg=mass_before_floor,modeled_positive_mass_kg=mass_after_floor,
        inlet_enthalpy_gap_max_J_kg=peak(mismatch),directional_wall_rel_L2_error=norm_error,
        directional_wall_max_abs_error_W=peak(baseline-actual),pipe_geometry_A_Dh_L_Nu=list(shape),
        observed_water_nominal_pipe_inventory_kg=float(m.sum()),fixed_send_pressure_and_flow_not_solved=True,
        max_SMA_fluid_forward_Euler_coefficient=float(max((DT*(q[a]*cp+y[1])/(m*cv)).max() for y in coeff)),
        verified_saved_planar_area_m2=face_area,verified_saved_planar_thickness_m=1.,
        saved_gate_command_conductivity_W_per_mK=[float(k_command[a].min()),float(k_command[a].max())],
        native_contact_G_W_per_K=[float(gate.min()),float(gate.max())],
        maximum_contact_resistance_share=float(resistance_share.max()),
        plateau_contact_resistance_share_p10_p50_p90=np.quantile(resistance_share[on],[.1,.5,.9]).tolist(),
        injected_specific_enthalpy_change_J_kg=[float((h_hex-h_stock).min()),float((h_hex-h_stock).max())])
    return data,scope


def prepare_material(options):
    a,r=(options['material'][k] for k in ('SMA','SE'))
    c=options['constitutive'];g=options['geometry']
    if (c['simulink_sample_time_s']!=DT or c['diagnostic_substeps']!=32
            or c['integration_scheme']!='bogacki_shampine_ode3'
            or c['rate_r_stage3_unload_1_per_s']!=c['rate_r_stage4_unload_1_per_s']
            or any(c[k]!=0 for k in ('se_loading_work_J_per_kg','se_unloading_work_J_per_kg',
                                    'se_unload_assist_Pa','se_load_hardening_Pa','phase_front_smoothing_1_per_s'))):
        raise ValueError('Require the previously admitted, cold-direction reduced material law')
    ratio=g['S_r_m2']/g['S_a_m2']
    den=g['L_a_m']*ratio/a['E_m_Pa']+g['L_r_m']/r['E_m_Pa']
    va=g['S_a_m2']*g['L_a_m']/N;vr=g['S_r_m2']*g['L_r_m']/N
    volume=np.repeat([va,vr],N)
    solid_mass=volume*np.repeat([a['rho_kg_per_m3'],r['rho_kg_per_m3']],N)
    return dict(stiffness=np.array([g['L_a_m']*a['epsilon_T'],g['L_r_m']*r['epsilon_T']])/den,
        strain=np.repeat([a['epsilon_T'],r['epsilon_T']],N),signed=np.repeat([-1.,1.],N),
        stress_ratio=np.array([ratio,1.]),modulus=np.repeat([a['E_m_Pa'],r['E_m_Pa']],N),
        As=np.repeat([a['T_As_K'],r['T_As_K']],N),span=np.repeat([a['T_Ms_K']-a['T_As_K'],
            r['T_Ms_K']-r['T_As_K']],N),
        slope=np.repeat([a['C_M_Pa_per_K'],r['C_A_Pa_per_K']],N),
        width=np.repeat([c['drive_width_a_Pa'],c['drive_width_r_Pa']],N),
        rate=np.repeat([c['rate_a_to_M_1_per_s'],c['rate_r_stage3_unload_1_per_s']],N),
        mass=solid_mass,volume=volume,latent=solid_mass*np.repeat([a['Delta_h_J_per_kg'],r['Delta_h_J_per_kg']],N),
        capacity=solid_mass*np.repeat([a['cp_J_per_kgK'],r['cp_J_per_kgK']],N))


def phase_step(x,t,p,substeps):
    """Same fixed-temperature within-tick compatible-stress RK3, no phase projection."""
    def stress(y):
        s=p['stiffness'][0]*(1-y[:,:N].mean(1))-p['stiffness'][1]*y[:,N:].mean(1)
        return (s[:,None]*p['stress_ratio']).repeat(N,axis=1)

    def rhs(y,s):
        drive=-p['signed']*(s-p['slope']*(t-p['As']-p['span']*y))
        return -p['signed']*p['rate']*(-np.expm1(-np.maximum(drive,0.)/p['width']))*np.where(p['signed']<0,1-y,y)

    h=DT/substeps
    old=x
    s0=stress(x)
    s=s0
    w=np.zeros_like(x)
    for _ in range(substeps):
        f=rhs(x,s)
        u=x+.5*h*f
        g=rhs(u,stress(u))
        u=x+.75*h*g
        q=rhs(u,stress(u))
        y=x+h*((2./9.)*f+(1./3.)*g+(4./9.)*q)
        sp=stress(y)
        eps=p['signed']*(p['strain']*(y-x)+(sp-s)/p['modulus'])
        w+=p['signed']*sp*eps*p['volume']
        x,s=y,sp
    return x,(p['latent']*(x-old)+w)/DT


def increment(flow,cp,cp_port,fluid_delta,solid_delta,gc,gd,area_drive,supply_h):
    """Each internal face and wall perturbation changes both neighboring energies with opposite signs."""
    h=cp*fluid_delta
    upstream_h=np.column_stack((h[:,1:],supply_h))
    adv_in=flow*upstream_h
    adv_out=flow*h
    heat=area_drive+gc*(solid_delta-upstream_h/cp_port)+gd*(solid_delta-fluid_delta)
    return adv_in-adv_out+heat,heat,adv_in[:,-1]-adv_out[:,0]


def solve(data,p,substeps):
    a=data['a'];t=data['t'];m=data['m'];arms=len(NAMES)
    ft=np.zeros((arms,N));st=np.zeros((arms,2*N))
    x=np.repeat(data['x'][[0]],arms,axis=0)
    phase=np.zeros((len(t),arms,2*N));phase[0]=x
    direct=np.zeros(arms);additional=np.zeros(arms);wall_delta=np.zeros(arms)
    max_closure=max_phase_error=max_q_error=max_delta=0.
    temperatures_range=[min(data['ta'].min(),data['tr'].min()),max(data['ta'].max(),data['tr'].max())]
    run=np.zeros((len(t),arms,3))
    for k in range(1,len(t)):
        u=k-a
        x,q=phase_step(x,np.r_[data['ta'][k-1],data['tr'][k-1]]+st/p['capacity'],p,substeps)
        max_phase_error=max(max_phase_error,peak(x[0]-data['x'][k]))
        max_q_error=max(max_q_error,peak(q[0]-data['q_material'][k]))
        if min(x.min(),1.-x.max()) < -1e-10:
            raise ValueError('Physical phase interval violated without projection')
        delta_q=q-q[0]
        if k>=a:
            ft_prev=ft/(m*data['cv'][max(0,u-1)])
            st_prev=st[:,:N]/p['capacity'][:N]
            fluid_power,wall,outer=increment(data['flow'][u],data['cp'][u],data['cp_port'][u],ft_prev,
                st_prev,data['g'][MODELS,0,u],data['g'][MODELS,1,u],data['force_wall'][MODELS,u],
                SUPPLY*data['boundary_h_delta'][u])
            ft+=DT*fluid_power
            st[:,:N]-=DT*wall
            wall_delta+=DT*wall.sum(1)
            direct+=DT*outer
            new_tf=data['tf'][u]+ft/(m*data['cv'][u])
            if np.any(new_tf<data['thermo_bounds'][0]) or np.any(new_tf>data['thermo_bounds'][1]):
                raise ValueError('Thermal surrogate departed from the actual water property envelope')
            max_delta=max(max_delta,peak(new_tf-data['tf'][u]))
            run[k,:,2]=new_tf[:,-1]
        st+=DT*delta_q
        additional+=DT*delta_q.sum(1)
        phase[k]=x
        temps=np.r_[data['ta'][k],data['tr'][k]]+st/p['capacity']
        temperatures_range[0]=min(temperatures_range[0],float(temps.min()))
        temperatures_range[1]=max(temperatures_range[1],float(temps.max()))
        max_closure=max(max_closure,peak(ft.sum(1)+st.sum(1)-direct-additional))
        run[k,:,0:2]=np.column_stack((temps[:,:N].mean(1),temps[:,N:].mean(1)))
    if max_closure>1e-8:
        raise ValueError(f'Local thermal perturbation ledger did not close: {max_closure:g} J')
    return phase,run,dict(substeps=substeps,actual_observed_phase_max_difference=max_phase_error,
        actual_observed_constitutive_W_max_difference=max_q_error,incremental_heat_ledger_max_residual_J=max_closure,
        max_perturbation_to_native_liquid_K=max_delta,solid_temperature_range_K=temperatures_range,
        advective_enthalpy_increment_J=direct.tolist(),phase_work_heat_increment_J=additional.tolist(),
        additional_SMA_solid_heat_to_fluid_J=wall_delta.tolist())


def summarize(data,phase):
    t=data['t']
    r=phase[:,:,N:]
    means=r.mean(2);worst=r.max(2);a=phase[:,:,:N].mean(2)
    scale=1.-data['options']['validation']['min_se_phase_swing']
    rows={}
    for i,name in enumerate(NAMES):
        def ready(v):
            k=sustained_index(v,scale)
            return None if k is None else float(t[k])
        rows[name]=dict(SMA_new_max=float(a[:,i].max()),SMA_phase_before_cold_blow=float(a[3499,i]),
            SE_mean_before_cold_blow=float(means[3499,i]),SE_worst_before_cold_blow=float(worst[3499,i]),
            SE_mean_end=float(means[-1,i]),SE_mean_ready_absolute_s=ready(means[:,i]),
            SE_worst_ready_absolute_s=ready(worst[:,i]))
    return rows


def main(a):
    # Read the intended, already reviewed execution and the actual isolated model; no state is imported.
    s,_,protected,design,plan,cases=observed_cases(a)
    proof=record(record(s)['cycle_readback'])
    e=record(proof['source'])
    model=info(Path(e['model_path']),e['model_sha256'])
    packet=record(a.sequencing)
    if (packet['schema']!='ecc_sma_hhex_stage_CV_and_blow_phase_timing_v1'
            or packet['source']['sha256']!=s['sha256'] or packet['production_recovery_allowed']):
        raise ValueError('Require readback of the identical physical 5 s source')
    protected[model['path']]=model['sha256']
    for name,want in NATIVE_SOURCES.items():
        protected[str(a.native_source/name)]=want
    conduction=a.native_source.parent.parent/'+thermal'/'+elements'/'conduction.ssc'
    protected[str(conduction)]=CONDUCTION_SHA
    workspace=info(Path(plan['workspace_path']),plan['workspace_sha256'])
    protected[workspace['path']]=workspace['sha256']
    protected[a.sequencing['path']]=a.sequencing['sha256']
    verify_protected(protected)
    tag=commit()
    code=info(Path(__file__))
    check_producer(Path(code['path']).name,tag,code['sha256'])
    d,t=cases['downstream_C2']
    x,scope=observe(d,t,design,Path(model['path']),workspace,e['command_hashes'])
    p=prepare_material(x['options'])
    if (scope['max_SMA_fluid_forward_Euler_coefficient']>=1. or
            np.max(DT*x['g'].sum(1)/p['capacity'][:N])>=1. or
            peak(p['capacity']-x['observed_solid_capacity_J_per_K'])>1e-12):
        raise ValueError('Incorrect physical solid capacity or explicit heat-stencil scale')
    phase32,temp32,b32=solve(x,p,32)
    if (b32['actual_observed_phase_max_difference']>1e-5 or
            b32['actual_observed_constitutive_W_max_difference']>1e-2):
        raise ValueError('The native 32-substep material replay differs from the observed control')
    # A different discretization does not represent the native heat trace bit-for-bit.
    # Test stability of the intervention, not identity to the 32-substep forcing.
    phase64,temp64,b64=solve(x,p,64)
    q32=summarize(x,phase32)
    diff=peak(phase64-phase32)
    if diff>1e-4:
        raise ValueError(f'The two reduced-phase resolutions do not agree: {diff:g}')
    readback=packet['cases']['downstream_C2']['SE_blow_phase_timing']['4']
    onset,=np.flatnonzero(np.abs(x['t']-readback['first_measured_piston_motion_s'])<1e-10)
    latest=readback['latest_optimistic_ready_absolute_s_for_registered_dose']
    for j,row in enumerate(q32.values()):
        row['SE_mean_at_original_piston_onset']=float(phase32[onset,j,N:].mean())
        row['SE_worst_at_original_piston_onset']=float(phase32[onset,j,N:].max())
        for tag in ('mean','worst'):
            ready=row[f'SE_{tag}_ready_absolute_s']
            row[f'optimistic_time_margin_for_{tag}_readiness_s']=None if ready is None else latest-ready
    verify_protected(protected)
    payload=dict(schema='ecc_sma_observed_cold_half_thermal_intervention_v1',execution_commit=tag,producer=code,
        source=s,sequencing=a.sequencing,model=model,workspace=workspace,readback_scope=scope,phase_resolution=[b32,b64],
        source_material_discretization=32,refinement_evaluates_only_sensitivity_to_material_subdivision=True,
        peak_phase_difference=diff,peak_temperature_difference_K=peak(temp64-temp32),arms=q32,
        refined_arms=summarize(x,phase64),
        arm_treatments=list(NAMES),first_actual_SE_piston_motion_s=readback['first_measured_piston_motion_s'],
        latest_optimistic_SE_readiness_for_dose_s=latest,
        thermal_approximation='observed native mass, hydrodynamics and nonconstitutive SE heat history held; '
            'incremental SMA enthalpy transport, finite NTU/radial wall exchange and both solid phase/work feedback '
            'evolved using frozen local liquid properties. No alternate hydraulic or SE-temperature-transport solution.',
        open_boundary_change='no_stock_delay applies measured HHEX pipe-out minus stock-out enthalpy at fixed SMA inflow '
            '(with its recorded boundary energy); not deletion of stock or pressure compliance.',
        contact_change='contact_units_normalized uses the declared command as W/K instead of W/(m*K)*A/L '
            'only on the bound cold-flow intervals. It does not change pipe wetted area.',
        film_area_change='double effective wall surface changes both finite-NTU and radial terms; '
            'does not claim unchanged hydrodynamic feasibility in actual hardware.',
        simulation_is_local_thermal_counterfactual=True,native_MATLAB_simulation_calls=0,state_imported=False,
        production_recovery_allowed=False,Table4_eligible=False)
    write(a.output,payload)
    print('COLD_HALF_THERMAL_SHA256='+sha256(a.output))
    return 0


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--post-exit',type=Path,required=True)
    cli.add_argument('--post-exit-sha256',required=True)
    cli.add_argument('--sequencing',type=Path,required=True)
    cli.add_argument('--sequencing-sha256',required=True)
    cli.add_argument('--native-source',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    a=cli.parse_args()
    a.sequencing=info(a.sequencing,a.sequencing_sha256)
    raise SystemExit(main(a))
