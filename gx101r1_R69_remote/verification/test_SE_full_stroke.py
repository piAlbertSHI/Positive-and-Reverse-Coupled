import unittest

import numpy as np

from Screen_HeatDriveECC_SEFullStroke import (
    Exchange, cone_solve, conductance_shape, mixed_flow, phase_valves, screen_limits,
)


class SEFullStrokeTests(unittest.TestCase):
    def test_open_and_close_inside_each_phase_and_never_overlap(self):
        t=np.arange(10001)*.001
        valves,_=phase_valves(t)
        self.assertTrue(np.array_equal(valves[:,0],valves[:,2]))
        self.assertTrue(np.array_equal(valves[:,3],valves[:,5]))
        self.assertTrue(np.all(valves[:,0]*valves[:,3]==0.))
        self.assertAlmostEqual(valves[3520,0],1.,places=12)
        self.assertAlmostEqual(valves[8520,3],1.,places=12)
        self.assertEqual(valves[5000,0],0.)
        self.assertEqual(valves[10000,3],0.)
        self.assertAlmostEqual(valves[3510,0],.5,places=12)
        with self.assertRaises(ValueError):
            phase_valves(t,0.)

    def test_exact_pair_tangent_solves_both_mass_rows(self):
        D=np.array([1.8e-11,2.3e-11]);g=3.3e-11
        ra=np.array([4e-9,-3e-8]);rb=np.array([6e-8,8e-9])
        p_a,p_b=Exchange.solve_pair(D,g,ra,rb)
        np.testing.assert_allclose(D[0]*p_a+g*(p_a-p_b),ra,atol=1e-23,rtol=1e-14)
        np.testing.assert_allclose(D[1]*p_b-g*(p_a-p_b),rb,atol=1e-23,rtol=1e-14)

    def test_route_pressure_gradient_matches_finite_difference_and_passive_sign(self):
        p=np.array([-350e3,-20e3,0.,20e3,350e3]);h=.05
        for exponent in (.5,1.):
            q,d=conductance_shape(p,exponent)
            a=conductance_shape(p+h,exponent)[0];b=conductance_shape(p-h,exponent)[0]
            np.testing.assert_allclose((a-b)/(2*h),d,rtol=1e-8,atol=1e-10)
            self.assertTrue(np.all(d>0.) and np.all(p*q>=0.))

    def test_qr_cone_enforces_full_sample_norm(self):
        # x+y=1, maximizing x under norm([x-y, x-y, x-y]) <= sqrt(3)/3.
        x,r=cone_solve(np.array([-1.,0.]),(np.array([[1.,1.]]),[1.]),
            (np.empty((0,2)),[]),[(np.tile([1.,-1.],(3,1)),np.zeros(3),np.sqrt(3)/3)],[(0.,1.),(0.,1.)])
        self.assertEqual(r['cone_status'],'Solved')
        np.testing.assert_allclose(x,[2/3,1/3],atol=5e-8,rtol=0.)

    def test_mixed_loss_reconstructs_pressure_and_correct_derivative(self):
        R=7e7;K=4e9;head=np.array([-210e3,0.,54e3]);eps=np.array([.04,.001,.04])
        q,d=mixed_flow(head,R,K)
        np.testing.assert_allclose(R*q+K*abs(q)*q,head,atol=1e-10,rtol=0.)
        np.testing.assert_allclose((mixed_flow(head+eps,R,K)[0]-mixed_flow(head-eps,R,K)[0])/(2*eps),d,rtol=1e-8)
        np.testing.assert_allclose(mixed_flow(head,R,0.)[0],head/R,atol=1e-15,rtol=0.)

    def test_screening_reserves_do_not_widen_the_native_gate(self):
        plan={'design_corridor_Pa':[.60e6,4e6]}
        self.assertEqual(screen_limits(plan,False),(.60e6,4e6,.15,.05))
        self.assertEqual(screen_limits(plan,True,78e3,.0442),(.678e6,3.922e6,.14,.0442))
        with self.assertRaises(ValueError):
            screen_limits(plan,True,-20e3,.03)
        with self.assertRaises(ValueError):
            screen_limits(plan,True,25e3,.051)


if __name__=='__main__':
    unittest.main()
