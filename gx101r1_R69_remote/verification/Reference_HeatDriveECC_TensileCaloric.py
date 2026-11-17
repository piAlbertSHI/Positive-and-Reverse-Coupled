"""Independent tensile/contact and elastic-storage ablations, not a new OP.

The bilateral paper compatibility is retained as a control. For two unilateral
tensile elements a slack beam position is an interval, not an invented stroke.
The elastic branch stores sensible + recoverable elastic energy in each solid
coordinate; its linear inventory therefore needs no residual-heat correction.
"""
import copy

import numpy as np

from Reference_HeatDriveECC_CaloricCoupling import compatibility, reduced_phase_rates
from Reference_HeatDriveECC_FixedColdCaloric import FixedColdCaloricCycle
from Run_HeatDriveECC_CurrentCaloric import reconstruct


SCHEMA = 'heatdrive_ecc_tensile_elastic_ablation_v1'
FORCE_MODES = ('bilateral_signed', 'unilateral_tension')
ENERGY_MODES = ('sensible_only', 'sensible_plus_recoverable_elastic')


def mechanical_state(xa, xr, geometry, materials, force_mode, rates=None):
    if force_mode not in FORCE_MODES:
        raise ValueError('Unknown mechanical boundary')
    g, a, r = geometry, materials['SMA'], materials['SE']
    ratio = g['S_r_m2']/g['S_a_m2']
    denominator = g['L_a_m']*ratio/a['E_m_Pa']+g['L_r_m']/r['E_m_Pa']
    ua = g['L_a_m']*a['epsilon_T']*(1-np.mean(xa))
    ur = g['L_r_m']*r['epsilon_T']*np.mean(xr)
    gap = ua-ur
    old = compatibility(xa, xr, g, materials, rates)
    result = old.copy()
    slack = force_mode == 'unilateral_tension' and gap < 0
    if slack:
        result.update(sigma_a_Pa=0., sigma_r_Pa=0.,
            epsilon_a=a['epsilon_T']*(1-xa), epsilon_r=r['epsilon_T']*xr,
            force_residual_N=0., displacement_residual_m=gap)
    sa, sr = result['sigma_a_Pa'], result['sigma_r_Pa']
    va, vr = g['S_a_m2']*g['L_a_m'], g['S_r_m2']*g['L_r_m']
    elastic_a, elastic_r = va*sa*sa/(2*a['E_m_Pa']), vr*sr*sr/(2*r['E_m_Pa'])
    qa = g['L_a_m']*result['epsilon_a'].mean()
    qr = g['L_r_m']*result['epsilon_r'].mean()
    interval = [ua, ur] if slack else [qa, qa]
    result.update(free_displacement_a_m=float(ua), free_displacement_r_m=float(ur),
        free_displacement_gap_m=float(gap), tensile_force_N=float(sr*g['S_r_m2']),
        slack_total_m=float(-gap if slack else 0.),
        beam_position_interval_m=[float(v) for v in interval],
        beam_position_is_unique=not slack,
        geometric_constraint_residual_m=float(0. if slack else qa-qr),
        force_slack_product_N_m=float(sr*g['S_r_m2']*(-gap if slack else 0.)),
        elastic_a_J=np.full(len(xa), elastic_a/len(xa)),
        elastic_r_J=np.full(len(xr), elastic_r/len(xr)))
    if rates is not None:
        ra, rr = rates
        gap_rate = -g['L_a_m']*a['epsilon_T']*ra.mean()-g['L_r_m']*r['epsilon_T']*rr.mean()
        dsr = gap_rate/denominator
        if force_mode == 'unilateral_tension' and (gap < 0 or (gap == 0 and gap_rate <= 0)):
            dsr = 0.
        if force_mode == 'unilateral_tension' and gap <= 0:
            dea = -a['epsilon_T']*ra-ratio*dsr/a['E_m_Pa']
            der = r['epsilon_T']*rr+dsr/r['E_m_Pa']
            result.update(mechanical_a_W=-sa*dea*va/len(xa),
                mechanical_r_W=sr*der*vr/len(xr),
                displacement_rate_residual_m_s=g['L_a_m']*dea.mean()-g['L_r_m']*der.mean())
        result.update(sigma_r_rate_Pa_s=float(dsr),
            elastic_a_rate_W=np.full(len(xa), va*sa*ratio*dsr/a['E_m_Pa']/len(xa)),
            elastic_r_rate_W=np.full(len(xr), vr*sr*dsr/r['E_m_Pa']/len(xr)))
    return result


def ablation_contract(base, force_mode, energy_mode):
    if force_mode not in FORCE_MODES or energy_mode not in ENERGY_MODES:
        raise ValueError('Unregistered structural arm')
    if 'mechanical_ablation' in base:
        raise ValueError('Do not nest a changed-physics epoch')
    result = copy.deepcopy(base)
    result['mechanical_ablation'] = dict(schema=SCHEMA, force_mode=force_mode, solid_energy=energy_mode,
        force_law='Qian bilateral compatibility control, or its two-tension-element complementarity problem',
        slack_position='set-valued beam interval; no preload, midpoint, inertia or stroke invented',
        elastic_energy_law='V*sigma**2/(2*E), uniform axial stress, fixed E',
        elastic_thermal_split='d(C*T+Uelastic)/dt = Q + m*L*dxM/dt + sigma*strain_rate*V',
        initial_state='fresh cold construction only; no C92/C200 state import',
        thermodynamic_scope='First-law structural hypothesis, not an identified free energy, entropy-production law or calorimetry',
        material_identification_or_hardware_validation=False,
        new_checkpoint_qualification=False)
    return result


def reconstruct_ablation(contract):
    base = copy.deepcopy(contract)
    mode = base.pop('mechanical_ablation')
    if mode.get('schema') != SCHEMA:
        raise ValueError('Missing explicit mechanical/energy epoch')
    old = reconstruct(base)
    return TensileCaloricCycle(contract, old.fluids)


class TensileCaloricCycle(FixedColdCaloricCycle):
    def __init__(self, contract, fluids):
        mode = contract.get('mechanical_ablation', {})
        if (mode.get('schema') != SCHEMA or mode.get('force_mode') not in FORCE_MODES
                or mode.get('solid_energy') not in ENERGY_MODES):
            raise ValueError('Require explicit force and solid-energy semantics')
        self.force_mode = mode['force_mode']
        self.elastic_storage = mode['solid_energy'] == ENERGY_MODES[1]
        super().__init__(contract, fluids)

    def mechanics(self, xa, xr, rates=None):
        return mechanical_state(xa, xr, self.c['geometry'], self.c['materials'], self.force_mode, rates)

    def initial_state(self):
        y = super().initial_state()
        if (not np.all(y[self.slices['phase_a']] == 1.)
                or not np.all(y[self.slices['phase_r']] == 0.)):
            raise ValueError('This diagnostic accepts only the audited cold phase construction')
        return y  # Both initial stresses and elastic inventories are exactly zero.

    def unpack(self, y, *, check_phase=True):
        p = super().unpack(y, check_phase=check_phase)
        if self.elastic_storage:
            m = self.mechanics(p['xa'], p['xr'])
            p['Ta'] = p['Ta']-m['elastic_a_J']/self.capacities['SMA']
            p['Tr'] = p['Tr']-m['elastic_r_J']/self.capacities['SE']
        return p

    def evaluate(self, y, stage):
        d, p, old = super().evaluate(y, stage)
        if self.force_mode == 'bilateral_signed':
            rates = (d[self.slices['phase_a']], d[self.slices['phase_r']])
        else:
            force = self.mechanics(p['xa'], p['xr'])
            rates = reduced_phase_rates(p['Ta'], p['Tr'], p['xa'], p['xr'], force,
                self.c['materials'], self.c['kinetics'], stage)
        m = self.mechanics(p['xa'], p['xr'], rates)
        if self.force_mode == 'unilateral_tension':
            for material, phase, solid, work, latent_index, work_index, rate in (
                    ('SMA', 'phase_a', 'solid_a', 'mechanical_a_W', 3, 5, rates[0]),
                    ('SE', 'phase_r', 'solid_r', 'mechanical_r_W', 4, 6, rates[1])):
                latent = self.c['solid_mass_kg'][material]/self.n*self.c['materials'][material]['Delta_h_J_per_kg']
                d[self.slices[solid]] += latent*(rate-d[self.slices[phase]])+m[work]-old[work]
                d[self.slices[phase]] = rate
                d[self.slices['ledgers']][latent_index] = latent*rate.sum()
                d[self.slices['ledgers']][work_index] = m[work].sum()
        for suffix in ('a', 'r'):
            m['thermal_mechanical_'+suffix+'_W'] = (m['mechanical_'+suffix+'_W']
                -m['elastic_'+suffix+'_rate_W'] if self.elastic_storage else m['mechanical_'+suffix+'_W'])
        return d, p, m

    def independent_inventory(self, y):
        p, s, c = self.unpack(y), self.slices, self.c
        energy = sum(y[s[key]].sum() for key in (*self.components, 'buffer_H', 'bus_E', 'water_chambers'))
        m = self.mechanics(p['xa'], p['xr'])
        for material, key, phase, elastic in (
                ('SMA', 'Ta', 'xa', 'elastic_a_J'), ('SE', 'Tr', 'xr', 'elastic_r_J')):
            energy += self.capacities[material]*(p[key]-303.15).sum()
            energy -= c['solid_mass_kg'][material]*c['materials'][material]['Delta_h_J_per_kg']*p[phase].mean()
            if self.elastic_storage:
                energy += m[elastic].sum()
        return float(energy)
