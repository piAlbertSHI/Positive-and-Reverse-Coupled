import unittest

import numpy as np

from Run_HeatDriveECC_SMAResistiveC2 import PREFIX_LAYOUT, prefix_digest, prefix_pair


class ResistiveC2Evidence(unittest.TestCase):
    def setUp(self):
        clock=np.arange(20001)*.001
        v=np.column_stack((clock, -clock))
        self.key=('bed','T')
        self.first={self.key:dict(time_s=clock[:10001],values=v[:10001],unit='K')}
        self.second={self.key:dict(time_s=clock[10000:],values=v[10000:],unit='K')}
        self.full={self.key:dict(time_s=clock,values=v,unit='K')}
        self.ref=dict(path=__file__,sha256='A'*64)
        self.receipt=dict(prefix_compacted=True,prefix=dict(reference=self.ref,layout=PREFIX_LAYOUT,
            samples_compared=10001,native_prefix_sha256=prefix_digest(self.first)))

    def test_compacted_prefix_is_independently_recoverable(self):
        a,b,p=prefix_pair(self.first,self.second,self.receipt,self.ref,'workspace')
        self.assertIs(a,self.first)
        self.assertIs(b,self.second)
        self.assertTrue(p['bitwise_pass'])
        self.assertEqual(p['scalar_values'],20002)
        self.receipt['prefix']['native_prefix_sha256']='B'*64
        with self.assertRaisesRegex(ValueError,'Invalid witness'):
            prefix_pair(self.first,self.second,self.receipt,self.ref,'workspace')

    def test_compaction_must_match_shared_tick(self):
        x=self.second[self.key]['values'].copy()
        x[0,0]+=1e-6
        altered={self.key:dict(self.second[self.key],values=x)}
        _,_,p=prefix_pair(self.first,altered,self.receipt,self.ref,'workspace')
        self.assertFalse(p['bitwise_pass'])

    def test_nonidentical_packet_keeps_both_windows_and_localizes_difference(self):
        x=self.full[self.key]['values'].copy()
        x[75,0]+=1e-6
        altered={self.key:dict(self.full[self.key],values=x)}
        a,b,p=prefix_pair(self.first,altered,{'prefix_compacted':False},self.ref,'workspace')
        self.assertFalse(p['bitwise_pass'])
        self.assertEqual(p['first_divergent_traces'][0]['first_difference_tick'],75)
        self.assertNotEqual(a[self.key]['values'][75,0],self.first[self.key]['values'][75,0])
        self.assertEqual(b[self.key]['time_s'][0],10.)
