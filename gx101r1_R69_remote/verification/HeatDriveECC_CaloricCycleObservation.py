"""Memory-only accepted polynomials: batched metrics and full-cycle phase extrema."""
from dataclasses import dataclass

import numpy as np

from HeatDriveECC_CaloricPeriodicity import cubic_absolute_max


@dataclass(frozen=True)
class Trace:
    edges: np.ndarray
    coefficients: np.ndarray
    stages: np.ndarray


class CycleObserver:
    def __init__(self, model, start):
        s = model.slices
        self.metric_columns = [s['hhex_r'].start, s['chex'].start, s['bed_r'].stop-1,
            s['bus_E'].start, s['bus_E'].start+2, s['bus_E'].start+3]
        if model.c['advection_order'] == 2:
            self.metric_columns.append(s['bed_r'].stop-2)
        self.columns = np.r_[np.arange(s['phase_a'].start, s['phase_r'].stop), self.metric_columns]
        self.start = start
        self.edges = [start]; self.coefficients = []; self.stages = []

    def observe(self, stage, left, right, dense):
        if left != self.edges[-1] or not right > left:
            raise ValueError('Accepted observer intervals must be actual contiguous steps')
        row = np.empty((4, len(self.columns)))
        row[0] = dense.y_old[self.columns]
        row[1:] = (right-left)*dense.Q[self.columns].T
        self.edges.append(right); self.coefficients.append(row); self.stages.append(stage)

    def finish(self, duration):
        if self.edges[-1]-self.start != duration:
            raise ValueError('Incomplete accepted cycle')
        coefficients = np.asarray(self.coefficients)
        if not np.isfinite(coefficients).all(): raise ValueError('Nonfinite continuous observer polynomial')
        return Trace(np.asarray(self.edges)-self.start, coefficients, np.asarray(self.stages))


def coefficients_on(trace, left, right, count):
    """Change the cubic basis to the common overlapping subinterval."""
    i = np.searchsorted(trace.edges, left, side='right')-1
    h = trace.edges[i+1]-trace.edges[i]
    u = ((left-trace.edges[i])/h)[:, None]; w = ((right-left)/h)[:, None]
    c0, c1, c2, c3 = trace.coefficients[i, :, :count].transpose(1, 0, 2)
    return np.asarray([c0+u*(c1+u*(c2+u*c3)), w*(c1+u*(2*c2+3*u*c3)), w*w*(c2+3*u*c3), w*w*w*c3])


def phase_difference(first, second, count=42):
    if first.edges[0] != 0. or second.edges[0] != 0. or first.edges[-1] != second.edges[-1]:
        raise ValueError('Require complete same-phase cycle clocks')
    shared = np.union1d(first.edges, second.edges)
    maximum, peak = 0., None
    # Keep the working set bounded even if the adaptive step count grows.
    for j in range(0, len(shared)-1, 512):
        left, right = shared[j:j+512], shared[j+1:j+513]
        if len(left) != len(right): left = left[:len(right)]
        differences = coefficients_on(first, left, right, count)-coefficients_on(second, left, right, count)
        local, u, entry = cubic_absolute_max(differences.reshape(4, -1))
        if local > maximum:
            row, column = divmod(entry, count)
            maximum, peak = local, dict(relative_time_s=float(left[row]+u*(right[row]-left[row])), phase_column=column)
    return dict(max_phase_difference=maximum, peak=peak, compared_duration_s=float(shared[-1]),
        previous_intervals=len(first.stages), current_intervals=len(second.stages),
        exact_extrema_of_paired_cubic_interpolants=True)


def metric_integrals(model, trace, cp, order):
    """Use actual CHEX boundary flux; an MC bed face is not its terminal cell."""
    nodes, weights = np.polynomial.legendre.leggauss(order)
    mc = model.c['advection_order'] == 2
    c0, c1, c2, c3 = trace.coefficients[:, :, -(6+mc):].transpose(1, 0, 2)
    ms = np.array([model.masses[key] for key in ('hhex_r', 'chex', 'bed_r')])
    f = model.fluids['SE']; c = model.c
    flow = np.where(trace.stages == 4, c['mass_flow_kg_s']['SE'], 0.)
    spans = np.diff(trace.edges)
    out = np.zeros(6)
    for x, weight in zip(nodes, weights):
        u = (1.+x)*.5
        y = c0+u*(c1+u*(c2+u*c3))
        h = y[:, :3]/ms
        if mc:
            # At the last cell, the two MC differences are the same one-sided slope.
            h[:, 2] += np.where(flow > 0., .5*(h[:, 2]-y[:, 6]/ms[2]), 0.)
        th, tc, tb = f.temperature(h).T
        src, cold, load = (303.15+y[:, 3:6]/model.bus_capacity[[0, 2, 3]]).T
        values = np.column_stack((th, tc, flow*cp*(tc-tb), flow*(h[:, 1]-h[:, 2]),
            c['cold_load_UA_W_K']*(load-cold), np.maximum(0., c['source_UA_W_K']*(c['source_K']-src))))
        out += .5*weight*np.sum(spans[:, None]*values, axis=0)
    return out
