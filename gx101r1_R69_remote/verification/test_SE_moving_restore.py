import tempfile
import unittest
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, _candidate, checked_slice, compare_packet
from Review_HeatDriveECC_SEWarmBridge import BRIDGE, EVENTS, GROUPS, WARM, all_bitwise, checked_source, warm_registration
from Run_HeatDriveECC_MechanicalMatrix import write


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

    def test_event_triplets_distinguish_value_equality_from_bit_equality(self):
        k = ('drive','v')
        a = row(np.arange(7)*.001, [1.,1.,1.,0.,1.,1.,1.], 'm/s')
        b = row(np.arange(1,7)*.001, [1.,1.,-0.,1.,1.,1.], 'm/s')
        s = compare_packet({k:a}, {k:b}, 1, 6, (2, 5))
        self.assertEqual(s['matching_trace_keys'], 1)
        self.assertEqual(s['bitwise_matching_trace_keys'], 0)
        self.assertEqual(s['event_three_tick_bitwise_matching_trace_keys'], {'2':0,'5':1})
        self.assertEqual(s['first_bitwise_divergent_traces'][0]['first_difference_tick'], 3)
        with self.assertRaisesRegex(ValueError, 'both sides'):
            compare_packet({k:a}, {k:b}, 1, 6, (6,))

    def test_warm_readback_requires_all_identified_packets(self):
        packets = {k: dict(trace_keys=n,bitwise_matching_trace_keys=n) for k,n in GROUPS.items()}
        self.assertTrue(all_bitwise(packets))
        packets['drive']['bitwise_matching_trace_keys'] -= 1
        self.assertFalse(all_bitwise(packets))
        packets.pop('storage')
        self.assertFalse(all_bitwise(packets))

    def test_warm_registration_does_not_admit_other_time_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'reg.json'
            s = dict(schema='ecc_se_warm_bridge_probe_v1', bridge_window_ticks=BRIDGE,
                     warm_restore_window_ticks=WARM, bridge_event_ticks=EVENTS, production_recovery_allowed=False)
            write(p,s)
            self.assertEqual(tuple(warm_registration(p,sha256(p))['warm_restore_window_ticks']), WARM)
            q = p.with_name('different_stop.json')
            write(q,dict(s,warm_restore_window_ticks=[WARM[0],WARM[1]+1]))
            with self.assertRaisesRegex(ValueError,'exactly the preregistered'):
                warm_registration(q,sha256(q))

    def test_warm_source_link_must_name_precise_point_and_distinct_process(self):
        p = Path('verified_bridge.json')
        parent = dict(execution_sha256='producer_digest',candidate_sha256='op_digest')
        run = dict(process_pid=1,candidate={'path':'warm.mat'})
        link = dict(prefix_review_path=str(p),prefix_review_sha256='review_digest',
                    prefix_execution_sha256='producer_digest',prefix_process_pid=1,
                    operating_point_path='warm.mat',operating_point_sha256='op_digest',snapshot_s=10.4)
        checked_source(dict(process_pid=2),link,p,'review_digest',parent,run,'op_digest',10400)
        with self.assertRaisesRegex(ValueError,'separate process'):
            checked_source(dict(process_pid=1),link,p,'review_digest',parent,run,'op_digest',10400)
        with self.assertRaisesRegex(ValueError,'mistimed'):
            checked_source(dict(process_pid=2),link,p,'review_digest',parent,run,'op_digest',10399)


if __name__ == '__main__':
    unittest.main()
