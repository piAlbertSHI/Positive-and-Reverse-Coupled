import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Run_HeatDriveECC_SMASelectorHandoff import (
    ARM_NAMES, STEPS, add_valve_meters, decide, eos_initial_temperature, score_flow, split_branch,
)


class SelectorFixtureTest(unittest.TestCase):
    def test_branch_cut_preserves_other_peers(self):
        g=[{'Common:A','V1:B','V2:B'}]
        split_branch(g,'V1:B','Common:A','Branch')
        self.assertEqual(g,[{'Common:A','V2:B','Branch:A'},{'Branch:B','BranchLoss:A'},{'V1:B','BranchLoss:B'}])
        with self.assertRaises(ValueError):split_branch(g,'V1:B','Common:A','Branch')

    def test_passive_meter_does_not_shorten_other_connections(self):
        g=[{f'M{x}:B',f'V{x}:A'} for x in range(1,7)]
        add_valve_meters(g)
        self.assertEqual(len(g),12)
        self.assertIn({'M4:B','V4Meter:A'},g)
        self.assertIn({'V4:A','V4Meter:B'},g)

    def test_original_reference_and_resolution_are_distinct_gates(self):
        rows=[];q={};bands=[[.04826,.05334]]*2;limit={'flow_gate_max_kg_s':5e-5}
        b={'acceptance':{'ref_difference_limits':limit}}
        for arm in ARM_NAMES:
            for step in STEPS:
                t=np.arange(round(10/step)+1)*step
                rate=np.full_like(t,.0500);q[arm,step]=rate
                rows.append(dict(arm=arm,grid_s=step,checks={'logic':{'nested':True}},settled_flow=score_flow(t,rate,bands),
                                 ref_difference={'flow_gate_max_kg_s':2e-5}))
        self.assertTrue(decide(b,rows,q)['switch_fixture_scope_pass'])
        rows[0]['ref_difference']['flow_gate_max_kg_s']=.00006
        rejected=decide(b,rows,q)
        self.assertFalse(rejected['reference_reacquisition_pass'])
        self.assertTrue(rejected['split_has_guarded_numerical_flow_margin'])
        self.assertFalse(rejected['switch_fixture_scope_pass'])
        rows[0]['ref_difference']['flow_gate_max_kg_s']=2e-5
        q['split38',.0005][2100]+=.002
        self.assertFalse(decide(b,rows,q)['switch_fixture_scope_pass'])

    def test_fixed_mass_init_preserves_u_at_new_algebraic_pressure(self):
        Ts=np.array([300.,320.,360.]);Ps=np.array([.4e6,.8e6,1.5e6])
        table=RegularGridInterpolator((Ts,Ps),4200*(Ts[:,None]-273.16)-.0002*Ps[None,:])
        u0=float(table((330.,.846e6)))
        actual=eos_initial_temperature(table,.846e6-25.,u0)
        self.assertNotEqual(actual,330.)
        self.assertAlmostEqual(float(table((actual,.846e6-25.))),u0,places=8)
        with self.assertRaises(ValueError):eos_initial_temperature(table,.8e6,-1e4)


if __name__=='__main__':
    unittest.main()
