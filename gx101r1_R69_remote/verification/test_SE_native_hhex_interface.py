import unittest

import numpy as np

from Audit_HeatDriveECC_SENativeHHEXInterface import exchange_check, observed_conserving_cut


def topology(keys, edges):
    def block(k):return k.rsplit(':',1)[0]
    return dict(vertices=[dict(key=k,block_path=block(k)) for k in keys],
        blocks=[dict(block_path=k,block_type='SimscapeBlock') for k in sorted({block(x) for x in keys})],
        edges=[dict(a=i,b=j,kind='physical_wire_net') for i,j in edges])


class SharedHHEXTests(unittest.TestCase):
    def test_interface_cuts_one_thermal_wire_not_fluid_or_conductive_element(self):
        liquid=topology(['SMA:A','SE:A'],[])
        heat=topology(['SMA:H','SMA_link:B','SMA_link:A','mass:M','SE_link:A','SE_link:B','SE:H'],
                      [(1,2),(3,4),(3,5),(4,5),(6,7)])
        r=observed_conserving_cut([liquid,heat],sma='SMA:A',se='SE:A',interface='SMA_link:A')
        self.assertTrue(r['sides_separate'] and r['combined_side_coverage'])
        self.assertEqual(r['SMA_reachable_ports'],4)
        self.assertEqual(r['SE_reachable_ports'],5)

    def test_equal_endpoint_accounting_hides_unpaired_exchange(self):
        time=np.array([0.,.125,.25,.375]); q=np.array([0.,32.,0.,0.]); z=np.zeros_like(q)
        cap=2.; temp=300.+np.r_[0.,-np.cumsum(np.diff(time)*q[1:])/cap]
        r=exchange_check(time,[.125,.375],cap,temp,-q,z,q,z)
        self.assertEqual(r['BE_full_cycle_residual_J'],0)
        error=r['one_tick_unilateral_lag_counterexamples']['SMA']
        self.assertEqual(error['signed_full_cycle_error_J'],0)
        self.assertEqual(error['signed_error_by_stage_J'],[4.,-4.])
        self.assertEqual(error['total_absolute_unpaired_transfer_J'],8.)
