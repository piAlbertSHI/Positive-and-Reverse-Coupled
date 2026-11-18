import unittest

import numpy as np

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
        window = trace_window({key:dict(time_s=t,values=v,unit='K')},20000,30000,origin=10400,end=30000,clock=t)
        self.assertEqual(window[key]['values'].shape,(10001,1))
        self.assertTrue(np.shares_memory(v,window[key]['values']))
        self.assertEqual(window[key]['time_s'][[0,-1]].tolist(),[20,30])
        self.assertEqual(window[key]['values'][[0,-1],0].tolist(),[9600,19600])

    def test_shifted_or_truncated_trace_is_not_regridded(self):
        t = np.arange(10400,30001)*DT
        v = np.zeros((t.size,1))
        for changed in (t[:-1],t+DT,t[::-1]):
            with self.subTest(n=len(changed)), self.assertRaisesRegex(ValueError,'native clock'):
                trace_window({('probe','T'):dict(time_s=changed,values=v,unit='K')},20000,30000,
                             origin=10400,end=30000,clock=t)


if __name__ == '__main__':
    unittest.main()
