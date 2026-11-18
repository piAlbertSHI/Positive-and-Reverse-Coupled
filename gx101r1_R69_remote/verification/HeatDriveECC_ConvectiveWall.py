"""A native-inspired inlet-film alternative within the caloric model, not native EOS."""
import ctypes as ct
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import numpy as np

from HeatDriveECC_ProgrammedReservoir import CompiledCaloric, Parameters
from Reference_HeatDriveECC_ConservativeTransport import advective_faces
from Run_HeatDriveECC_CaloricSpatialStudy import PythonEvaluator


def source_transport_tables(slx, model):
    """Use the actual stored literal settings, not viscosity fitted to the new trajectory."""
    liquids, pipes = {}, []
    with ZipFile(slx) as archive:
        for entry in archive.namelist():
            if not entry.startswith('simulink/systems/') or not entry.endswith('.xml'): continue
            for block in ET.fromstring(archive.read(entry)).iter('Block'):
                name = block.attrib['Name']; fields = {p.attrib.get('Name'):p.text for p in block.iter('P')}
                if 'nu_TLU_2' in fields:
                    key = 'SMA' if name == 'SMA_ThermalLiquidSettings' else 'SE'
                    if key in liquids: raise ValueError('Ambiguous deployed liquid table')
                    liquids[key] = fields
                if name.startswith('HoldPipe_') and 'roughness' in fields: pipes.append(fields)
    regimes = {(float(p['Re_lam']), float(p['Re_tur']), float(p['roughness']), p['roughness_unit']) for p in pipes}
    if len(pipes) != 42 or len(regimes) != 1 or set(liquids) != {'SMA', 'SE'}:
        raise ValueError('Expected exactly the shared 42-pipe native parameter witness')
    lo, hi, eps, unit = next(iter(regimes))
    if unit != 'm' or not 1000 <= lo < hi or eps <= 0: raise ValueError('Unsupported roughness/Re parameter basis')
    results = {}
    for name, d in liquids.items():
        f = model.fluids[name]
        def vector(key):
            text = d[key].strip()
            if not (text.startswith('[') and text.endswith(']')): raise ValueError('Require a literal native vector')
            a = np.array([float(v) for v in text[1:-1].split(';')]); return a
        if (d['table_dimensions'] != '1' or d['T_TLU_unit'] != 'K' or d['rho_TLU_4_unit'] != 'kg/m^3'
                or d['nu_TLU_2_unit'] != 'mm^2/s' or not np.array_equal(vector('T_TLU'), f.t)):
            raise ValueError('Wall closure should use the same temperature table and explicit units')
        mu = 1e-6*vector('nu_TLU_2')*vector('rho_TLU_4')
        pr = mu*f.cp/f.k
        if not np.isfinite([mu, pr]).all() or np.min([mu, pr]) <= 0: raise ValueError('Invalid reference transport knots')
        results[name] = dict(mu_Pa_s=mu.tolist(), Pr=pr.tolist(), relative_basis='1D native viscosity/density knots; caloric cp/k',
            roughness_m=eps, Re_lam=lo, Re_tur=hi)
    return results


def smooth(x, left, right):
    u = np.clip((x-left)/(right-left), 0., 1.)
    return (3.-2.*u)*u**2


def heat_at_wall(fluid, gp, surface, dh, area, nu_lam, gate, flow, temperature, ta, tb, solid):
    """Eliminate the wall temperature with the same heat leaving solid and entering fluid."""
    mu = lambda t:np.interp(t, fluid.t, gp['mu_Pa_s'])
    pr = lambda t:np.interp(t, fluid.t, gp['Pr'])
    k = fluid.conductivity(temperature); mass_rate = abs(flow)
    def film(inlet):
        mu_m = .5*(mu(temperature)+mu(inlet)); pr_m = .5*(pr(temperature)+pr(inlet))
        k_m = .5*(k+fluid.conductivity(inlet)); re = mass_rate*dh/(area*mu_m)
        r = np.maximum(re, 1000.)
        f = 1./(-1.8*np.log10(6.9/r+(gp['roughness_m']/(3.7*dh))**1.11))**2
        nu_t = (f/8)*(r-1000.)*pr_m/np.maximum(1e-6,1.+12.7*np.sqrt(f/8)*(pr_m**(2./3.)-1.))
        nusselt = nu_lam+(nu_t-nu_lam)*smooth(re,gp['Re_lam'],gp['Re_tur'])
        c = mass_rate*pr_m*k_m/mu_m
        return c*(-np.expm1(-np.minimum(30.,surface*nusselt*k_m/(dh*c))))
    if flow:
        sign = np.sign(flow)
        w = smooth(flow*dh/(area*mu(temperature)), -gp['Re_lam']/100., gp['Re_lam']/100.)
        ca, cb = sign*w*film(ta), -sign*(1.-w)*film(tb)
    else:
        ca = cb = 0.
    gd = k*surface/dh
    wall = (gate*solid+gd*temperature+ca*ta+cb*tb)/(gate+gd+ca+cb)
    q = gd*(wall-temperature)+ca*(wall-ta)+cb*(wall-tb)
    return q, wall


class ReferenceWall(PythonEvaluator):
    def evaluate(self, y, stage, rate):
        d = super().evaluate(y,stage,rate)
        m = self.model; c = m.c; p = m.unpack(y); s = m.slices
        cfg = c['wall_intervention']; mask = cfg['active_mask']
        for j,(key,bed,solid) in enumerate((('SMA','bed_a','solid_a'),('SE','bed_r','solid_r'))):
            if not (mask & (1<<j)) or (j and stage in (1,3)): continue
            positive = stage <= 2 if j==0 else stage==4
            flow = c['mass_flow_kg_s'][key]*(1. if positive else -1.)
            inlet = p['buffer_h'][1 if positive else 2] if j else p['h']['shex' if positive else 'hhex_a'][0]
            f, item = m.fluids[key], m.components[bed]
            t_sol, t_liq = p['Tr' if j else 'Ta'], p['T'][bed]
            surface = item['surface_m2']/m.n; dh = item['Dh_m']
            faces = f.temperature(advective_faces(p['h'][bed],flow,inlet,inlet,order=2,limiter='MC')/flow)
            gate, nu = c['active_thermal_gate_G_W_K'][key], c['bed_Nu'][key]
            q, _ = heat_at_wall(f, cfg['properties'][key], surface,dh,item['area_m2'],nu,gate,flow,t_liq,faces[:-1],faces[1:],t_sol)
            local = nu*f.conductivity(t_liq)*surface/dh
            dq = q-(local*gate/(local+gate))*(t_sol-t_liq)
            d[s[bed]] += dq; d[s[solid]] -= dq
        return d


class NativeWallParams(ct.Structure):
    _fields_ = [('enabled',ct.c_int),('mu',(ct.c_double*32)*2),('pr',(ct.c_double*32)*2),
        ('roughness',ct.c_double*2),('Re_lam',ct.c_double*2),('Re_tur',ct.c_double*2)]


class CompiledWall(CompiledCaloric):
    def __init__(self, model, dll):
        super().__init__(model,dll)
        if model.n != 42 or model.c['advection_order'] != 2: raise ValueError('Wall qualification is MC42 only')
        cfg = model.c['wall_intervention']; self.wall = NativeWallParams(); self.wall.enabled = cfg['active_mask']
        if self.wall.enabled not in (1,2,3): raise ValueError('Unknown active wall treatment')
        for j,key in enumerate(('SMA','SE')):
            p = cfg['properties'][key]; n = len(model.fluids[key].t)
            for output, prop in (('mu','mu_Pa_s'),('pr','Pr')):
                values = p[prop]
                if len(values)!=n or not np.isfinite(values).all() or min(values)<=0:
                    raise ValueError('Invalid active wall property table')
                getattr(self.wall,output)[j][:n] = values
            for output, prop in (('roughness','roughness_m'),('Re_lam','Re_lam'),('Re_tur','Re_tur')):
                getattr(self.wall,output)[j] = p[prop]
        size = self._dll.caloric_wall_law_bytes; size.argtypes = []; size.restype = ct.c_size_t
        if size() != ct.sizeof(self.wall): raise ValueError('C++ wall law ABI size mismatch')
        self._wall_eval = self._dll.caloric_evaluate_wall_42
        self._wall_eval.argtypes = [ct.POINTER(Parameters),ct.c_void_p,ct.c_int,ct.c_double,ct.c_void_p,ct.c_void_p,ct.POINTER(NativeWallParams)]
        self._wall_eval.restype = ct.c_int

    def evaluate(self, state, stage, rate):
        if state.shape != (self.size,) or state.dtype != np.float64 or not state.flags.c_contiguous:
            raise ValueError('Wrong wall law coordinate interface')
        derivative = np.empty_like(state)
        code = self._wall_eval(self.params,state.ctypes.data,stage,rate,derivative.ctypes.data,self._audit_address,self.wall)
        if code: raise ValueError('Compiled wall/coordinate domain error '+str(code))
        return derivative
