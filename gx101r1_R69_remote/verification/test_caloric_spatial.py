import copy
import os
from pathlib import Path
import unittest

import numpy as np

from HeatDriveECC_CaloricCycleObservation import CycleObserver, Trace, metric_integrals
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric, ReservoirProgram
from Reference_HeatDriveECC_ConservativeTransport import advective_faces
from Run_HeatDriveECC_CaloricSpatialStudy import (C101, PLAN, PythonEvaluator, cold_face_residual,
    manufactured_state, require_budgets, rhs_errors, signed_mass_error, spatial_contract, verify_arm_history)
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read
from Run_HeatDriveECC_ProgrammedCycle import independently_initialized, programmed_cycle


class SpatialCaloricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = read(C101/'ambient_Tc_contract.json')
        cls.plan = read(PLAN)
        cls.tc = cls.plan['fixed_Tc_K']

    def model(self, n, order):
        return reconstruct(spatial_contract(self.base, n, order, self.tc))

    def test_refine_keeps_extensive_inventory_geometry_and_total_gate(self):
        frozen = copy.deepcopy(self.base)
        control = self.model(21, 1)
        for n in (21, 42, 84):
            m = self.model(n, 2); c = m.c
            self.assertEqual(m.size, 6*n+24)
            self.assertEqual(len(c['native_storage_mapping']), 4*n+13)
            for key in ('geometry', 'materials', 'kinetics', 'solid_mass_kg', 'mass_flow_kg_s',
                        'water_chambers', 'buffer_initial_masses_kg', 'bus_capacity_J_K', 'stage_durations_s'):
                self.assertEqual(c[key], frozen[key])
            for group, material in (('bed_a', 'SMA'), ('bed_r', 'SE')):
                self.assertEqual(m.masses[group]*n, control.masses[group]*21)
                self.assertEqual(m.capacities[material]*n, control.capacities[material]*21)
                self.assertEqual(c['active_thermal_gate_G_W_K'][material]*n, frozen['active_thermal_gate_G_W_K'][material]*21)
            self.assertEqual(m.unpack(m.initial_state())['bus_T'][2], self.tc)
        self.assertEqual(frozen, self.base)

    def test_remesh_rejects_an_unregistered_grid_or_nonuniform_initial_field(self):
        with self.assertRaises(ValueError): self.model(63, 2)
        bad = copy.deepcopy(self.base); bad['initial']['phase_a'][2] = .5
        with self.assertRaisesRegex(ValueError, 'uniform'): spatial_contract(bad, 42, 2, self.tc)

    def test_zero_cycle_does_not_accept_history_or_changed_physical_state(self):
        m = self.model(42, 1); p = ReservoirProgram(0., 10., self.tc, self.tc, m.bus_capacity[2])
        state = independently_initialized(m); state['accepted_steps'] = 1
        with self.assertRaises(ValueError): programmed_cycle(m, None, p, state, 3638.)
        state = independently_initialized(m); state['state'][0] += .1
        with self.assertRaises(AssertionError): programmed_cycle(m, None, p, state, 3638.)

    def test_MC_metric_uses_actual_boundary_face_and_closed_cold_CV(self):
        m = self.model(42, 2); y = manufactured_state(m)
        c, s, p = m.c, m.slices, m.unpack(y)
        observer = CycleObserver(m, 0.); a = np.zeros((2, 4, len(observer.columns)))
        a[:, 0] = y[observer.columns]
        tr = Trace(np.array([0., .5, 1.]), a, np.array([2, 4]))
        flow, inlet = c['mass_flow_kg_s']['SE'], p['buffer_h'][1]
        actual = advective_faces(p['h']['bed_r'], flow, inlet, inlet, order=2, limiter='MC')[-1]
        self.assertNotAlmostEqual(actual, flow*p['h']['bed_r'][-1], places=5)
        out = p['h']['chex'][0]; f = m.fluids['SE']
        for gauss in (3, 5):
            acc = metric_integrals(m, tr, 3638., gauss)
            self.assertAlmostEqual(acc[2], .5*flow*3638.*(f.temperature(out)-f.temperature(actual/flow)), places=9)
            self.assertAlmostEqual(acc[3], .5*(flow*out-actual), places=9)
        for stage in (1, 2, 3, 4):
            self.assertAlmostEqual(cold_face_residual(m, y, m.evaluate(y, stage)[0], stage), 0., places=9)

    def test_individual_buffer_integral_detects_opposite_errors_in_mass(self):
        m = self.model(84, 2); y = m.initial_state(); s = m.slices['buffer_mass_change']
        expected = np.tile(y, (3, 1)); expected[1, s] = .5*m.c['mass_flow_kg_s']['SE']*np.array([1., -1.])
        data = dict(time_s=np.array([0., 4., 10.]), diagnostic_coordinates_NOT_OP=expected)
        self.assertEqual(signed_mass_error(m, data, 0., y), 0.)
        expected[1, s] += [2e-15, -2e-15]
        self.assertGreater(signed_mass_error(m, data, 0., y), 1e-15)

    def test_recovery_requires_complete_unbroken_original_journal(self):
        rows = [dict(cycle=i, time_s=10.*i, actual_start_time_s=10.*(i-1),
            all_stage_state_and_low_parts_continuous=True, actual_signed_buffer_mass_max_error_kg=0.,
            independent_saved_budget={'saved_phase_bounds_pass': True}) for i in (1, 2, 3)]
        verify_arm_history(rows, 3, 10.)
        with self.assertRaises(ValueError): verify_arm_history(rows[:2], 3, 10.)
        rows[1]['time_s'] = 21.
        with self.assertRaises(ValueError): verify_arm_history(rows, 3, 10.)
        rows[1]['time_s'] = 20.; rows[1]['independent_saved_budget']['saved_phase_bounds_pass'] = False
        with self.assertRaises(ValueError): verify_arm_history(rows, 3, 10.)

    @unittest.skipUnless('SE21_CALORIC_TEST_DLL' in os.environ, 'requires the built spatial x64 evaluator')
    def test_registered_compiled_grids_match_independent_gradients_and_reversals(self):
        for label, n, order in self.plan['arms']:
            with self.subTest(arm=label):
                m = self.model(n, order); y = manufactured_state(m)
                ref = PythonEvaluator(m); native = CompiledCaloric(m, Path(os.environ['SE21_CALORIC_TEST_DLL']))
                for stage in (1, 2, 3, 4):
                    d = native.evaluate(y, stage, 0.)
                    errors = rhs_errors(m, ref.evaluate(y, stage, 0.), d)
                    errors['cold_face_CV_W'] = abs(cold_face_residual(m, y, d, stage))
                    require_budgets(errors, self.plan['qualification'])


if __name__ == '__main__':
    unittest.main()
