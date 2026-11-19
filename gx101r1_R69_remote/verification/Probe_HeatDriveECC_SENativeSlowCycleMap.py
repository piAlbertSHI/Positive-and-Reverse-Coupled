"""Test a conservative frozen-waveform map against unconsumed native cycles."""
import argparse
import csv
from math import pi, sqrt
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal
from Audit_HeatDriveECC_TLDomainInventory import literal_vector, scalar as mask_scalar
from Review_HeatDriveECC_SECompliantCycle import PISTON, scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import Chain, TICKS, info, verify_protected


STOCKS = ('SMA_buffer','SE_A','SE_B')


def scalar_mask(params, key, unit):
    source_unit = params[key+'_unit']
    if source_unit==unit:
        v, = literal_vector(params[key])
        return float(v)
    return mask_scalar(params[key],source_unit,unit)


def slx_parameters(path):
    with ZipFile(path) as slx:
        root = ElementTree.fromstring(slx.read('simulink/systems/system_root.xml'))
    blocks = {}
    for b in root.findall('Block'):
        name = b.attrib['Name']
        if name in blocks:
            raise ValueError('Ambiguous top-level model block')
        blocks[name] = {p.attrib['Name']:p.text for p in b.iter('P')}
    return blocks


def property_rows(tab, pressure):
    t,p = tab.grid
    return tab(np.column_stack((np.tile(t,len(pressure)),np.repeat(pressure,len(t))))).reshape(-1,len(t))


class FrozenWaveform:
    """Integrate only a local inventory; all coupled port and wall forcing is exogenous."""

    def __init__(self, trace, tables, definition, stage_ends):
        self.trace = trace
        self.t = tables['u'].grid[0]
        self.u = property_rows(tables['u'],trace['pressure'])
        self.rho = property_rows(tables['rho'],trace['pressure'])
        self.u_out = property_rows(tables['u'],trace['port_pressure'])
        self.dt = np.r_[0.,np.diff(trace['time'])]
        if len(self.dt)<2 or np.any(self.dt[1:]<=0) or trace['time'][0]!=0.:
            raise ValueError('Require the local, strictly increasing native clock')
        self.stage = np.searchsorted(stage_ends,(trace['time'][1:]+trace['time'][:-1])/2,side='right')
        self.dm = np.cumsum(self.dt*trace['mdot'])
        self.spring = trace['elastic']
        self.aux = definition['auxiliary_J_K']*(self.t-definition['reference_temperature_K'])
        g = definition['conductance_kg_s']; m = trace['mdot']; s = np.hypot(m,2*g)
        if not g>0 or np.any(self.rho<=0):
            raise ValueError('Require positive native conductance and density')
        # b=(s-m)/2; rationalize it on the inflow side to retain weak back-coupling.
        self.out_weight = np.where(m>=0,2*g*g/(s+np.maximum(m,0)),.5*(s-m))
        source_out = np.asarray([np.interp(T,self.t,u) for T,u in zip(trace['temperature'],self.u_out)])
        self.drive = trace['phi']+trace['heat']+trace['work']+self.out_weight*source_out
        self.b = self.out_weight*self.dt
        self.pv_pressure = definition.get('environment_Pa',0.)
        self.half_g_over_area = definition.get('half_g_over_area',0.)

    def initial_energy_at(self, temperature, mass):
        if not self.t[0]<=temperature<=self.t[-1] or not mass>0:
            raise ValueError('Starting data outside the measured property table')
        q = mass*(self.pv_pressure+self.half_g_over_area*mass)
        return float(np.interp(temperature,self.t,mass*self.u[0]+self.aux)+self.spring[0]
                     +q/np.interp(temperature,self.t,self.rho[0]))

    def advance(self, e0, m0):
        mass = m0+self.dm
        if np.any(mass<=0):
            raise ValueError('Nonpositive frozen-forcing liquid inventory')
        pV_coeff = mass*(self.pv_pressure+self.half_g_over_area*mass)
        linear_U = mass[:,None]*self.u+self.spring[:,None]+self.aux
        linear_lhs = linear_U+self.b[:,None]*self.u_out
        lhs = linear_lhs+pV_coeff[:,None]/self.rho
        if not np.isfinite(lhs).all() or np.any(np.diff(lhs,axis=1)<=0):
            raise ValueError('Energy state is not invertible on the specified temperature table')
        T,U,V,return_phi = (np.empty_like(mass) for _ in range(4))
        residual = 0.
        for i in range(len(mass)):
            target = e0 if i==0 else U[i-1]+self.dt[i]*self.drive[i]
            row = lhs[i]
            if not row[0]<=target<=row[-1]:
                raise ValueError(f'Frozen forcing left the property domain at index {i}')
            j = min(np.searchsorted(row,target,side='right')-1,len(row)-2)
            frac = (target-row[j])/(row[j+1]-row[j])
            a = linear_lhs[i,j]; da = linear_lhs[i,j+1]-a
            r = self.rho[i,j]; dr = self.rho[i,j+1]-r; coeff = pV_coeff[i]
            if coeff:
                for _ in range(3):
                    density = r+frac*dr
                    frac -= (a+frac*da+coeff/density-target)/(da-coeff*dr/(density*density))
            density = r+frac*dr
            left = a+frac*da+coeff/density
            residual = max(residual,abs(left-target))
            if not -1e-12<=frac<=1+1e-12:
                raise ValueError('Property inversion escaped its verified interpolation segment')
            T[i] = self.t[j]+frac*(self.t[j+1]-self.t[j])
            V[i] = mass[i]/density
            u_out = self.u_out[i,j]+frac*(self.u_out[i,j+1]-self.u_out[i,j])
            U[i] = left-self.b[i]*u_out
            return_phi[i] = (self.drive[i]-self.out_weight[i]*u_out
                             -self.trace['heat'][i]-self.trace['work'][i])
        return dict(temperature=T,energy=U,mass=mass,volume=V,phi=return_phi,max_step_residual_J=float(residual))


def role_definitions(chain, old_summary, data):
    ref = chain.reference[0]; root = slx_parameters(Path(ref['model_path']))
    port = old_summary['port_contract']; buffer = port['block_path']
    if port['model']!=info(Path(ref['model_path']),ref['model_sha256']):
        raise ValueError('Different frozen engine and buffer transport proof')
    for k in ('library_port_source','library_settings_source'):
        receipt = port[k]
        if info(Path(receipt['path']))!=receipt:
            raise ValueError('Changed installed port equation or property reference')
    b = root[buffer.rsplit('/',1)[1]]; c = root[PISTON.rsplit('/',1)[1]]
    if (b['SourceFile']!='ecc_buffer_coupled_offset.conservative_buffer' or
            c['SourceFile']!='ecc_se_rate.damped_piston'):
        raise ValueError('The replay is only for the installed compensator and damped piston')
    d_sma = data['assignment'][buffer]
    d_se = data['assignment'][data['model']+'/SE/HoldPipe_001']
    f = root[d_se.rsplit('/',1)[1]]
    if f['table_dimensions']!='1' or f['k_TLU_2_unit']!='mW/m/K' or f['T_TLU_unit']!='K':
        raise ValueError('Require the actual one-dimensional SE thermal-liquid settings')
    sma,se = data['tables'][d_sma],data['tables'][d_se]
    if not np.array_equal(literal_vector(f['T_TLU']),se['u'].grid[0]):
        raise ValueError('SE conductivity and audited EOS must share the compiled temperature grid')
    p_ref = scalar_mask(f,'p_atm','Pa'); ambient = [[293.15,p_ref]]
    K = float(np.interp(293.15,se['u'].grid[0],literal_vector(f['k_TLU_2']))*.001)
    area = scalar_mask(c,'port_area','m^2'); diameter = sqrt(4*area/pi)
    aspect = scalar_mask(f,'max_aspect_ratio','1') if 'max_aspect_ratio' in f else 5.
    G = K/float(se['cp'](ambient)[0])*area/min(diameter,aspect*diameter)
    p_tank = scalar_mask(b,'p_environment','Pa'); T_tank = scalar_mask(b,'reference_temperature','K')
    a_tank = port['tank_area_m2']; xy = [[T_tank,p_tank]]
    aux = a_tank*scalar_mask(b,'auxiliary_depth','m')*float((sma['cp'](xy)*sma['rho'](xy))[0])
    roles = dict(SMA_buffer=dict(reference_temperature_K=T_tank,auxiliary_J_K=aux,environment_Pa=p_tank,
        half_g_over_area=.5*port['gravity_m_s2']/a_tank,conductance_kg_s=port['conductance_kg_s']))
    for side in 'AB':
        roles['SE_'+side] = dict(reference_temperature_K=scalar_mask(c,'T_start_'+side,'K'),
            auxiliary_J_K=scalar_mask(c,'auxiliary_C_'+side,'J/K'),conductance_kg_s=G)
    return roles,dict(SMA_buffer=sma,SE_A=se,SE_B=se)


def stock_trace(data, name):
    time = data['time']
    if name=='SMA_buffer':
        path = data['model']+'/SMACommonCompensator'
        g = lambda n,u: native_value(data,path,n,u)
        temp,pressure,mass,energy,mdot,phi,heat,volume = (g(n,u) for n,u in (
            ('T_I','K'),('p_I','Pa'),('stored_mass','kg'),('stored_energy','J'),('mdot_A','kg/s'),('Phi_A','W'),
            ('Q_H','W'),('volume','m^3')))
        port_pressure = signal(data,'pump_pressure_sma_port_b_MPa').reshape(time.shape)*1e6
        work = elastic = np.zeros_like(time)
    else:
        side = name[-1]
        g = lambda n,u: scalar(data,PISTON,n+'_'+side,u)
        temp,pressure,mass,energy,mdot,phi,heat,volume,work,elastic = (g(n,u) for n,u in (
            ('T','K'),('p','Pa'),('stored_mass','kg'),('stored_energy','J'),('mdot','kg/s'),('Phi','W'),
            ('Q','W'),('volume','m^3'),('work','W'),('elastic_energy','J')))
        port_pressure = pressure
    return dict(time=time,temperature=temp,pressure=pressure,port_pressure=port_pressure,mass=mass,energy=energy,
                mdot=mdot,phi=phi,heat=heat,volume=volume,work=work,elastic=elastic)


def score(replay,actual,baseline):
    predicted = float(replay['energy'][-1]-replay['energy'][0]); observed = float(actual['energy'][-1]-actual['energy'][0])
    return dict(predicted_delta_U_J=predicted,observed_delta_U_J=observed,
        error_J=predicted-observed,unchanged_source_error_J=baseline-observed,
        endpoint_temperature_error_K=float(replay['temperature'][-1]-actual['temperature'][-1]),
        endpoint_energy_error_J=float(replay['energy'][-1]-actual['energy'][-1]),
        endpoint_mass_error_kg=float(replay['mass'][-1]-actual['mass'][-1]),
        same_phase_volume_error_max_mL=float(np.max(abs(replay['volume']-actual['volume']))*1e6),
        maximum_BE_replay_residual_J=replay['max_step_residual_J'])


def run(a):
    admission = verified(a.admission,a.admission_sha256)
    link = admission['slow_inventory_review']; summary = verified(Path(link['path']),link['sha256'])
    chain = Chain(a.registration,a.registration_sha256); chain.allow_extension(a.extension,a.extension_sha256)
    chain.resume(summary['sealed_progress'])
    n = chain.progress()['latest_mechanism_passed_cycle']; source_cycle = n-5
    if (not admission['public_thermal_pass'] or admission['qualified_fixed_Tc_outer'] or
            len(summary['cycle_readback'])!=10 or chain.reviews[-10:]!=[r['review'] for r in summary['cycle_readback']] or
            chain.progress()['last_candidate']!=admission['current_bounded_candidate']):
        raise ValueError('Require the sealed native 10-cycle window and its limited admission')
    selected = {}
    for cycle in range(source_cycle,n+1):
        r,_,_,d = chain.previous if cycle==n else chain.read_passed(chain.reviews[cycle-4],cycle)
        if r['absolute_cycle_ticks']!=[(cycle-1)*TICKS,cycle*TICKS]:
            raise ValueError('Invalid training or holdout window')
        selected[cycle] = {name:stock_trace(d,name) for name in STOCKS}
    definitions,tables = role_definitions(chain,summary,d)
    ends = np.asarray(d['options']['schedule']['stage_end_s']); all_rows=[]; models={}
    for name in STOCKS:
        train = selected[source_cycle][name]; waveform = FrozenWaveform(train,tables[name],definitions[name],ends)
        same = waveform.advance(train['energy'][0],train['mass'][0])
        self_error = {k:float(np.max(abs(same[k]-train[k]))) for k in ('energy','mass','temperature','volume')}
        if self_error['energy']>1e-7 or self_error['temperature']>1e-8 or self_error['mass']>1e-13:
            raise ValueError(f'{name} does not replay its reference equation: {self_error}')
        baseline = float(train['energy'][-1]-train['energy'][0]); rows=[]; E,M=train['energy'][-1],train['mass'][-1]
        for cycle in range(source_cycle+1,n+1):
            actual = selected[cycle][name]
            forecast = waveform.advance(actual['energy'][0],actual['mass'][0])
            rolled = waveform.advance(E,M); E,M=rolled['energy'][-1],rolled['mass'][-1]
            error = score(forecast,actual,baseline)
            phase = [float(np.sum((actual['phi'][1:]-forecast['phi'][1:])[waveform.stage==k]*
                waveform.dt[1:][waveform.stage==k])) for k in range(len(ends))]
            row = dict(stock=name,cycle=cycle,**error,multi_cycle_endpoint_error_J=float(E-actual['energy'][-1]),
                       native_minus_forecast_port_transfer_J_by_stage=phase)
            rows.append(row); all_rows.append(row)
        # Stay within observed same-phase starting temperatures; a local map is not a new OP.
        def start_temperature(row):
            return (row['SMA_buffer'] if name=='SMA_buffer' else row['SE_chambers'][name[-1]])['temperature_K'][0]
        lo,hi = sorted(start_temperature(row) for row in summary['cycle_readback'])[::9]
        returns=[]; starts=[]
        for temperature in (lo,hi):
            e_start=waveform.initial_energy_at(temperature,train['mass'][0]); starts.append(e_start)
            q=waveform.advance(e_start,train['mass'][0]); returns.append(float(q['energy'][-1]-e_start))
        rmse = lambda key: float(np.sqrt(np.mean([r[key]**2 for r in rows])))
        models[name] = dict(definition=definitions[name],training_self_replay_maxima=self_error,
            training_delta_U_J=baseline,conditional_forecast_RMS_J=rmse('error_J'),
            unchanged_source_RMS_J=rmse('unchanged_source_error_J'),
            observed_start_temperature_range_K=[lo,hi],frozen_returns_at_range_edges_J=returns,
            frozen_energy_residual_has_sign_bracket_in_observed_range=bool(returns[0]*returns[1]<=0),
            frozen_energy_map_secant=float(1+(returns[1]-returns[0])/(starts[1]-starts[0])),
            conditional_forecast_final_error_J=rows[-1]['error_J'],
            five_cycle_roll_final_endpoint_error_J=rows[-1]['multi_cycle_endpoint_error_J'],
            measured_training_source_mass_increase_kg=float(train['mass'][-1]-train['mass'][0]),
            holdout=rows)
    verify_protected(chain.protected)
    a.output.mkdir(); csv_file=a.output/'holdout_inventory_returns.csv'
    fields = [k for k in all_rows[0] if k!='native_minus_forecast_port_transfer_J_by_stage']
    with csv_file.open('x',encoding='utf-8',newline='') as f:
        writer = csv.writer(f); writer.writerow([*fields,*(f'native_minus_forecast_Phi_stage{k}_J' for k in range(1,5))])
        for row in all_rows:
            writer.writerow([*(row[k] for k in fields),*row['native_minus_forecast_port_transfer_J_by_stage']])
    out = a.output/'slow_cycle_map_review.json'
    write(out,dict(schema='ecc_se_native_frozen_inventory_map_holdout_v1',producer=info(Path(__file__)),
        source_admission=info(a.admission,a.admission_sha256),source_summary=link,
        training_cycle=source_cycle,holdout_cycles=[source_cycle+1,n],
        observations=chain.reviews[source_cycle-4:n-3],holdout_csv=info(csv_file),models=models,
        waveform_contract='Freeze actual pressure, signed mass flow, elastic energy, external inflow plus flow work, and piston work. '
            'Recompute only local storage and outflow enthalpy. Conditioned scores use entry mass/energy, not exit values.',
        physical_limit='No network feedback, pressure solution, or independent wall/PI/constitutive recurrence. '
            'An energy-only return bracket does not impose mass or full-state periodicity.',
        simulation_executed=False,operating_point_loaded_or_generated=False,
        native_steady_state_verified=False,accelerated_restart_allowed=False,qualified_fixed_Tc_outer=False,table4_eligible=False))
    print(f'FINAL_JSON={out.resolve()} SHA256={info(out)["sha256"]}')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('admission','registration','extension'):
        parser.add_argument('--'+flag,type=Path,required=True); parser.add_argument('--'+flag+'-sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    run(parser.parse_args())
