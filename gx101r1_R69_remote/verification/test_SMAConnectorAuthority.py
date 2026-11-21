import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Run_HeatDriveECC_SMAConnectorAuthority import GATE_START, STEPS, STOP, decide, loss_charts, right_tangent


class ConnectorAuthorityTest(unittest.TestCase):
    def test_passive_loss_matches_measured_reference_only_at_anchor(self):
        pipes = np.array([[0., 38000., 153000., 611000.], [0., 36000., 142000., 578000.]])
        head = np.array([172000., 163000.])
        linear, quadratic = loss_charts(pipes, head, np.array([0., .5, 1., 2.]))
        np.testing.assert_array_equal(linear[:, 2], head)
        np.testing.assert_array_equal(quadratic[:, 2], head)
        self.assertTrue(np.all(linear[:, 1] > quadratic[:, 1]))
        self.assertTrue(np.all(linear[:, 3] < quadratic[:, 3]))

    def test_reject_nonpassive_anchor(self):
        with self.assertRaisesRegex(ValueError, 'positive passive residual'):
            loss_charts(np.array([[0., 2., 8.]]), np.array([1.]), np.array([0., 1., 2.]))

    def test_tangent_is_not_endpoint_inventory_difference(self):
        x=np.array([0.,1.])
        table=RegularGridInterpolator((x,x),2*x[:,None]+3*x[None,:]+5*x[:,None]*x[None,:])
        T=np.array([.25,.75]);p=np.array([.1,.4]);dT,dp=np.diff(T),np.diff(p)
        tangent=right_tangent(table,T,p)
        np.testing.assert_allclose(tangent,(2+5*p[1:])*dT+(3+5*T[1:])*dp)
        np.testing.assert_allclose(tangent-np.diff(table((T,p))),5*dT*dp)

    def test_native_pressure_alias_is_exact_si(self):
        np.testing.assert_array_equal(convert([351425.], 'kg/(m*s^2)', 'Pa'), [351425.])
        with self.assertRaisesRegex(ValueError, 'Unsupported conversion'):
            convert([351425.], 'kg/(m*s^2)', 'J')

    def test_requires_more_than_raw_single_sample_margin(self):
        tables, flows = [], []
        for step in STEPS:
            t = np.arange(round(STOP/step)+1)*step
            rows = {}
            for split,name in ((False,'ColdRef'),(True,'ColdWideQ')):
                rows[name] = dict(phase='Cold',name=name,split=split,out_of_gate_samples=0,
                                  checks={'conservation': True},worst_signed_gate_margin_kg_s=.0002,
                                  native_flow_vs_frozen_C5_max_settled_kg_s=.0001)
            f = np.full_like(t,.05)
            if step != STEPS[0]:
                f[t>=GATE_START-1e-12] += .00012
            flows.append({'ColdRef': np.full_like(t,.05), 'ColdWideQ': f})
            tables.append(rows)
        self.assertFalse(decide(tables,flows)['conditional_flow_and_boundary_pass'])
        tables[0]['ColdWideQ']['worst_signed_gate_margin_kg_s'] = .0003
        tables[1]['ColdWideQ']['worst_signed_gate_margin_kg_s'] = .0003
        self.assertTrue(decide(tables,flows)['conditional_flow_and_boundary_pass'])
        tables[1]['ColdWideQ']['checks']['endpoint_inventory_closure'] = False
        finding = decide(tables,flows)
        self.assertTrue(finding['conditional_hydraulic_authority_pass'])
        self.assertFalse(finding['conditional_flow_and_boundary_pass'])
        tables[1]['ColdWideQ']['out_of_gate_samples'] = 1
        self.assertFalse(decide(tables,flows)['conditional_hydraulic_authority_pass'])


if __name__ == '__main__':
    unittest.main()
