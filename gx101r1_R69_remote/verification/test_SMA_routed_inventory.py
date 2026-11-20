import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Prepare_HeatDriveECC_SMARoutedInventory import pressure_design, stock_restart_free_recipe
from Review_HeatDriveECC_SECompliantCycle import routed_initial_budget
from Review_HeatDriveECC_SMARoutedColdProbe import merged_route_heat
from Review_HeatDriveECC_SMARoutedCycle import prefix_parity


def water():
    T=np.array([273.,423.])
    p=np.array([450000.,1500000.])
    rho=1000-.7*(T[:,None]-273.)+5e-7*(p[None,:]-850000.)
    u=4200*(T[:,None]-273.)-1e-4*(p[None,:]-850000.)
    return {k:RegularGridInterpolator((T,p),v,bounds_error=True)
            for k,v in dict(rho=rho,u=u,cp=np.ones_like(u)*4200.).items()}


class SMARoutedInventoryTests(unittest.TestCase):
    def test_pressure_reference_offsets_and_limiting_empty_cavity(self):
        T=np.array([[393.,393.,393.,303.],[350.,352.,355.,303.],[318.,310.,380.,340.]])
        p=np.array([[850001.,850000.,850000.,850000.],[1050000.,850000.,1020000.,950000.],
                    [1020000.,850000.,1000000.,925000.]])
        V=np.array([1.6e-6,1.6e-6,96e-6,96e-6])
        r=pressure_design(water()['rho'],T,p,V,[450000.,1500000.],8.57e-13)
        self.assertGreater(r['rigid_three_stock_floor_even_if_B_empty_kg'],0.)
        self.assertGreater(r['positive_B_upper_limit']['excess_at_floor_kg'],0.)
        self.assertLess(r['positive_B_upper_limit']['excess_at_floor_kg'],
                        r['original_B_fixture']['excess_at_floor_kg'])
        self.assertLessEqual(r['witness_mass_residual_kg'],1e-15)
        a,b=r['fixed_cavity_compliance_m3_Pa'][2:]
        self.assertAlmostEqual(a/V[2],b/V[3],places=13)

    def test_joint_cold_ledger_has_fixed_separate_preload_not_heat(self):
        p=850000.;a=.001
        old=[dict(reference_temperature_K=T,initial_mass_kg=m,p_environment_Pa=p,
                  tank_area_m2=a,auxiliary_depth_m=.001,gravity_m_s2=9.81)
             for T,m in [(393.,.09),(303.,.095)]]
        prop=water();Tp=np.array([[393.,p],[303.,p]]);m=np.array([.09,.095])
        V=m/prop['rho'](Tp)
        total=float((m*prop['u'](Tp)+(p+m*9.81/(2*a))*V).sum())
        out,offset=stock_restart_free_recipe(old,.185,total,np.array([p,p]),prop)
        self.assertAlmostEqual(offset,0.,places=12)
        self.assertAlmostEqual(sum(y['mass0_kg'] for y in out),.185,places=15)
        self.assertAlmostEqual(sum(y['E0_J'] for y in out),total,places=10)
        for row in out:
            self.assertGreater(row['frozen_preload_datum_J'],0)
            self.assertAlmostEqual(row['liquid_U0_J']+row['auxiliary_U0_J']+row['frozen_preload_datum_J'],
                                   row['E0_J'],places=11)

    def test_joined_route_energy_counts_shared_enthalpy_once(self):
        stock={'Phi_A':np.array([0.,-5.,-8.]),'Phi_B':np.array([0.,3.,4.]),'Q_H':np.zeros(3)}
        tube={'Phi_A':-stock['Phi_A'],'Phi_B':np.array([0.,-9.,-10.]),'Q_H':np.array([0.,2.,7.])}
        r=merged_route_heat(np.array([0.,.5,1.5]),'shex',tube,stock)
        self.assertEqual(r['common_face_energy_rate_max_W'],0.)
        self.assertEqual(r['merged_external_enthalpy_J'],-9.)
        self.assertEqual(r['HEX_wall_to_liquid_J'],8.)
        self.assertEqual(r['merged_total_port_input_J'],-1.)
        self.assertEqual(r['HX_advective_plus_wall_J']+r['stock_advective_plus_wall_J'],-1.)

    def test_cold_budget_requires_both_routed_stocks_and_all_temperatures(self):
        design={'initialization_admission':{'temperature_budget_K':1e-4,'common_mass_budget_kg':1e-8,
            'common_expanded_energy_budget_J':.08,'authorizes_long_chain_seed':False}}
        route=dict(schema='ecc_sma_routed_inventory_cold_prefix_v1',routes=[{'block_path':i} for i in 'AB'],
                   actual_common_mass0_kg=.185,actual_common_E0_J=50000.)
        stocks={'A':{'M':[.09],'U':[45000.]},'B':{'M':[.095],'U':[5000.]}}
        T=[dict(unit='K',path=str(i),abs_error=0.) for i in range(98)]
        self.assertTrue(routed_initial_budget(T,design,route,stocks)['pass_'])
        with self.assertRaises(ValueError):
            routed_initial_budget(T[:-1],design,route,stocks)
        with self.assertRaises(ValueError):
            routed_initial_budget(T,design,route,{'A':stocks['A']})
        stocks['B']['U']=[5001.]
        self.assertFalse(routed_initial_budget(T,design,route,stocks)['pass_'])

    def test_terminal_trace_difference_is_recorded_separately(self):
        k=('path','p_I')
        t=np.arange(501)*.001
        a=dict(unit='Pa',time_s=t,values=np.full((501,1),8.5e5))
        b=dict(unit='Pa',time_s=np.arange(10001)*.001,values=np.full((10001,1),8.5e5))
        self.assertTrue(prefix_parity({k:a},{k:b})['bitwise_entire_prefix'])
        b['values'][500,0]+=.5
        r=prefix_parity({k:a},{k:b})
        self.assertFalse(r['bitwise_entire_prefix'])
        self.assertEqual((r['exact_before_terminal'],r['exact_at_terminal']),(1,0))
        self.assertEqual(r['differences'][0]['max_abs_at_terminal'],.5)

    def test_full_prefix_requires_bitwise_equality_including_zero_sign(self):
        k=('phase','x')
        first=dict(unit='1',time_s=np.array([0.,.001,.002]),values=np.array([[0.],[.1],[.5]]))
        full=dict(unit='1',time_s=np.array([0.,.001,.002,.003,.004]),
                  values=np.array([[-0.],[.1],[.5],[.3],[.1]]))
        r=prefix_parity({k:first},{k:full},ticks=2)
        self.assertEqual(r['samples'],3)
        self.assertFalse(r['bitwise_entire_prefix'])
        self.assertEqual(r['exact_at_terminal'],1)
        self.assertEqual(r['differences'][0]['max_abs_before_terminal'],0.)
