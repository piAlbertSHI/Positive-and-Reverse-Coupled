import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import numpy as np

from Run_HeatDriveECC_MechanicalMatrix import read
from Run_HeatDriveECC_SENativeCycleChain import (
    CYCLE_SCHEMA, extension_range, require_command_prefix, require_passed_review, rolling_thermal, run_chain,
)


LIMITS = dict(temperature_endpoint=.05,temperature_p99=.05,temperature_rms=.01,
              phase_mean_extrema=1e-4,phase_p99=.002,phase_rms=.0004)


def feature(offset=0):
    return dict(T=np.full((401,45),295.+offset),x=np.full((401,42),.6),ends=np.full((2,5),295.+offset),
                phase_extrema=np.full((2,4),.6))


class NativeChainTest(unittest.TestCase):
    def test_thermal_screen_requires_all_ten_native_cycles(self):
        self.assertFalse(rolling_thermal([feature()]*9,LIMITS)['public_periodic_pass'])
        r = rolling_thermal([feature()]*10,LIMITS)
        self.assertTrue(r['public_periodic_pass'])
        self.assertFalse(r['complete_native_internal_periodicity_verified'])

    def test_earlier_hot_transient_expires_only_outside_rolling_window(self):
        xs = [feature(1)]+[feature()]*9
        self.assertFalse(rolling_thermal(xs,LIMITS)['public_periodic_pass'])
        self.assertTrue(rolling_thermal(xs+[feature()],LIMITS)['public_periodic_pass'])

    def test_rejected_or_other_chain_endpoint_cannot_be_a_parent(self):
        r = dict(schema=CYCLE_SCHEMA,absolute_cycle_ticks=[40000,50000],production_recovery_allowed=False,
                 rejected_diagnostic=False,candidate_may_only_enter_bounded_native_restore_audit=True,
                 diagnostic_gates={str(i):True for i in range(15)},completed_cycle=5,chain_registration_sha256='registered')
        require_passed_review(r,5,'registered')
        with self.assertRaisesRegex(ValueError,'not a passed'):
            require_passed_review(r,5,'other')
        r['diagnostic_gates']['4'] = False
        with self.assertRaisesRegex(ValueError,'not a passed'):
            require_passed_review(r,5,'registered')

    def test_previous_command_prefix_cannot_be_substituted(self):
        base = dict(extended_time_s=np.array([0.,1.]),extended_values=np.zeros((2,7)))
        new = dict(extended_time_s=np.array([0.,1.,2.]),extended_values=np.zeros((3,7)))
        require_command_prefix(base,new)
        new['extended_values'][1,0] = np.nextafter(0.,1.)
        with self.assertRaisesRegex(ValueError,'earlier command tick'):
            require_command_prefix(base,new)

    def test_stops_immediately_and_records_last_good_cycle_on_rejection(self):
        class Stub:
            spec = {'max_registered_cycle':20}
            max_cycle = 20
            extension = None
            protected = {}

            def __init__(self):
                self.seen = []

            def progress(self):
                return dict(latest_mechanism_passed_cycle=4)

            def run_case(self,matlab,case,n,reused_entry,entry_only):
                case.mkdir();self.seen.append(n)
                return 'seam_rejected'

        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)/'next'
            chain = Stub()
            self.assertEqual(run_chain(chain,None,root,7),2)
            self.assertEqual(chain.seen,[5])
            result = read(root/'C005'/'REJECTED_DO_NOT_RESUME.json')
            self.assertFalse(result['use_failed_candidate'])
            self.assertEqual(result['last_good']['latest_mechanism_passed_cycle'],4)

    def test_extension_does_not_rewrite_the_base_registration_or_admit_a_different_prefix(self):
        r = dict(schema='ecc_se_native_guarded_chain_extension_v1',base_registration_sha256='base',
                 production_recovery_allowed=False,cycle_range=[21,32])
        self.assertEqual(extension_range(r,'base',20),[21,32])
        for different_base,latest in (('other',20),('base',19)):
            with self.assertRaisesRegex(ValueError,'Invalid bounded extension'):
                extension_range(r,different_base,latest)


if __name__ == '__main__':
    unittest.main()
