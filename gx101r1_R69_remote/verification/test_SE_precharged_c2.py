import tempfile
import unittest
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Register_HeatDriveECC_SEPrechargedC2 import C2_FIELDS, register
from Review_HeatDriveECC_SECompliantCycle import check_continuous_pair, wall_balance
from Review_HeatDriveECC_SEPrechargedC2 import GROUPS, compare_prefix, distribution, split_cycles
from Run_HeatDriveECC_MechanicalMatrix import read, write


class PrechargedC2Tests(unittest.TestCase):
    def test_slicing_preserves_the_same_boundary_state_and_later_history(self):
        t = np.arange(20001)*.001
        states = np.arange(t.size)[:, None]
        data = dict(time=t, **{g: {'x': dict(time_s=t, values=states, unit='K')} for g in GROUPS})
        a, b = split_cycles(data)
        self.assertEqual(a['time'][-1], 10.)
        self.assertEqual(b['time'][0], 0.)
        np.testing.assert_array_equal(a['native']['x']['values'][-1], b['native']['x']['values'][0])
        np.testing.assert_array_equal(b['native']['x']['values'], states[10000:])
        self.assertTrue(np.shares_memory(states, b['native']['x']['values']))
        stats = compare_prefix(a, b)
        self.assertEqual(stats['native']['equal_trace_keys'], 0)
        self.assertEqual(stats['native']['scalar_difference_by_native_unit']['K']['maximum'], 10000)
        data['native']['x']['time_s'] = t+.001
        with self.assertRaisesRegex(ValueError, 'common clock'):
            split_cycles(data)

    def test_nearest_rank_and_rms_are_not_peak_tests(self):
        d = np.zeros((401, 2))
        d[16, 1] = .1
        s = distribution(d, ['SMA', 'SE'], np.arange(401)*.025)
        self.assertEqual(s['maximum'], .1)
        self.assertEqual(s['p99'], 0)
        self.assertAlmostEqual(s['rms'], .1/np.sqrt(d.size))
        self.assertEqual(s['peak_channel'], 'SE')
        self.assertAlmostEqual(s['peak_local_time_s'], .4)

    def test_requiring_a_second_cold_wall_is_a_false_failure(self):
        t = np.arange(21)*.001
        c, tau, p0 = 8e-13, 1., 8e5
        wall = 1.e-8+t*1.e-10
        spring = p0+wall/c
        rate = np.full_like(t, 1.e-10)
        p = spring+tau*rate/c
        power = (p-spring)*rate
        warm = wall_balance(t, p, spring, wall, rate, power, c, tau, p0, cold_start=False)
        self.assertTrue(warm['passive_wall_balance_pass'])
        self.assertFalse(warm['cold_zero_offset_applicable'])
        self.assertFalse(wall_balance(t, p, spring, wall, rate, power, c, tau, p0)['passive_wall_balance_pass'])
        changed = wall.copy(); changed[10] = 0.
        self.assertFalse(wall_balance(t, p, spring, changed, rate, power, c, tau, p0,
                                      cold_start=False)['passive_wall_balance_pass'])

    def test_registration_and_readback_do_not_grant_state_transfer(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            e, r, parent, out = (root/f'{x}.json' for x in ('e','r','parent','out'))
            base = dict(schema='ecc_se_compliant_continuous_c1_v1', passed_preflight_readback_path='old.json')
            write(parent, base)
            prior = dict(window_s=[0,10], contract_sha256=sha256(parent), collection_complete=True,
                         stop_event='ReachedStopTime', OP_imported_or_saved=False,
                         precharge={'recipe_sha256':'recipe'}, execution_numerics={'clock':.001})
            write(e, prior)
            record = dict(execution_sha256=sha256(e), C1_observed_scope_pass=True, restart_eligible=False,
                          matched_precharge_and_phase_program=dict(C1_diagnostic_capacity_conditions_met=True))
            write(r, record)
            register(parent, e, sha256(e), r, sha256(r), out)
            spec = read(out)
            self.assertEqual({k:v for k,v in spec.items() if k not in C2_FIELDS}, base)
            names = {f'SE_PhaseSynchronousValve_{j}' for j in range(1,7)} | {
                'SE_compliant_requested_velocity','SMA_L_valve_command','SMA_pressure_feedback_reset_command'}
            execution = dict(prior, schema='ecc_se_precharged_continuous_c2_execution_v1', window_s=[0,20],
                complete_state_imported=False, periodic_gate_evaluated=False, Table4_eligible=False,
                C1_reference=dict(execution_sha256=sha256(e), readback_sha256=sha256(r), state_transfer=False,
                                  identical_registered_recipe=True),
                two_cycle_program=dict(period_s=10, requested_cycles=2,
                    existing_input_horizons_s={k:[0,20] for k in names},
                    repeated_only_new_SE_valve_and_shaft_waveform=True,
                    one_continuous_integration_no_external_reset=True,
                    original_SMA_and_constitutive_control_unchanged=True),
                quarantine_snapshot=dict(written=False, restart_qualified=False, production_recovery_allowed=False,
                                         modified_dataset=False))
            self.assertEqual(check_continuous_pair(execution, spec), base)
            with self.assertRaisesRegex(ValueError, 'never a restart'):
                check_continuous_pair(dict(execution, complete_state_imported=True), spec)
            execution['two_cycle_program']['existing_input_horizons_s']['SMA_L_valve_command'] = [0,10]
            with self.assertRaisesRegex(ValueError, 'source coverage'):
                check_continuous_pair(execution, spec)
            execution['two_cycle_program']['existing_input_horizons_s']['SMA_L_valve_command'] = [0,1000]
            execution['quarantine_snapshot']['restart_qualified'] = True
            with self.assertRaisesRegex(ValueError, 'quarantined'):
                check_continuous_pair(execution, spec)
            with self.assertRaisesRegex(ValueError, 'accepted cold'):
                fail = root/'rejected.json'
                write(fail, dict(record, C1_observed_scope_pass=False))
                register(parent, e, sha256(e), fail, sha256(fail), root/'must_not_write.json')


if __name__ == '__main__':
    unittest.main()
