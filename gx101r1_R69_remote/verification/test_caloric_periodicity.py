import unittest
import numpy as np

from HeatDriveECC_CaloricPeriodicity import cubic_absolute_max, CubicPhaseCycles, observed_cycle


class CaloricPeriodicityTests(unittest.TestCase):
    def test_interior_extremum_not_only_endpoints(self):
        maximum, location, column = cubic_absolute_max(np.array([[0.], [4.], [-4.], [0.]]))
        self.assertAlmostEqual(maximum, 1.); self.assertAlmostEqual(location, .5); self.assertEqual(column, 0)

    def test_cubic_and_linear_and_constant(self):
        c = np.array([[0., -.3, 0.], [3., 0., 2.], [-3., 0., 0.], [1., 0., 0.]])
        maximum, location, column = cubic_absolute_max(c)
        self.assertEqual(maximum, 2.); self.assertEqual(location, 1.); self.assertEqual(column, 2)

    def test_different_adaptive_meshes_compare_identical_polynomial(self):
        observer = CubicPhaseCycles([0, 1], 1.)
        def dense(t): return np.array([.2+t*.1, .5-.2*t*t+.1*t**3])
        for a, b in zip([0., .2, .7], [.2, .7, 1.]): observer.observe(0., a, b, dense)
        self.assertIsNone(observer.finish())
        for a, b in zip([1., 1.4], [1.4, 2.]): observer.observe(1., a, b, lambda t: dense(t-1))
        result = observer.finish()
        self.assertLess(result['max_phase_difference'], 2e-14)
        self.assertAlmostEqual(result['compared_duration_s'], 1.)

    def test_phase_peak_between_plot_samples_is_not_missed(self):
        observer = CubicPhaseCycles([0], 1.)
        observer.observe(0., 0., 1., lambda t: np.array([.5])); observer.finish()
        observer.observe(1., 1., 1.01, lambda t: np.array([.5+.0008*((t-1)/.01)*(1-(t-1)/.01)]))
        observer.observe(1., 1.01, 2., lambda t: np.array([.5]))
        result = observer.finish()
        self.assertAlmostEqual(result['max_phase_difference'], .0002, places=14)
        self.assertAlmostEqual(result['peak']['relative_time_s'], .005, places=12)

    def test_incomplete_cycle_cannot_be_qualified(self):
        observer = CubicPhaseCycles([0], 1.)
        observer.observe(0., 0., .9, lambda t: np.array([.5]))
        with self.assertRaises(ValueError): observer.finish()

    def clock_fixture(self, cycle):
        from types import SimpleNamespace
        model = SimpleNamespace(c=dict(stage_durations_s=[3.5, 1.5, 3.5, 1.5]))
        start = (cycle-1)*10.; clocks = [start]; exact = [True]
        for span in model.c['stage_durations_s']:
            end = start+span; point = start+.05
            while point < end-1e-12:
                clocks.append(point); exact.append(False); point += .05
            clocks.append(end); exact.append(True); start = end
        return model, np.array(clocks), np.array(exact)

    def test_actual_512s_roundoff_duplicate_has_an_exact_endpoint(self):
        model, clocks, exact = self.clock_fixture(52)
        self.assertEqual(len(clocks), 204)
        coordinates = np.arange(len(clocks), dtype=float)[:, None]
        selected, proof = observed_cycle(model, clocks, coordinates, 520., return_selection=True)
        self.assertEqual(selected.shape, (201, 1)); self.assertEqual(proof['redundant_near_endpoint_samples'], 3)
        for tick in (100, 170, 200): self.assertTrue(exact[int(selected[tick, 0])])
        np.testing.assert_array_equal(clocks[selected[:, 0].astype(int)][[100, 170, 200]], [515., 518.5, 520.])

    def test_all_C1_C120_clocks_remain_actual_not_retimed(self):
        for cycle in range(1, 121):
            model, clocks, _ = self.clock_fixture(cycle)
            data = np.arange(len(clocks), dtype=float)[:, None]
            selected = observed_cycle(model, clocks, data, cycle*10.)
            self.assertEqual(selected.shape, (201, 1))
            self.assertTrue(np.all(np.diff(selected[:, 0]) > 0))

    def test_missing_tick_or_nonboundary_duplicate_still_fails(self):
        model, clocks, _ = self.clock_fixture(20)
        with self.assertRaises(ValueError): observed_cycle(model, np.delete(clocks, 5), np.zeros((len(clocks)-1, 1)), 200.)
        clocks = np.insert(clocks, 5, clocks[5]-1e-12)
        with self.assertRaises(ValueError): observed_cycle(model, clocks, np.zeros((len(clocks), 1)), 200.)

    def test_previous_cycle_near_endpoint_is_not_an_extra_new_cycle_start(self):
        model, old, _ = self.clock_fixture(52)
        _, current, _ = self.clock_fixture(53)
        clocks = np.r_[old, current[1:]]
        data = np.arange(len(clocks), dtype=float)[:, None]
        selected, proof = observed_cycle(model, clocks, data, 530., return_selection=True)
        self.assertEqual(selected.shape, (201, 1))
        self.assertEqual(clocks[int(selected[0, 0])], 520.)
        self.assertTrue(any(row['tick'] == 0 for row in proof['endpoint_selections']))


if __name__ == '__main__': unittest.main()
