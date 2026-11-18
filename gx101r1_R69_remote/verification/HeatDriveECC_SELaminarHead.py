"""Recover the series bed resistance from deployed geometry and native temperature."""
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import literal_vector
from HeatDriveECC_TraceColumns import load


def stock_series(stock,block,state,unit,t):
    r=stock[block,state]
    if r['values'].shape!=(len(t),1) or not np.array_equal(r['time_s'],t):
        raise ValueError('SE resistance requires aligned native temperatures and pressures')
    return convert(r['values'][:,0],r['unit'],unit)


def laminar_head(case,plan,t,mass_rate):
    model=Path(case['model_path']);sr=case['packets']['storage'];raw=Path(sr['path'])
    options=Path(plan['source_root'])/'CV_options.mat'
    if sha256(model)!=case['model_sha256'] or sha256(raw)!=sr['sha256'] or sha256(options)!=plan['source_options_sha256']:
        raise ValueError('Change in native model, hydraulics options or stored pipe observables')
    dims=loadmat(options,simplify_cells=True,variable_names=['options'])['options']['branch']
    A,D,L=(dims[key] for key in ('se_pipe_flow_area_m2','se_pipe_hydraulic_diameter_m','se_pipe_length_m'))
    group=[];liquid=[]
    with ZipFile(model) as z:
        for member in z.namelist():
            if not member.startswith('simulink/systems/') or not member.endswith('.xml'):
                continue
            for block in ET.fromstring(z.read(member)).iter('Block'):
                f={p.get('Name'):p.text for p in block.iter('P')}
                if f.get('Dh')=='se_article_pipe_Dh':
                    if f['area']!='se_article_pipe_fa' or f['length']!='se_article_pipe_segment_l' or float(f['length_add'])!=0.:
                        raise ValueError('Changed SE pressure-loss geometry terms')
                    group.append((block.get('Name'),float(f['Re_lam'])))
                if 'nu_TLU_2' in f and f.get('T_TLU')==plan['fluid_settings']['T_TLU']:
                    liquid.append(f)
    names=[f'HoldPipe_{i:03d}' for i in range(1,22)]
    if sorted(k for k,_ in group)!=names or len({r for _,r in group})!=1 or len(liquid)!=1:
        raise ValueError('Need all 21 deployed native laminar settings and one specific SE fluid table')
    limits=group[0][1];f=liquid[0]
    if f['nu_TLU_2_unit']!='mm^2/s' or f['T_TLU_unit']!='K' or f['table_dimensions']!='1' or min(A,D,L)<=0.:
        raise ValueError('Unexpected viscosity units or geometry')
    temp=literal_vector(f['T_TLU']);nu=1e-6*literal_vector(f['nu_TLU_2'])
    if len(nu)!=len(temp) or np.any(nu<=0.) or np.any(np.diff(temp)<=0.):
        raise ValueError('Invalid native viscosity table')
    paths=['heatdrive_ecc_coupled_se21/SE/'+n for n in names]
    inventory={r['block_path']:r for r in case['control_volumes']['storage_blocks']}
    for n in paths:
        row=inventory[n];mask=row['mask_parameters'];mode=row['model_modes']
        if (mode['inertia']!='false' or mode['dynamic_compressibility']!='false' or mask['area']['value']!=A
                or abs(mask['length']['value']-L/21)>1e-15):
            raise ValueError('Laminar pressure-only law does not cover this pipe stock')
    r=load(raw)
    def observe(state,unit):return np.column_stack([stock_series(r,n,state,unit,t) for n in paths])
    T=observe('T_I','K');p=observe('p_I','Pa');density=observe('rho_I','kg/m^3')
    if T.min()<temp[0] or T.max()>temp[-1]:
        raise ValueError('Frozen native bed temperatures left the viscosity domain')
    viscosity=np.interp(T,temp,nu);weights=np.ones(21);weights[[0,-1]]=.5
    resistance=32.*(L/21.)*(viscosity@weights)/(A*D**2)
    observed=p[:,-1]-p[:,0];re_per_flow=D/(density*viscosity*A)
    summary=[]
    for stage,a,sign in ((2,3.5,1),(4,8.5,-1)):
        k=(t>=a+.301-1e-12)&(t<=a+1.35+1e-12)
        drop=sign*observed[k];predicted=resistance[k]*abs(mass_rate[k])
        relative=float(abs(drop/predicted-1.).max())
        if np.any(drop<=0.) or relative>.01:
            raise ValueError('Measured center head does not qualify as a laminar series resistance')
        re=abs(mass_rate[k,None])*re_per_flow[k]
        summary.append(dict(stage=stage,relative_error_max=relative,center_head_error_RMS_Pa=float(np.sqrt(np.mean((drop-predicted)**2))),
                            native_Re_min_max=[float(re.min()),float(re.max())]))
    data=dict(A_m2=A,Dh_m=D,length_m=L,model_sha256=case['model_sha256'],storage_sha256=sr['sha256'],
        minimum_and_maximum_native_temperature_K=[float(T.min()),float(T.max())],max_Re_at_5_g_s_frozen_T=float(.005*re_per_flow.max()),
        laminar_transition_Re=limits,stage_checks=summary,source_sha256=sha256(Path(__file__)),
        pipe_inertia_and_dynamic_compressibility_disabled=True,
        scope='First to last center, end half segments excluded; no change to heat transfer, geometry or material.')
    return resistance,data
