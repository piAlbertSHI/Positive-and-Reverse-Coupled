"""Regress the reusable absolute clock and checkpoint admission boundaries."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.io import savemat

from Review_HeatDriveECC_SEWarmC3 import COMMANDS
from Run_HeatDriveECC_HHEXBundleContinuation import (
    CHANNELS, ENTRY, MEMORY_WIDTHS, SCHEMA, bounds, checked_terminal, command_witness, exact_count,
)
from Run_HeatDriveECC_SMARoutedWarmHandoff import DT, command_hash, info


class BundleContinuationTest(unittest.TestCase):
    def test_adjacent_absolute_clock(self):
        self.assertEqual(bounds(4), ((30000, 40000), (30000, 30500)))
        self.assertEqual(bounds(20), ((190000, 200000), (190000, 190500)))
        for invalid in (0, 3, 4., True, 201):
            with self.assertRaises(ValueError):
                bounds(invalid)

    def test_exact_prefix_counts_both_identities_and_frames(self):
        sample = dict(trace_keys=751, bitwise_matching_trace_keys=751, window_samples=501)
        self.assertTrue(exact_count(sample, 501))
        self.assertFalse(exact_count(sample, 500))
        self.assertFalse(exact_count(sample | dict(trace_keys=752), 501))

    def test_unchanged_prefix_extends_and_tampered_prior_is_rejected(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            path = root/ENTRY/'extended_command_witness.mat'
            path.parent.mkdir()
            t = np.arange(40001)*DT
            one = np.zeros((10000, 7))
            one[234:314] = np.arange(1, 8)/8
            values = np.vstack((np.zeros((1, 7)), np.tile(one, (4, 1))))
            savemat(path, {'witness': dict(names=np.asarray(COMMANDS, dtype=object), time_s=t, values=values)})

            def hashes(size):
                return {n: command_hash(t[:size], values[:size, j]) for j, n in enumerate(COMMANDS)}

            c = SimpleNamespace(root=root, window=(30000, 40000), e=dict(command_hashes=hashes(30001)))
            e = dict(command_witness=info(path), original_command_hashes=hashes(20001), command_hashes=hashes(40001))
            self.assertEqual(command_witness(c, e), info(path))
            c.e['command_hashes'][COMMANDS[0]] = e['command_hashes'][COMMANDS[0]]
            with self.assertRaisesRegex(ValueError, 'command digest changed'):
                command_witness(c, e)

    def test_rejected_science_or_bad_exit_cannot_propagate(self):
        op = Path('expected_op.mat').resolve()

        def ref(path):
            return dict(path=str(Path(path).resolve()), sha256=path)

        def exact(samples):
            return dict(window_samples=samples, trace_keys=CHANNELS, bitwise_matching_trace_keys=CHANNELS)

        reg, execution, review, terminal = (ref(k) for k in ('reg', 'execution', 'review', 'terminal'))
        z = dict(scope_pass=True, registration=reg, cycle_readback=review, terminal_decision=terminal,
                 production_recovery_allowed=False, Table4_eligible=False)
        p = dict(scope_pass=True, original_mechanism_pass=True, capacity_pass=True,
                 full_cycle_mechanism_evaluated=True, signed_HHEX_and_shared_sink_pass=True,
                 sample_count=10001, named_channels=CHANNELS, exact_prior_terminal_entry=exact(1), exact_warm_prefix=exact(501),
                 candidate_may_be_quarantined_for_separate_next_seam_audit=True, registration=reg, source=execution,
                 production_recovery_allowed=False, Table4_eligible=False, restart_eligible=False)
        q = dict(schema=SCHEMA+'_terminal_decision_v1', written=True, scope_pass=True, readback_exit=0, snapshot_s=40,
                 public_state_group_count=73, registration_sha256=reg['sha256'], execution_sha256=execution['sha256'],
                 readback_path=review['path'], readback_sha256=review['sha256'], production_recovery_allowed=False,
                 restart_eligible=False, named_public_memory={k: dict(width=w) for k, w in MEMORY_WIDTHS.items()},
                 path=str(op), sha256='mocked_op_digest')
        run = dict(completed=True, process_exit=0, execution=execution,
                   terminal=execution | dict(terminal_written=True, terminal_decision_sha256=terminal['sha256']))
        with patch('Run_HeatDriveECC_HHEXBundleContinuation.sha256', return_value=q['sha256']):
            self.assertTrue(checked_terminal(run, z, p, q, reg, op, 4))
            self.assertFalse(checked_terminal(run | dict(process_exit=1), z, p, q, reg, op, 4))
            self.assertFalse(checked_terminal(run, z, p | dict(original_mechanism_pass=False), q, reg, op, 4))
            self.assertFalse(checked_terminal(run, z, p, q | dict(readback_sha256='stale'), reg, op, 4))
