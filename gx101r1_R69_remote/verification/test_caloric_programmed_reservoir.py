import os
from pathlib import Path
import unittest

import numpy as np

from HeatDriveECC_CaloricCycleObservation import CycleObserver, Trace, metric_integrals, phase_difference
from HeatDriveECC_CurrentCaloricMetrics import metrics
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric, ReservoirProgram
from Reference_HeatDriveECC_CompensatedBS3 import CompensatedBS3
from Run_HeatDriveECC_ReservoirBracket import C101, interior_trial, mass_clock_comparison
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read
from Run_HeatDriveECC_ProgrammedCycle import InterpolatedPhaseError, cold_endpoint, observation_step


class ReservoirProgrammeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = reconstruct(read(C101/'ambient_Tc_contract.json'))
        cls.program = ReservoirProgram(1010., 1020., 303.15, 304.25, 363.8)

    def test_time_dependent_source_rate_integrates_and_has_no_jumps(self):
        p = self.program
        for t in (1000., 1010., 1020., 1030.): self.assertEqual(p.rate(t), 0.)
        self.assertEqual(p.temperature(1010.), 303.15)
        self.assertEqual(p.temperature(1020.), 304.25)
        self.assertAlmostEqual(p.temperature_integral(1010., 1020.), 10.*(303.15+304.25)/2., places=11)
        solver = CompensatedBS3(lambda t, _: np.array([p.rate(t)]), 1010., [0.], 1020., rtol=1e-8, atol=1e-10)
        while solver.status == 'running': solver.step()
        self.assertEqual(solver.status, 'finished')
        self.assertAlmostEqual(solver.y[0], p.C_J_K*(p.target_K-p.initial_K), places=9)

    def test_program_changes_only_cold_bus_and_signed_source_ledger(self):
        m = self.model; p = self.program; y = m.initial_state(); s = m.slices
        delta = p.evaluate_reference(m, y, 4, 1015.)[0]-m.evaluate(y, 4)[0]
        at = [s['bus_E'].start+2, s['cold_reservoir_heat'].start]
        np.testing.assert_allclose(delta[at], p.rate(1015.), rtol=0, atol=1e-11)
        delta[at] = 0.
        np.testing.assert_array_equal(delta, 0.)
        np.testing.assert_array_equal(p.evaluate_reference(m, y, 4, 1020.)[0], m.evaluate(y, 4)[0])

    def test_prescribed_temperature_storage_is_not_useful_heat(self):
        m, p = self.model, self.program; source = m.initial_state(); end = source.copy()
        d = p.C_J_K*(p.target_K-p.initial_K)
        end[m.slices['bus_E']][2] += d; end[m.slices['cold_reservoir_heat']] += d
        leak = m.c['chex_leak_UA_W_K']*(m.c['ambient_K']*10.-p.temperature_integral(1010., 1020.))
        row = cold_endpoint(m, p, source, end, 1010., 1020., leak)
        self.assertAlmostEqual(row['endpoint_derived_advective_J'], leak, places=12)

    def test_two_actual_complete_opposite_sign_windows_are_required(self):
        good = [dict(thermal_periodic_pair_pass=True, integrated_metrics_Gauss5=[3010., 3000.]) for _ in range(10)]
        other = dict(thermal_periodic_ten_cycle_subset=True, metric_window=dict(Eq9_outlet_lift_K=-1., Eq9_per_cycle_range_K=[-1.1, -.9]))
        self.assertEqual(interior_trial(303., good, 305., other)['interpolated_next_trial_K'], 304.)
        good[0]['thermal_periodic_pair_pass'] = False
        self.assertIsNone(interior_trial(303., good, 305., other))
        good[0]['thermal_periodic_pair_pass'] = True
        other['metric_window']['Eq9_per_cycle_range_K'][1] = .01
        self.assertIsNone(interior_trial(303., good, 305., other))
        other['thermal_periodic_ten_cycle_subset'] = False
        self.assertIsNone(interior_trial(303., good, 305., other))

    def test_mass_at_its_own_clock_is_not_a_looser_mass_gate(self):
        m = self.model; y = m.initial_state(); start = dict(time_s=1010., state=y)
        a = 1010.+np.linspace(0., 10., 201); b = a.copy(); b[198] += 2e-12
        def raw(t):
            rows = np.tile(y, (201, 1)); dt = t-1010.
            rows[:, m.slices['buffer_mass_change']] = (.0032*(np.clip(dt-3.5, 0, 1.5)-np.clip(dt-8.5, 0, 1.5)))[:, None]*[1., -1.]
            return dict(time_s=t, diagnostic_coordinates_NOT_OP=rows)
        first, second = raw(a), raw(b)
        ok = mass_clock_comparison(m, start, first, second)
        self.assertGreater(abs(ok['worst_unadjusted_mass_difference_kg']), 1e-15)
        self.assertEqual(ok['own_actual_clock_mass_max_error_kg'], [0., 0.])
        second['diagnostic_coordinates_NOT_OP'][50, m.slices['buffer_mass_change'].start] += 2e-15
        wrong = mass_clock_comparison(m, start, first, second)
        self.assertGreater(wrong['pair_residual_after_accounting_for_clock_kg'], 1e-15)

    def test_cubic_extrema_on_mismatched_adaptive_grids(self):
        a = Trace(np.array([0., 1.]), np.zeros((1, 4, 1)), np.ones(1))
        # t-t**2 on pieces with an interior maximum at 0.5.
        b = Trace(np.array([0., .25, 1.]), np.array([[[0.], [.25], [-.0625], [0.]],
            [[.1875], [.375], [-.5625], [0.]]]), np.ones(2))
        peak = phase_difference(a, b, count=1)
        self.assertAlmostEqual(peak['max_phase_difference'], .25, places=14)
        self.assertAlmostEqual(peak['peak']['relative_time_s'], .5, places=14)
        self.assertEqual(peak['compared_duration_s'], 1.)

    def test_observation_proposal_at_phase_onset_lands_without_clipping(self):
        start, sample, right = 1140.8499775170683, 1140.85, 1140.8500009477593
        source = np.array([1., 17.]); remainder = np.array([0., 1e-15])
        def rate(t, y): return np.array([-.0017 if t > 1140.8500008 else -0., .1])
        def build():
            return CompensatedBS3(rate, start, source, 1141., first_step=right-start,
                compensation=remainder, rtol=1e-8, atol=1e-10, max_step=.005)
        with self.assertRaises(InterpolatedPhaseError): observation_step(build(), sample, slice(0, 1), False)
        solver = build()
        _, event = observation_step(solver, sample, slice(0, 1), True)
        self.assertEqual(solver.t, sample)
        self.assertEqual(solver.t_bound, 1141.)
        self.assertEqual(solver.status, 'running')
        self.assertGreater(event['interpolated_phase'], 1.+1e-10)
        self.assertTrue(event['actual_sample_state_landed'])
        np.testing.assert_array_equal(solver.y_old, source)
        expected = CompensatedBS3(rate, start, source, sample, first_step=sample-start,
            compensation=remainder, rtol=1e-8, atol=1e-10, max_step=.005)
        expected.step()
        np.testing.assert_array_equal(solver.y, expected.y)
        np.testing.assert_array_equal(solver.compensation, expected.compensation)

    def test_batched_metrics_match_scalar_integrands(self):
        model = self.model; y = model.initial_state(); observer = CycleObserver(model, 1010.)
        ar = np.zeros((2, 4, len(observer.columns)))
        ar[:, 0] = y[observer.columns]
        ar[:, 1, -6:] = [.05, -.03, -.01, 2., 4., 5.]
        ar[1, 2, -6:] = [-.01, .007, .003, -1., 7., -80.]
        trace = Trace(np.array([0., .4, 1.]), ar, np.array([1, 4]))
        for order in (3, 5):
            nodes, weights = np.polynomial.legendre.leggauss(order)
            expected = np.zeros(6)
            for n, stage in enumerate(trace.stages):
                for x, w in zip(nodes, weights):
                    value = y.copy(); u = (1.+x)*.5
                    value[observer.columns] = np.array([1., u, u*u, u**3])@ar[n]
                    expected += .5*w*np.diff(trace.edges)[n]*metrics(model, value, stage, 3638.)
            np.testing.assert_allclose(metric_integrals(model, trace, 3638., order), expected, rtol=0, atol=1e-9)

    @unittest.skipUnless('SE21_CALORIC_TEST_DLL' in os.environ, 'requires the explicitly built x64 evaluator')
    def test_compiled_domain_guard_and_cold_slope(self):
        m = self.model; y = m.initial_state(); s = m.slices
        k = CompiledCaloric(m, Path(os.environ['SE21_CALORIC_TEST_DLL']))
        for stage in (1, 2, 3, 4):
            got = k.evaluate(y, stage, self.program.rate(1014.))
            expected = self.program.evaluate_reference(m, y, stage, 1014.)[0]
            np.testing.assert_allclose(got, expected, rtol=0, atol=1e-8)
        y[s['phase_a']][0] = 1.01
        with self.assertRaisesRegex(ValueError, 'phase interval'): k.evaluate(y, 1, 0.)
        y = m.initial_state(); y[s['chex']] -= 1e9
        with self.assertRaisesRegex(ValueError, 'table domain'): k.evaluate(y, 4, 0.)


if __name__ == '__main__': unittest.main()
