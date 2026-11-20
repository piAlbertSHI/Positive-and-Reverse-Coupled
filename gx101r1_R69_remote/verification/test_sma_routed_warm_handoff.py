import argparse
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy.io import savemat

import Run_HeatDriveECC_SMARoutedWarmHandoff as m


class WarmHandoffTests(unittest.TestCase):
    def test_independent_absolute_clock_satisfies_registered_ulp_criterion(self):
        t = np.arange(20000, 20003)*m.DT
        workspace_time = t.copy()
        workspace_time[1] = np.nextafter(t[1], np.inf)
        packets = {k: dict(group=k, columns=1) for k in m.GROUPS}

        def read(_, p):
            g = p['group']
            return {(g, 'trace'): dict(time_s=workspace_time if g == 'workspace' else t,
                                     unit='K', values=np.zeros((3, 1)))}

        with (patch.object(m, 'GROUPS', dict.fromkeys(packets, 1)),
              patch.object(m, 'observed', side_effect=read)):
            actual, data, roundoff = m.arm_packets({'packets': packets}, Path('.'), 20000, 20002)
            self.assertIs(actual, t)
            self.assertIs(data['workspace', 'trace']['time_s'], workspace_time)
            self.assertEqual(roundoff['workspace'], np.spacing(t[1]))
            workspace_time[1] = t[1]+.0001
            with self.assertRaisesRegex(ValueError, 'Missing, duplicate, or shifted'):
                m.arm_packets({'packets': packets}, Path('.'), 20000, 20002)

    def test_include_both_cut_boundaries_and_signed_zero(self):
        key = ('stock', 'temperature')
        start = 20000
        t = np.arange(start, start+3)*m.DT
        ref = {key: dict(time_s=t, values=np.array([[312.0], [0.0], [313.0]]), unit='K')}
        y = np.array([[-0.0], [313.0]])
        tail = {key: dict(time_s=t[1:], values=y, unit='K')}
        r = m.compare_packet(ref, tail, start+1, start+2, reference_origin=start)
        self.assertEqual(r['matching_trace_keys'], 1)
        self.assertEqual(r['bitwise_matching_trace_keys'], 0)
        self.assertEqual(r['first_bitwise_divergent_traces'][0]['first_difference_tick'], start+1)
        with self.assertRaisesRegex(ValueError, 'Missing, duplicate, or shifted'):
            m.compare_packet(ref, m.first_sample(tail), start+1, start+2, reference_origin=start)

    def test_one_sample_entry_detects_inventory_change(self):
        key = ('liquid', 'stored_energy')
        t = np.arange(3)*m.DT
        old = {key: dict(time_s=t, values=np.array([[900.], [901.], [902.]]), unit='J')}
        warm = {key: dict(time_s=t[2:], values=np.array([[902.01]]), unit='J')}
        r = m.compare_packet(old, m.first_sample(warm), 2, 2)
        self.assertEqual(r['bitwise_matching_trace_keys'], 0)
        self.assertEqual(r['first_divergent_traces'][0]['first_difference_tick'], 2)

    def test_command_extension_checks_input_prefix_and_entire_tail(self):
        names = sorted(m.EXTEND)
        t = np.arange(30001)*m.DT
        y = np.tile((np.arange(t.size) % 10000)[:, None], (1, len(names))).astype(float)
        old = {n: m.command_hash(t[:20001], y[:20001, i]) for i, n in enumerate(names)}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'extended_command_witness.mat'
            for corrupt in (False, True):
                if corrupt:
                    y[29000, -1] += 1
                savemat(p, {'witness': dict(names=np.array(names, dtype=object), time_s=t, values=y)})
                e = dict(command_witness=m.info(p),
                         command_hashes={n: m.command_hash(t,y[:,i]) for i,n in enumerate(names)})
                if corrupt:
                    with self.assertRaisesRegex(ValueError, 'periodic extension'):
                        m.check_command_witness(e, old, p.parent)
                else:
                    self.assertEqual(m.check_command_witness(e, old, p.parent), m.info(p))

    def test_rejected_anchor_never_starts_the_cut(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'new'
            registration = Path(d)/'registration.json'
            registration.write_text('{}', encoding='utf-8')
            a = argparse.Namespace(registration=registration, registration_sha256=m.sha256(registration),
                                   matlab='test-no-MATLAB')

            def reject(arm, folder, *args):
                self.assertEqual(arm, 'anchor')
                folder.mkdir()
                m.write(folder/'independent_review.json', {'scope_pass': False})
                return {'scope_pass': False}, {}

            with (patch.object(m, 'registration', return_value={'fresh_output_root': str(root)}),
                  patch.object(m, 'source_context', return_value={}),
                  patch.object(m, 'launch', return_value={'completed': True}) as launch,
                  patch.object(m, 'review', side_effect=reject), patch('builtins.print')):
                self.assertEqual(m.main(a), 2)
            self.assertEqual(launch.call_count, 1)
            self.assertFalse((root/'cut').exists())


if __name__ == '__main__':
    unittest.main()
