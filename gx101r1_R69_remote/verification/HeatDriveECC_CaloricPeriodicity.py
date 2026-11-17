"""Existing thermal periodic budgets plus memory-only cubic phase extrema."""
import numpy as np

from Review_HeatDriveECC_CurrentCaloric import temperatures


NODES = np.linspace(0., 1., 4)
VANDERMONDE_INVERSE = np.linalg.inv(np.vander(NODES, 4, increasing=True))


def cubic_absolute_max(coefficients):
    """All component extrema of c0+c1*u+c2*u^2+c3*u^3 on [0,1]."""
    c0, c1, c2, c3 = coefficients
    a, b, c = 3*c3, 2*c2, c1
    discriminant = b*b-4*a*c
    quadratic = (a != 0) & (discriminant >= 0)
    denominator = np.where(quadratic, 2*a, 1.)
    root = np.sqrt(np.maximum(discriminant, 0.))
    first, second = (-b-root)/denominator, (-b+root)/denominator
    linear = (a == 0) & (b != 0)
    third = -c/np.where(linear, b, 1.)
    candidates = [np.zeros_like(c0), np.ones_like(c0)]
    for value, valid in ((first, quadratic), (second, quadratic), (third, linear)):
        candidates.append(np.where(valid & (value >= 0) & (value <= 1), value, 0.))
    u = np.array(candidates)
    magnitude = abs(c0+u*(c1+u*(c2+u*c3)))
    row, column = np.unravel_index(magnitude.argmax(), magnitude.shape)
    return float(magnitude[row, column]), float(u[row, column]), int(column)


def values(segment, points):
    start, end, coefficients = segment
    u = (np.asarray(points)-start)/(end-start)
    return np.vander(u, 4, increasing=True)@coefficients


class CubicPhaseCycles:
    """Only two cycles of 4x42 coefficients in RAM, no all-step disk history."""
    def __init__(self, phase_columns, duration=10.):
        self.columns = np.asarray(phase_columns)
        self.duration = duration
        self.previous = []
        self.current = []
        self.cursor = 0
        self.maximum = 0.
        self.peak = None
        self.coverage = 0.

    def observe(self, cycle_start, begin, end, dense):
        if not end > begin: raise ValueError('Dense interval must advance')
        samples = np.array([dense(begin+(end-begin)*u)[self.columns] for u in NODES])
        segment = (begin-cycle_start, end-cycle_start, VANDERMONDE_INVERSE@samples)
        if not np.isfinite(segment[2]).all(): raise ValueError('Nonfinite phase interpolant')
        self.current.append(segment)
        if not self.previous: return
        left, right = segment[:2]
        while self.cursor < len(self.previous) and self.previous[self.cursor][1] <= left:
            self.cursor += 1
        index = self.cursor
        while index < len(self.previous) and self.previous[index][0] < right:
            old = self.previous[index]
            a, b = max(left, old[0]), min(right, old[1])
            if b > a:
                points = a+(b-a)*NODES
                difference = VANDERMONDE_INVERSE@(values(segment, points)-values(old, points))
                maximum, u, column = cubic_absolute_max(difference)
                if maximum > self.maximum:
                    self.maximum = maximum
                    self.peak = dict(relative_time_s=float(a+(b-a)*u), phase_column=column)
                self.coverage += b-a
            if old[1] >= right: break
            index += 1

    def finish(self):
        if not self.current or abs(self.current[0][0]) > 1e-9 or abs(self.current[-1][1]-self.duration) > 1e-9:
            raise ValueError('Incomplete actual phase-interpolant cycle')
        result = None
        if self.previous:
            if abs(self.coverage-self.duration) > 1e-8:
                raise ValueError('Dense phase comparison did not cover the full cycle')
            result = dict(max_phase_difference=self.maximum, peak=self.peak,
                compared_duration_s=self.coverage, previous_intervals=len(self.previous),
                current_intervals=len(self.current), exact_extrema_of_paired_cubic_interpolants=True)
        self.previous, self.current = self.current, []
        self.cursor, self.maximum, self.peak, self.coverage = 0, 0., None, 0.
        return result


def observed_cycle(model, time_grid, coordinates, end, *, return_selection=False):
    duration = sum(model.c['stage_durations_s'])
    indices = np.flatnonzero((time_grid >= end-duration-1e-9) & (time_grid <= end+1e-9))
    ticks = np.rint((time_grid[indices]-(end-duration))/.05).astype(int)
    if np.max(abs(time_grid[indices]-(end-duration)-ticks*.05)) > 1e-9:
        raise ValueError('Do not silently interpolate or realign observation clocks')
    expected = np.arange(int(round(duration/.05))+1)
    if not np.array_equal(np.unique(ticks), expected):
        raise ValueError('Need every actual 50ms cycle observation')
    boundaries = {0, *np.rint(np.cumsum(model.c['stage_durations_s'])/.05).astype(int)}
    selected = []; redundant = []
    for tick in expected:
        group = indices[ticks == tick]
        if len(group) > 1:
            target = end-duration+tick*.05
            exact = group[time_grid[group] == target]
            if tick not in boundaries or len(exact) != 1:
                raise ValueError('Only a real exact stage endpoint may replace roundoff-near duplicate samples')
            selected.append(int(exact[0]))
            redundant.append(dict(tick=int(tick), actual_times_s=time_grid[group].tolist(),
                retained_exact_stage_endpoint_s=float(time_grid[exact[0]])))
        else:
            selected.append(int(group[0]))
    result = coordinates[selected].copy()
    selection = dict(actual_samples_considered=len(indices), actual_unique_phase_ticks=len(expected),
        redundant_near_endpoint_samples=len(indices)-len(expected), endpoint_selections=redundant,
        interpolation_or_timestamp_rewriting=False)
    return (result, selection) if return_selection else result


def observed_drift(model, prior, current):
    if prior.shape != current.shape: raise ValueError('Wrong periodic coordinate interface')
    a = np.array([temperatures(model, model.unpack(row)) for row in prior])
    b = np.array([temperatures(model, model.unpack(row)) for row in current])
    delta = b-a
    phases = np.r_[np.arange(*model.slices['phase_a'].indices(model.size)), np.arange(*model.slices['phase_r'].indices(model.size))]
    mass = model.slices['buffer_mass_change']
    result = dict(endpoint_temperature_max_K=float(abs(delta[-1]).max()),
        same_phase_temperature_max_K=float(abs(delta).max()), same_phase_temperature_RMS_K=float(np.sqrt(np.mean(delta**2))),
        endpoint_phase_max=float(abs(current[-1, phases]-prior[-1, phases]).max()),
        sampled_same_phase_phase_max=float(abs(current[:, phases]-prior[:, phases]).max()),
        same_phase_mass_coordinate_max_kg=float(abs(current[:, mass]-prior[:, mass]).max()))
    result['sampled_thermal_periodic_subset_pass'] = (result['endpoint_temperature_max_K'] <= .05
        and result['same_phase_temperature_max_K'] <= .05 and result['same_phase_temperature_RMS_K'] <= .01
        and result['sampled_same_phase_phase_max'] <= 1e-4 and result['same_phase_mass_coordinate_max_kg'] <= 1e-15)
    return result
