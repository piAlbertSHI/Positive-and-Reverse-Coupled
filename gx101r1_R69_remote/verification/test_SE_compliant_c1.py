import unittest

import numpy as np

from Analyze_HeatDriveECC_SEPistonCapacityC1 import displaced_mass_terms, kinematic_cap, sample_distance
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Prepare_HeatDriveECC_SECompliantBlows import AUDIT
from Review_HeatDriveECC_SECompliantCycle import PISTON, liquid_cutover, separated_budget
from Run_HeatDriveECC_MechanicalMatrix import read
from Screen_HeatDriveECC_SECrossCompliance import necessary_lower_boundary_residual


class SECompliantC1Tests(unittest.TestCase):
    def test_real_cutover_does_not_electrically_merge_the_two_fluid_stocks(self):
        old=[['cold:A','tee1:A'],['S2:A','v1:A'],['S2:B','tee1:C'],
             ['hot:A','tee2:A'],['S4:A','v4:A'],['S4:B','tee2:C']]
        p={'old_wire_plan':[
            {'new_piston_port':'A','old_storage_port':'cold:A','old_ideal_pressure_source':'S2',
             'storage_wire_survivors':['tee1:A'],
             'inlet_and_junction_wires_to_join_if_pressure_source_removed':['v1:A','tee1:C']},
            {'new_piston_port':'B','old_storage_port':'hot:A','old_ideal_pressure_source':'S4',
             'storage_wire_survivors':['tee2:A'],
             'inlet_and_junction_wires_to_join_if_pressure_source_removed':['v4:A','tee2:C']}]}
        self.assertEqual(liquid_cutover(old,p),set(map(frozenset,
             [[PISTON+':A','tee1:A'],[PISTON+':B','tee2:A'],
              ['v1:A','tee1:C'],['v4:A','tee2:C']])))
        with self.assertRaises(ValueError):
            liquid_cutover(old[:-3]+[['hot:A','tee2:A','S4:A','v4:A'],old[-1]],p)

    def test_hydraulic_work_is_not_added_to_an_unpowered_native_thermal_source(self):
        b={'source_terms':[{'role':'external_fixed_temperature','BE_net_input_J':5.},
                           {'role':'external_controlled_load','BE_net_input_J':4.},
                           {'role':'native_pressure_source_thermal_input','BE_net_input_J':0.},
                           {'role':'constitutive_interior','BE_net_input_J':2.}],
           'endpoint_energy_change_J':12.}
        constit={'native_constitutive_heat_BE_J':2.,'solid_mL_delta_phase_J':2.}
        r=separated_budget(b,constit,[{'hydraulic_work_signed_J':123.}],1.)
        self.assertEqual(r['conserved_expanded_thermal_endpoint_residual_J'],0.)
        self.assertEqual(r['actual_SE_shaft_signed_work_J'],1.)

    def test_timing_envelope_is_optimistic_and_rejects_a_closed_settled_sample(self):
        np.testing.assert_equal(sample_distance(np.arange(9),[0,2,8]),[0,1,0,1,2,3,2,1,0])
        opened=np.ones(1501,dtype=bool)
        opened[:100]=False
        core=np.zeros_like(opened);core[301:1351]=True
        v=.030431640815122764
        baseline=kinematic_cap(opened,core,.001,v,v/.1,.15,.05)
        self.assertLess(baseline,.045934)
        self.assertGreater(baseline,1.28*v)
        self.assertGreater(kinematic_cap(opened,core,.001,v,.5,.15,.05),baseline)
        opened[500]=False
        with self.assertRaises(ValueError):
            kinematic_cap(opened,core,.001,v,v/.1,.15,.05)

    def test_expanding_elastic_volume_absorbs_some_true_displaced_mass(self):
        rho=np.array([1.,1.1,1.3]);cylinder=np.array([2.,1.8,1.7]);elastic=np.array([.3,.35,.38])
        terms=displaced_mass_terms(rho,cylinder,elastic)
        self.assertTrue(np.all(terms[:,0]>0.) and np.all(terms[:,1:]<0.))
        np.testing.assert_allclose(terms.sum(axis=1),-np.diff(rho*(cylinder+elastic)),atol=1e-15,rtol=0.)

    def test_cross_link_cannot_remove_opposite_temperature_pressure_requirement(self):
        p=read(AUDIT/'SE_compliant_blows_20261118/preregistered_plan.json')
        c,v0,p0,m,t=(np.asarray(p[k]) for k in ('compliance_m3_Pa','initial_fluid_volume_m3',
                'initial_pressure_Pa','initial_mass_kg','initial_temperature_K'))
        lookup=energy_tables(p['fluid_settings'])['rho']
        for side in (0,1):
            d=np.full(2,5.);d[side]=-5.
            diagonal=np.diag(c)
            coupled=diagonal.copy()
            coupled[0,1]=coupled[1,0]=.773*np.sqrt(c.prod())
            def residual(matrix):
                return necessary_lower_boundary_residual(matrix,v0,p0,m,t+d,p['design_corridor_Pa'],lookup,side)[1]
            self.assertLess(residual(diagonal),0.)
            self.assertGreater(residual(coupled),2e-7)
        with self.assertRaises(ValueError):
            necessary_lower_boundary_residual(1e-12*np.array([[1.,2.],[2.,1.]]),v0,p0,m,t,
                                               p['design_corridor_Pa'],lookup,0)


if __name__=='__main__':
    unittest.main()
