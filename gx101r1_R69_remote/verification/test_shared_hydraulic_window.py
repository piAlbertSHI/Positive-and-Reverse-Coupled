import unittest

import numpy as np

from Review_HeatDriveECC_SharedHydraulicWindow import integrals


class SharedHydraulicWindowTests(unittest.TestCase):
    def test_work_is_pressure_rise_times_signed_delivery_at_actual_right_end(self):
        t = np.array([0., .1, .3]); a = np.array([1., 1., 1.])*1e6; b = 2*a
        q = np.array([111., 3., -1.])*1e-6
        r = integrals(t, a, b, q, np.zeros(3))
        self.assertAlmostEqual(r['hydraulic_work_signed_J'], .1)
        self.assertAlmostEqual(r['hydraulic_work_positive_J'], .3)
        self.assertAlmostEqual(r['hydraulic_work_negative_J'], -.2)
        self.assertAlmostEqual(r['volumetric_delivery_signed_m3'], .1e-6, places=14)
        self.assertAlmostEqual(r['volume_throughput_m3'], .5e-6, places=14)
        self.assertEqual(r['native_source_thermal_energy_J'], 0.)

    def test_adjacent_windows_do_not_integrate_the_shared_sample_twice(self):
        t = np.array([0., .005, .009, .015]); a = np.ones(4)*1e6; b = a+1e5
        q = np.array([0., -2e-6, 4e-6, 1e-6]); native = np.array([10., 12., 12., 15.])
        all_args = t, a, b, q, native
        total = integrals(*all_args)
        parts = [integrals(*(x[s] for x in all_args)) for s in (slice(None, 3), slice(2, None))]
        for key, value in total.items(): self.assertAlmostEqual(value, sum(x[key] for x in parts))


if __name__ == '__main__':
    unittest.main()
