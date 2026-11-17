import unittest
import numpy as np

from HeatDriveECC_CaloricPeriodicity import cubic_absolute_max, CubicPhaseCycles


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


if __name__ == '__main__': unittest.main()
