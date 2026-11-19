import unittest

import numpy as np

from Review_HeatDriveECC_SEEndpointCost import SETTING, checked_logging
from Review_HeatDriveECC_SEPrechargedRestoreProbe import compare_packet
from Review_HeatDriveECC_SEWarmC3 import COMMANDS, DT, trace_window, validate_command_array


def witness():
    first = np.zeros((10001,7))
    first[1:-1] = np.arange(9999)[:,None]*1e-6
    prefix = np.vstack((first,first[1:]))
    return dict(names=COMMANDS,prefix_values=prefix,extended_values=np.vstack((prefix,first[1:])),
                prefix_time_s=np.arange(20001)*DT,extended_time_s=np.arange(30001)*DT)


class NativeSuccessorTest(unittest.TestCase):
    def test_exact_command_extension(self):
        a = witness()
        np.testing.assert_array_equal(validate_command_array(a),a['prefix_values'])

    def test_reject_changed_bits_in_prefix_or_tail(self):
        for i in (3560,18613,21304,30000):
            a = witness()
            with self.subTest(tick=i), self.assertRaisesRegex(ValueError,'exact copy'):
                a['extended_values'][i,2] = np.nextafter(a['extended_values'][i,2],np.inf)
                validate_command_array(a)

    def test_cycle_view_uses_both_native_endpoints(self):
        t = np.arange(10400,30001)*DT
        key = ('probe','T')
        v = np.arange(t.size,dtype=float)[:,None]
        window = trace_window({key:dict(time_s=t,values=v,unit='K')},20000,30000,origin=10400,end=30000)
        self.assertEqual(window[key]['values'].shape,(10001,1))
        self.assertTrue(np.shares_memory(v,window[key]['values']))
        self.assertEqual(window[key]['time_s'][[0,-1]].tolist(),[20,30])
        self.assertEqual(window[key]['values'][[0,-1],0].tolist(),[9600,19600])

    def test_shifted_or_truncated_trace_is_not_regridded(self):
        t = np.arange(10400,30001)*DT
        v = np.zeros((t.size,1))
        for changed in (t[:-1],t+DT,t[::-1]):
            with self.subTest(n=len(changed)), self.assertRaisesRegex(ValueError,'absolute ticks'):
                trace_window({('probe','T'):dict(time_s=changed,values=v,unit='K')},20000,30000,
                             origin=10400,end=30000)

    def test_clock_representation_is_not_a_signal_change(self):
        t = np.arange(10400,30001)*DT
        t[10500] = np.nextafter(t[10500],np.inf)
        key = ('probe','T')
        v = np.ones((t.size,1))
        out = trace_window({key:dict(time_s=t,values=v,unit='K')},20000,30000,origin=10400,end=30000)[key]
        self.assertEqual(out['time_s'][900],t[10500])
        self.assertTrue(np.shares_memory(v,out['values']))

    def test_advance_command_prefix_without_wrap_or_dropped_boundary(self):
        a = witness()
        a['extended_values'] = np.vstack((a['extended_values'],a['prefix_values'][1:1101]))
        a['extended_time_s'] = np.arange(31101)*DT
        validate_command_array(a,31100)
        a['extended_values'][30001,0] = 1
        with self.assertRaisesRegex(ValueError,'exact copy'):
            validate_command_array(a,31100)

    def test_comparison_indexes_relative_to_actual_reference_start(self):
        k = ('pump','p')
        t = np.arange(29999,30003)*DT
        trace = dict(unit='Pa',time_s=t,values=np.arange(4,dtype=float)[:,None])
        new = dict(unit='Pa',time_s=t[1:3],values=trace['values'][1:3])
        r = compare_packet({k:trace},{k:new},30000,30001,reference_origin=29999)
        self.assertEqual(r['bitwise_matching_trace_keys'],1)
        self.assertEqual(r['scalar_values'],2)

    def test_statistics_contrast_cannot_change_logging_decimation(self):
        b = {SETTING:'on','SimscapeLogType':'all','SimscapeLogDecimation':1}
        a = dict(b,**{SETTING:'off'})
        e = dict(observation_settings_before=b,observation_settings_effective=a,
                 vendor_wall_s={'initialize':10,'execute':2,'terminate':1,'total':13})
        self.assertEqual(checked_logging(e,False),a)
        a['SimscapeLogDecimation'] = 2
        with self.assertRaisesRegex(ValueError,'more than'):
            checked_logging(e,False)


if __name__ == '__main__':
    unittest.main()
