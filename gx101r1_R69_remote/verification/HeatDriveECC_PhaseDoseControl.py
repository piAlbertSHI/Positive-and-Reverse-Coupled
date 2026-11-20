"""Causal readiness and original-dose profile for isolated SE sequence diagnostics."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass
class PhaseRelease:
    stage: int
    residual_limit: float
    minimum_tick: int
    confirmation_ticks: int
    maximum_tick: int
    _last_tick: int = -1
    _first_good: int | None = None
    release_tick: int | None = None

    def __post_init__(self):
        ticks=(self.minimum_tick,self.confirmation_ticks,self.maximum_tick)
        if (self.stage not in (2,4) or not 0.<self.residual_limit<1.
                or any(type(x) is not int or x<0 for x in ticks)
                or self.maximum_tick<max(self.minimum_tick,self.confirmation_ticks)):
            raise ValueError('Require ordered physical readiness, debounce and simulated hold limits')

    def residual(self, phase):
        p=np.asarray(phase,dtype=float)
        if p.shape!=(21,) or not np.isfinite(p).all() or p.min()<-1e-10 or p.max()>1.+1e-10:
            raise ValueError('Require all 21 live SE phase observations within their original range')
        return 1.-p if self.stage==2 else p

    @property
    def good_since_tick(self):
        return self._first_good

    def sample(self,tick,phase):
        if type(tick) is not int or tick!=self._last_tick+1 or tick>self.maximum_tick or self.release_tick is not None:
            raise ValueError('Phase release must see each accepted causal tick exactly once')
        p=self.residual(phase)
        self._last_tick=tick
        if p.max()>self.residual_limit:
            self._first_good=None
        elif self._first_good is None:
            self._first_good=tick
        if (self._first_good is not None and tick-self._first_good>=self.confirmation_ticks
                and tick>=self.minimum_tick):
            self.release_tick=tick
            return 'release'
        return 'hold_budget_exhausted' if tick==self.maximum_tick else 'wait'


def matched_dose_profile(mdot,rho,reference_density,target_volume,tick,max_mass_flow):
    """Forward-only replay, preserving the witnessed shape and full area, not clipping capacity."""
    m,r=np.asarray(mdot,dtype=float),np.asarray(rho,dtype=float)
    if (m.ndim!=1 or m.size==0 or m.shape!=r.shape or not np.isfinite(m).all() or not np.isfinite(r).all()
            or min(r)<=0. or not np.isfinite([reference_density,target_volume,tick,max_mass_flow]).all()
            or min(reference_density,target_volume,tick,max_mass_flow)<=0.):
        raise ValueError('Invalid observed dose/RHS contract')
    v=m/r
    positive=np.maximum(v,0.)
    gross=math.fsum(positive)*tick
    return_volume=math.fsum(np.maximum(-v,0.))*tick
    if gross<=0. or return_volume/gross>.005:
        raise ValueError('Too much reversal for a forward-only dose replay')
    factor=target_volume/gross
    q=positive*(factor*reference_density)
    if q.max()>max_mass_flow:
        raise ValueError('Matched dose violates the unchanged mass-flow ceiling; do not clip or squeeze')
    evidence=dict(source_forward_volume_m3=gross,source_reverse_volume_m3=return_volume,
        source_signed_volume_m3=gross-return_volume,source_peak_forward_mass_flow_kg_s=float(m.max()),
        normalizing_factor=factor,applied_peak_mass_flow_kg_s=float(q.max()),
        target_volume_m3=target_volume,reference_density_kg_m3=reference_density,
        prescribed_transport_mass_kg=math.fsum(q)*tick,program_sample_count=len(q))
    return q,evidence
