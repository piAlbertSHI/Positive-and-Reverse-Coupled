import tempfile
import unittest
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, _candidate, checked_slice, compare_packet


def row(t, v, unit='K'):
    return dict(time_s=np.asarray(t,dtype=np.float64), values=np.asarray(v,dtype=np.float64).reshape(len(t),-1), unit=unit)


class MovingRestoreTests(unittest.TestCase):
    def test_direct_match_counts_complete_named_vector(self):
        key = ('bed','constitutive')
        a = row([0,.001,.002,.003], [[0.,1.],[2.,3.],[4.,5.],[6.,7.]])
        b = row([.001,.002,.003], a['values'][1:])
        result = compare_packet({key:a}, {key:b}, 1, 3)
        self.assertEqual(result['scalar_values'], 6)
        self.assertEqual(result['matching_trace_keys'], 1)
        self.assertEqual(result['bitwise_matching_trace_keys'], 1)

    def test_does_not_hide_a_single_roundoff_divergence(self):
        key = ('bed','constitutive')
        a = row([0,.001,.002], [1.,2.,3.])
        b = row([.001,.002], [np.nextafter(2.,3.),3.])
        result = compare_packet({key:a}, {key:b}, 1, 2)
        self.assertEqual(result['matching_trace_keys'], 0)
        self.assertEqual(result['first_divergent_traces'][0]['first_difference_tick'], 1)

    def test_clock_error_cannot_be_interpolated_or_discarded(self):
        for t in ([.002,.003], [.001,.001,.003], [.001,.0021,.003], [.001,np.nan,.003]):
            with self.subTest(t=t), self.assertRaises(ValueError):
                checked_slice(np.asarray(t), 1, 3)

    def test_reject_missing_duplicate_identity_or_units(self):
        a = row([0,.001,.002], [1.,2.,3.]); k = ('buffer','T')
        b = row([.001,.002], [2.,3.], unit='degC')
        with self.assertRaisesRegex(ValueError,'identities'):
            compare_packet({k:a}, {}, 1, 2)
        with self.assertRaisesRegex(ValueError,'Unit'):
            compare_packet({k:a}, {k:b}, 1, 2)

    def test_candidate_must_match_local_named_nonzero_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root/'QUARANTINE_native_prefix_operating_point.mat'
            p.write_bytes(b'fixture')
            e = root/'prefix_execution.json'
            c = dict(path=str(p),sha256=sha256(p),snapshot_s=3.56,public_state_group_count=73,
                     named_memory={k: {'width': width, 'max': 1.} for k,width in MEMORY_WIDTHS.items()},
                     production_recovery_allowed=False)
            self.assertEqual(_candidate({'candidate':c}, e, 3.56), c['sha256'])
            c['named_memory']['SMAPressurePI_Integrator']['max'] = 0.
            with self.assertRaisesRegex(ValueError,'moving prefix state'):
                _candidate({'candidate':c}, e, 3.56)


if __name__ == '__main__':
    unittest.main()
