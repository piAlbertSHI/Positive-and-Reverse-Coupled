import unittest
from unittest.mock import patch

import numpy as np

import Run_HeatDriveECC_SMARoutedWarmC3 as c3


class RoutedC3Tests(unittest.TestCase):
    def test_phase_alignment_preserves_absolute_terminal_payload(self):
        key = ('stock', 'energy')
        t = np.arange(20000, 20004)*c3.DT
        t[1] = np.nextafter(t[1], np.inf)
        values = np.array([[1100.], [1101.], [1102.], [1103.]])
        rows = {key: dict(unit='J', time_s=t, values=values)}
        context = {'full': rows, 'groups': {'native': rows}}
        with patch.object(c3, 'FULL_TICKS', 3):
            result = c3.local_cycle(context, rows, 20000, 20000, {})
            self.assertTrue(np.array_equal(result['time'], np.arange(4)*c3.DT))
            self.assertTrue(np.shares_memory(result['native'][key]['values'], values))
            self.assertEqual(result['native'][key]['values'][-1, 0], 1103.)
            t[-1] += .0001
            with self.assertRaisesRegex(ValueError, 'Missing, duplicate, or shifted'):
                c3.local_cycle(context, rows, 20000, 20000, {})

    def test_terminal_release_requires_entry_prefix_mechanism_and_capacity(self):
        complete = dict(trace_keys=750, bitwise_matching_trace_keys=750, window_samples=501)
        entry = dict(complete, window_samples=1)
        self.assertTrue(c3.passed_for_candidate(complete, entry, True, True))
        for p, e, gate, capacity in (
                (dict(complete, window_samples=500), entry, True, True),
                (dict(complete, bitwise_matching_trace_keys=749), entry, True, True),
                (complete, dict(entry, bitwise_matching_trace_keys=749), True, True),
                (complete, entry, False, True), (complete, entry, True, False)):
            with self.subTest(prefix=p, entry=e, mechanism=gate, capacity=capacity):
                self.assertFalse(c3.passed_for_candidate(p, e, gate, capacity))


if __name__ == '__main__':
    unittest.main()
