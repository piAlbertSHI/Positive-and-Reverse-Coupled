import unittest

import numpy as np

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Prepare_HeatDriveECC_SECompliantBlows import AUDIT, charge, minimum_compliance
from Review_HeatDriveECC_SEPistonInstallation import density_at
from Review_HeatDriveECC_SECompliantBlows import interlocked_speed, predicted_cold_energies, scalar_with_elastic_units
from Run_HeatDriveECC_MechanicalMatrix import read


class NativeCompliantBlowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = read(AUDIT/'SE_compliant_blows_20261118/preregistered_plan.json')
        cls.rho = energy_tables(cls.plan['fluid_settings'])['rho']

    def stock(self, key):
        return np.asarray(self.plan[key])

    def test_design_capacity_brackets_static_pressure_on_each_side(self):
        p = self.stock('initial_pressure_Pa')
        t = self.stock('initial_temperature_K')
        v = self.stock('initial_fluid_volume_m3')
        m = self.stock('initial_mass_kg')
        c = self.stock('compliance_m3_Pa')
        low, high = self.plan['design_corridor_Pa']
        shift = self.plan['sizing_temperature_excursion_per_side_K']
        np.testing.assert_array_equal(
            minimum_compliance(self.rho,t,p,v,m,(low,high),shift),
            self.stock('minimum_compliance_m3_Pa')
        )
        for delta in (-shift,shift):
            self.assertTrue(np.all((v+c*(low-p))*density_at(self.rho,t+delta,low) < m))
            self.assertTrue(np.all((v+c*(high-p))*density_at(self.rho,t+delta,high) > m))

    def test_independent_start_coordinates_preserve_both_old_stocks(self):
        d = self.plan
        v = self.stock('initial_fluid_volume_m3')
        rho = density_at(self.rho,self.stock('initial_temperature_K'),self.stock('initial_pressure_Pa'))
        values = charge(self.stock('initial_mass_kg'),v,rho,d['piston_area_m2'],
                        d['cylinder_dead_volume_m3'],d['physical_maximum_stroke_m'],d['request_travel_m'])
        self.assertEqual(values,[row['charged_compliance_volume_m3'] for row in d['cases']])
        self.assertNotEqual(values[0],values[1])
        self.assertLess(d['request_sweep_m3'],d['geometric_full_sweep_m3'])
        self.assertFalse(d['long_chain_seed_eligible'])
        with self.assertRaises(ValueError):
            charge(self.stock('initial_mass_kg'),v,rho,1.,1.,1.,.25)

    def test_preloaded_elastic_energy_is_integral_of_absolute_pressure(self):
        for c in self.stock('compliance_m3_Pa'):
            p = np.array([850e3, 1000e3, 720e3, 850e3])
            change = np.diff(.5*c*p*p)
            np.testing.assert_allclose(change, .5*(p[1:]+p[:-1])*np.diff(c*p), atol=2e-15, rtol=0.)
            self.assertAlmostEqual(float(change.sum()),0.)

    def test_explicit_total_energy_targets_remove_inconsistent_defaults(self):
        init = read(AUDIT/'SE_compliant_blows_20261118/explicit_initialization_and_interlock_v1.json')
        np.testing.assert_array_equal(predicted_cold_energies(self.plan),init['initial_total_energy_J'])
        self.assertGreater(float(abs(predicted_cold_energies(self.plan)-[8000.,18000.]).min()),200.)
        self.assertFalse(init['full_cycle_gate_released'])

    def test_independent_gate_rejects_even_one_unavailable_native_valve(self):
        requests = np.array([1.,1.,1.,1.,-1.,-1.,-1.])
        openings = np.array([[1,1,1,0,0,0],[1,1,.98,0,0,0],[1,1,1,.002,0,0],[0,0,0,0,0,0],
                             [0,0,0,1,1,1],[0,0,0,1,.98,1],[1,1,1,0,0,0]])
        np.testing.assert_equal(interlocked_speed(requests,openings,.999,.001),[1.,0.,0.,0.,-1.,0.,0.])

    def test_native_elastic_energy_units_are_parsed_without_pressure_work_relabeling(self):
        np.testing.assert_allclose(scalar_with_elastic_units(np.array([3e-11]),'bar^2*m^4*s^2/kg','J'),[.3])
        with self.assertRaises(ValueError):
            scalar_with_elastic_units(np.array([3e-11]),'bar^2*m^4*s^2/kg','W')


if __name__=='__main__':
    unittest.main()
