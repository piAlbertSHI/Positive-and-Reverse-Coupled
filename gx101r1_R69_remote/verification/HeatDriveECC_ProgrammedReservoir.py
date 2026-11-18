"""Physical cold-bus constraint and a narrow accelerated evaluator adapter."""
import ctypes as ct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from Reference_HeatDriveECC_FixedColdCaloric import FixedColdCaloricCycle


@dataclass(frozen=True)
class ReservoirProgram:
    start_s: float
    stop_s: float
    initial_K: float
    target_K: float
    C_J_K: float

    def __post_init__(self):
        values = (self.start_s, self.stop_s, self.initial_K, self.target_K, self.C_J_K)
        if not np.isfinite(values).all() or not self.stop_s > self.start_s >= 0 or min(values[2:]) <= 0:
            raise ValueError('Require a finite continuous source program and positive heat capacity')

    def rate(self, clock):
        if self.initial_K == self.target_K or not self.start_s < clock < self.stop_s:
            return 0.
        width = self.stop_s-self.start_s; z = (clock-self.start_s)/width
        return self.C_J_K*(self.target_K-self.initial_K)*6.*z*(1.-z)/width

    def temperature(self, clock):
        z = min(1., max(0., (clock-self.start_s)/(self.stop_s-self.start_s)))
        return self.initial_K+(self.target_K-self.initial_K)*z*z*(3.-2.*z)

    def temperature_integral(self, start, stop):
        def primitive(clock):
            width = self.stop_s-self.start_s; elapsed = clock-self.start_s
            z = min(1., max(0., elapsed/width))
            return self.initial_K*elapsed+(self.target_K-self.initial_K)*(width*z**3*(1.-.5*z)+max(0., elapsed-width))
        return primitive(stop)-primitive(start)

    def evaluate_reference(self, model, state, stage, clock):
        d, physical, mechanical = model.evaluate(state, stage)
        rate = self.rate(clock)
        if rate:
            d[model.slices['bus_E'].start+2] = rate
            d[model.slices['cold_reservoir_heat']] += rate
        return d, physical, mechanical


class Fluid(ct.Structure):
    _fields_ = [('size', ct.c_int)]+[(key, ct.c_double*32) for key in ('temperature', 'cp', 'k', 'h', 'slope')]


class Material(ct.Structure):
    _fields_ = [(key, ct.c_double) for key in ('area', 'length', 'mass', 'capacity', 'k', 'modulus',
        'strain', 'latent', 'CA', 'CM', 'As', 'Ms', 'forward', 'reverse', 'width', 'surface', 'Dh', 'Nu', 'gate')]


class Parameters(ct.Structure):
    _fields_ = [('fluid', Fluid*2), ('solid', Material*2)]+[(key, ct.c_double*n) for key, n in (
        ('fluid_mass', 6), ('fluid_area', 6), ('fluid_dx', 6), ('hx_UA', 4), ('chamber_mass', 2),
        ('buffer_mass', 3), ('buffer_capacity', 3), ('bus_capacity', 4), ('flow', 2))]+[(key, ct.c_double)
        for key in ('source_temperature', 'ambient_temperature', 'source_UA', 'ambient_UA', 'leak_UA', 'load_UA', 'load_W', 'natural_h')]


FLUID_GROUPS = ('bed_a', 'bed_r', 'shex', 'hhex_a', 'hhex_r', 'chex')
ABI_GROUPS = FLUID_GROUPS+('solid_a', 'solid_r', 'phase_a', 'phase_r', 'buffer_H', 'buffer_mass_change',
    'bus_E', 'ledgers', 'water_chambers', 'cold_reservoir_heat')
SUPPORTED_GRIDS = (21, 42, 84)


def parameters(model):
    c = model.c; n = model.n
    bounds = np.r_[0, np.cumsum([n, n, 1, 1, 1, 1, n, n, n, n, 3, 2, 4, 8, 2, 1])].tolist()
    if (type(model) is not FixedColdCaloricCycle or n not in SUPPORTED_GRIDS or model.size != bounds[-1]
            or c['advection_order'] not in (1, 2)
            or c['water_buffer_role'] != 'adiabatic_one_port_side_compensator'
            or any(model.slices.get(key) != slice(a, b) for key, a, b in zip(ABI_GROUPS, bounds, bounds[1:]))
            or tuple(c['fluid_components'][key]['fluid'] for key in FLUID_GROUPS) != ('SMA', 'SE', 'SMA', 'SMA', 'SE', 'SE')
            or tuple(c['fluid_components'][key]['bus_index'] for key in FLUID_GROUPS[2:]) != (0, 1, 1, 2)):
        raise ValueError('The compiled ABI does not support the requested physical model')
    result = Parameters()
    for j, (key, suffix) in enumerate((('SMA', 'a'), ('SE', 'r'))):
        f = model.fluids[key]
        if f.reference != 303.15 or not 2 <= len(f.t) <= 32:
            raise ValueError('Unregistered fluid table layout')
        result.fluid[j].size = len(f.t)
        for name, array in zip(('temperature', 'cp', 'k', 'h', 'slope'), (f.t, f.cp, f.k, f.h_knots, f.slopes)):
            getattr(result.fluid[j], name)[:len(array)] = array.tolist()
        g, m, s, k = c['geometry'], c['materials'][key], c['fluid_components']['bed_'+suffix], c['kinetics']
        if s['solid_area_m2'] != g['S_'+suffix+'_m2']:
            raise ValueError('Compiled geometry requires a common solid section for force and conduction')
        rate_keys = ('rate_a_to_A_1_per_s', 'rate_a_to_M_1_per_s') if j == 0 else ('rate_r_load_1_per_s', 'rate_r_stage3_unload_1_per_s')
        result.solid[j] = Material(g['S_'+suffix+'_m2'], g['L_'+suffix+'_m'], c['solid_mass_kg'][key], model.capacities[key],
            *(m[name] for name in ('k_W_per_mK', 'E_m_Pa', 'epsilon_T', 'Delta_h_J_per_kg', 'C_A_Pa_per_K', 'C_M_Pa_per_K', 'T_As_K', 'T_Ms_K')),
            *(k[r] for r in rate_keys), k['drive_width_'+suffix+'_Pa'], s['surface_m2'], s['Dh_m'],
            c['bed_Nu'][key], c['active_thermal_gate_G_W_K'][key])
    for j, key in enumerate(FLUID_GROUPS):
        item = model.components[key]
        result.fluid_mass[j] = model.masses[key]
        result.fluid_area[j] = item['area_m2']; result.fluid_dx[j] = item['length_m']/item['nodes']
        if j >= 2: result.hx_UA[j-2] = item['UA_W_K']
    result.chamber_mass[:] = [row['fixed_mass_kg'] for row in c['water_chambers']]
    result.buffer_mass[:] = c['buffer_initial_masses_kg']; result.buffer_capacity[:] = c['buffer_auxiliary_capacity_J_K']
    result.bus_capacity[:] = c['bus_capacity_J_K']; result.flow[:] = [c['mass_flow_kg_s'][m] for m in ('SMA', 'SE')]
    keys = ('source_K', 'ambient_K', 'source_UA_W_K', 'ambient_UA_W_K', 'chex_leak_UA_W_K',
        'cold_load_UA_W_K', 'cold_load_W', 'se_natural_h_W_m2K')
    for (field, _), key in zip(Parameters._fields_[-len(keys):], keys):
        setattr(result, field, c[key])
    return result


class CompiledCaloric:
    def __init__(self, model, dll):
        self.params = parameters(model)
        self._dll = ct.CDLL(str(Path(dll).resolve(strict=True)))
        size = self._dll.caloric_model_bytes; size.argtypes = []; size.restype = ct.c_size_t
        if size() != ct.sizeof(self.params): raise ValueError('Compiler and ctypes model layouts differ')
        self.size = model.size
        layout = (model.n, model.c['advection_order'])
        if layout == (21, 1):
            self._evaluate = self._dll.caloric_evaluate
            self._layout = ()
        else:
            self._evaluate = getattr(self._dll, 'caloric_evaluate_spatial', None)
            if self._evaluate is None: raise ValueError('The historical DLL covers only 21-cell donor transport')
            self._layout = layout
        self._evaluate.argtypes = [ct.POINTER(Parameters), ct.c_void_p, ct.c_int, ct.c_double, ct.c_void_p, ct.c_void_p]+[ct.c_int]*len(self._layout)
        self._evaluate.restype = ct.c_int
        self.audit = np.empty(5); self._audit_address = self.audit.ctypes.data

    def evaluate(self, state, stage, rate):
        if state.shape != (self.size,) or state.dtype != np.float64 or not state.flags.c_contiguous:
            raise ValueError('Wrong continuous float64 physical coordinate interface')
        derivative = np.empty_like(state)
        code = self._evaluate(self.params, state.ctypes.data, stage, rate, derivative.ctypes.data, self._audit_address, *self._layout)
        if code:
            reason = ('', 'nonfinite state or incorrect stage', 'caloric table domain', 'depleted buffer', 'phase interval', 'unregistered grid or order')[code]
            raise ValueError('Compiled caloric evaluator rejected '+reason)
        return derivative
