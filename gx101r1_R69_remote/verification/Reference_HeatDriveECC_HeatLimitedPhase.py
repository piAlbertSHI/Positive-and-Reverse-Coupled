"""Zero-force SE component under declared constant heat, not a cycle/OP.

The reverse coefficient is reused from the existing reduced shared-surface
function. An independent energy-eliminated scalar problem is available for
numerical comparison with physical phase/sensible-energy/heat-ledger states.
"""
import numpy as np

from Reference_HeatDriveECC_TwoWayPhase import shared_surface_coefficients


class ZeroForceSECell:
    def __init__(self, material, mass, width, rate, initial_temperature, initial_phase):
        self.material = dict(material)
        self.mass, self.width, self.rate = float(mass), float(width), float(rate)
        self.t0, self.x0 = float(initial_temperature), float(initial_phase)
        fields = ('cp_J_per_kgK', 'Delta_h_J_per_kg', 'C_A_Pa_per_K',
            'C_M_Pa_per_K', 'T_As_K', 'T_Ms_K')
        values = [self.material[k] for k in fields]+[self.mass, self.width, self.rate, self.t0, self.x0]
        if (not np.isfinite(values).all() or min(values[:-1]) <= 0
                or not 0 <= self.x0 <= 1 or self.t0 <= 0):
            raise ValueError('Explicit positive material/scales and a physical initial phase required')
        self.cp = self.material['cp_J_per_kgK']
        self.latent = self.material['Delta_h_J_per_kg']
        self.slope = self.material['T_Ms_K']-self.material['T_As_K']
        self.B = self.latent/self.cp-self.slope
        if self.B <= 0:
            raise ValueError('This surface-following benchmark requires positive thermal feedback scale')

    def surface(self, phase):
        return self.material['T_As_K']+self.slope*np.asarray(phase)

    def reverse_rate(self, temperature, phase):
        _, minus = shared_surface_coefficients(temperature, phase, 0., self.material,
            self.width, 0., self.rate)
        return -minus*phase

    def initial_state(self):
        return np.asarray([self.x0, self.mass*self.cp*(self.t0-303.15), 0.])

    def temperature(self, state):
        return 303.15+np.asarray(state)[..., 1]/(self.mass*self.cp)

    def rhs(self, time, state, heat):
        if not np.isfinite(heat) or heat < 0:
            raise ValueError('This unloading/heat-supply intervention requires constant nonnegative heat')
        phase = state[0]; rate = float(self.reverse_rate(self.temperature(state), phase))
        return np.asarray([rate, self.mass*self.latent*rate+heat, heat])

    def exact_energy_temperature(self, time, phase, heat):
        return self.t0+self.latent/self.cp*(np.asarray(phase)-self.x0)+heat*np.asarray(time)/(self.mass*self.cp)

    def energy_residual(self, state):
        y = np.asarray(state)
        return y[..., 1]-self.initial_state()[1]-self.mass*self.latent*(y[..., 0]-self.x0)-y[..., 2]

    def no_heat_asymptote(self):
        head = self.t0-float(self.surface(self.x0))
        # This bounds an analytic terminal solution; it never clips an evolving
        # phase, rate, temperature, or accepted numerical coordinate.
        if head <= 0:
            return self.x0
        return max(0., self.x0-head/self.B)

    def heat_following_rate(self, heat):
        return -heat/(self.mass*self.cp*self.B)

    def exact_head_identity(self, time, phase, heat):
        head0 = self.t0-float(self.surface(self.x0))
        return head0+self.B*(np.asarray(phase)-self.x0)+heat*np.asarray(time)/(self.mass*self.cp)
