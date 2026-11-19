import unittest

import numpy as np

from Run_HeatDriveECC_SENativeDiskReplay import GROUPS, stitch


def packet(ticks, values):
    row = dict(time_s=np.array(ticks)*.001, values=np.array(values, dtype=float)[:, None], unit='K')
    return {g: {('stock', 'T'): dict(row)} for g in GROUPS}


class NativeDiskReplayStitchTests(unittest.TestCase):
    def test_keep_each_exact_absolute_tick_once(self):
        a = packet([260000, 260001], [303., 304.])
        b = packet([260001, 260002, 260003], [304., 305., 306.])
        merged = stitch([a, b], [260000, 260001, 260003])
        for group in merged.values():
            row = group['stock', 'T']
            np.testing.assert_array_equal(row['time_s'], np.arange(260000, 260004)*.001)
            np.testing.assert_array_equal(row['values'][:, 0], [303., 304., 305., 306.])

    def test_refuse_different_raw_bits_at_a_duplicate_tick(self):
        a = packet([260000, 260001], [1., 0.])
        b = packet([260001, 260002], [-0., 1.])
        with self.assertRaisesRegex(ValueError, 'Nonidentical'):
            stitch([a, b], [260000, 260001, 260002])

    def test_refuse_missing_output_tick(self):
        a = packet([260000, 260002], [303., 305.])
        b = packet([260002, 260003], [305., 306.])
        with self.assertRaisesRegex(ValueError, 'Missing, duplicate, or shifted'):
            stitch([a, b], [260000, 260002, 260003])
