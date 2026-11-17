"""Mechanical KKT, work/storage and cold-coordinate tests before coupled trials."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CaloricCoupling import compatibility
from Reference_HeatDriveECC_TensileCaloric import (
    ablation_contract, mechanical_state, reconstruct_ablation, FORCE_MODES, ENERGY_MODES)
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_CaloricCycle import simulate
from Run_HeatDriveECC_MechanicalMatrix import checked_baseline, observe_profiles, prepare, write, completed_arm
from Review_HeatDriveECC_MechanicalMatrix import packet, endpoint, ORDER


class TensileCaloricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).resolve().parents[1]
        path = cls.root/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
        if sha256(path) != 'CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3':
            raise ValueError('Changed physical test fixture')
        cls.c = json.loads(path.read_text(encoding='utf-8-sig'))
        cls.base = reconstruct(cls.c)

    def model(self, force='unilateral_tension', energy='sensible_plus_recoverable_elastic'):
        return reconstruct_ablation(ablation_contract(self.c, force, energy))

    def varied_state(self, model, xa=.25, xr=.4):
        y = model.initial_state()
        y[model.slices['phase_a']] = np.linspace(xa-.1, xa+.1, model.n)
        y[model.slices['phase_r']] = np.linspace(xr-.1, xr+.1, model.n)
        m = model.mechanics(y[model.slices['phase_a']], y[model.slices['phase_r']])
        for material, key, temperatures, elastic in (
                ('SMA', 'solid_a', np.linspace(320, 360, model.n), 'elastic_a_J'),
                ('SE', 'solid_r', np.linspace(290, 325, model.n), 'elastic_r_J')):
            y[model.slices[key]] = model.capacities[material]*(temperatures-303.15)
            if model.elastic_storage:
                y[model.slices[key]] += m[elastic]
        return y

    def test_engaged_force_strain_and_full_work_equal_frozen_compatibility(self):
        xa, xr = np.linspace(.1, .4, 21), np.linspace(.2, .8, 21)
        rates = (np.linspace(-.7, -.1, 21), np.linspace(.1, .8, 21))
        old = compatibility(xa, xr, self.c['geometry'], self.c['materials'], rates)
        new = mechanical_state(xa, xr, self.c['geometry'], self.c['materials'], 'unilateral_tension', rates)
        self.assertGreater(new['free_displacement_gap_m'], 0)
        for key in old:
            np.testing.assert_array_equal(old[key], new[key])

    def test_slack_is_a_geometric_interval_not_an_arbitrary_stroke(self):
        m = self.model().mechanics(np.full(21, .99), np.full(21, .9), (np.ones(21), -np.ones(21)))
        self.assertEqual(m['sigma_a_Pa'], 0); self.assertEqual(m['sigma_r_Pa'], 0)
        self.assertFalse(m['beam_position_is_unique'])
        lo, hi = m['beam_position_interval_m']
        self.assertGreater(hi, lo)
        self.assertEqual(m['slack_total_m'], hi-lo)
        self.assertLess(m['displacement_residual_m'], 0)  # Material strains need not match while slack.
        self.assertEqual(m['geometric_constraint_residual_m'], 0)
        self.assertEqual(m['force_slack_product_N_m'], 0)
        for key in ('mechanical_a_W', 'mechanical_r_W', 'elastic_a_rate_W', 'elastic_r_rate_W'):
            np.testing.assert_array_equal(m[key], 0)

    def test_contact_one_sided_tangent_without_epsilon_or_clipping(self):
        model = self.model(); xa, xr = np.ones(21), np.zeros(21)
        loading = model.mechanics(xa, xr, (-np.ones(21), np.zeros(21)))
        opening = model.mechanics(xa, xr, (np.ones(21), np.zeros(21)))
        self.assertGreater(loading['sigma_r_rate_Pa_s'], 0)
        self.assertEqual(opening['sigma_r_rate_Pa_s'], 0)
        self.assertEqual(loading['sigma_r_Pa'], 0)
        np.testing.assert_array_equal(loading['mechanical_a_W'], 0)

    def test_energy_rate_matches_virtual_work_for_signed_and_tensile(self):
        rng = np.random.default_rng(512)
        for mode in FORCE_MODES:
            for _ in range(40):
                xa, xr = rng.uniform(.1, .9, (2, 21)); ra, rr = rng.uniform(-1, 1, (2, 21))
                m = mechanical_state(xa, xr, self.c['geometry'], self.c['materials'], mode, (ra, rr))
                a, r, g = self.c['materials']['SMA'], self.c['materials']['SE'], self.c['geometry']
                expected = -(m['sigma_a_Pa']*a['epsilon_T']*g['S_a_m2']*g['L_a_m']*ra.mean()
                    +m['sigma_r_Pa']*r['epsilon_T']*g['S_r_m2']*g['L_r_m']*rr.mean())
                self.assertLess(abs(m['elastic_a_rate_W'].sum()+m['elastic_r_rate_W'].sum()-expected), 2e-12)
                self.assertLess(abs(m['mechanical_a_W'].sum()+m['mechanical_r_W'].sum()), 2e-12)
                self.assertLess(abs(m['force_residual_N']), 1e-8)

    def test_elastic_derivative_is_independently_finite_differenced(self):
        xa, xr, ra, rr = np.full(21, .2), np.full(21, .3), np.full(21, -.2), np.full(21, .1)
        for mode in FORCE_MODES:
            def energy(t):
                m = mechanical_state(xa+t*ra, xr+t*rr, self.c['geometry'], self.c['materials'], mode)
                return m['elastic_a_J'].sum()+m['elastic_r_J'].sum()
            m = mechanical_state(xa, xr, self.c['geometry'], self.c['materials'], mode, (ra, rr))
            rate = m['elastic_a_rate_W'].sum()+m['elastic_r_rate_W'].sum()
            self.assertAlmostEqual((energy(1e-5)-energy(-1e-5))/2e-5, rate, places=8)

    def test_elastic_and_force_are_continuous_at_unilateral_contact(self):
        model = self.model(); zero = model.mechanics(np.ones(21), np.zeros(21))
        self.assertEqual(zero['elastic_a_J'].sum()+zero['elastic_r_J'].sum(), 0)
        for epsilon in (1e-6, 1e-8, 1e-10):
            engaged = model.mechanics(np.full(21, 1-epsilon), np.zeros(21))
            slack = model.mechanics(np.ones(21), np.full(21, epsilon))
            self.assertLess(engaged['elastic_a_J'].sum()+engaged['elastic_r_J'].sum(), 4000*epsilon**2)
            self.assertEqual(slack['sigma_r_Pa'], 0)

    def test_all_97_physical_initial_temperatures_and_150_coordinates_preserved(self):
        y = self.base.initial_state(); p = self.base.unpack(y)
        for force in FORCE_MODES:
            for energy in ENERGY_MODES:
                model = self.model(force, energy); initial = model.initial_state()
                np.testing.assert_array_equal(initial, y)
                actual = model.unpack(initial)
                for key in ('Ta', 'Tr', 'water_chamber_T', 'bus_T', 'buffer_T', 'xa', 'xr'):
                    np.testing.assert_array_equal(actual[key], p[key])
                for key in p['T']:
                    np.testing.assert_array_equal(actual['T'][key], p['T'][key])

    def test_control_rhs_bit_identical_to_unchanged_fixed_cold_reference(self):
        model = self.model('bilateral_signed', 'sensible_only'); y = self.varied_state(model)
        for stage in (1, 2, 3, 4):
            np.testing.assert_array_equal(model.evaluate(y, stage)[0], self.base.evaluate(y, stage)[0])

    def test_elastic_coordinates_decode_temperature_without_double_counting(self):
        model = self.model(); y = self.varied_state(model); p = model.unpack(y)
        np.testing.assert_allclose(p['Ta'], np.linspace(320, 360, 21), rtol=0, atol=6e-14)
        np.testing.assert_allclose(p['Tr'], np.linspace(290, 325, 21), rtol=0, atol=6e-14)
        self.assertAlmostEqual(model.inventory_energy(y), model.independent_inventory(y), places=9)
        m = model.mechanics(p['xa'], p['xr'])
        self.assertGreater(m['elastic_a_J'].sum()+m['elastic_r_J'].sum(), 0)

    def test_each_arm_has_linear_first_law_with_independent_physical_inventory(self):
        for force in FORCE_MODES:
            for energy in ENERGY_MODES:
                model = self.model(force, energy)
                for xa, xr in ((.25, .4), (.89, .85)):
                    y = self.varied_state(model, xa, xr); initial = model.initial_state()
                    self.assertAlmostEqual(model.inventory_energy(y), model.independent_inventory(y), places=9)
                    for stage in (1, 2, 3, 4):
                        d = model.evaluate(y, stage)[0]
                        rate = model.inventory_energy(d)  # Inventory is linear in stored coordinates.
                        external = d[model.slices['ledgers']][:3].sum()+float(d[model.slices['cold_reservoir_heat']][0])
                        self.assertLess(abs(rate-external), 1e-8)
                        np.testing.assert_array_equal(model.initial_state(), initial)

    def test_changed_epoch_rejects_implicit_or_nested_flags_and_non_cold_phases(self):
        for force, energy in (('clipped', ENERGY_MODES[0]), (FORCE_MODES[0], 'hidden_energy')):
            with self.assertRaises(ValueError): ablation_contract(self.c, force, energy)
        c = ablation_contract(self.c, *[FORCE_MODES[1], ENERGY_MODES[1]])
        with self.assertRaises(ValueError): ablation_contract(c, FORCE_MODES[0], ENERGY_MODES[0])
        c['initial']['phase_a'][0] = .9
        with self.assertRaises(ValueError): reconstruct_ablation(c).initial_state()

    def test_short_cold_integration_preserves_numerical_budgets_without_state_resets(self):
        c = copy.deepcopy(self.c); c['stage_durations_s'] = [.01]*4
        model = reconstruct_ablation(ablation_contract(c, FORCE_MODES[1], ENERGY_MODES[1]))
        profiles, result = simulate(model, 2, .001)
        self.assertEqual(result['cycles'], 2)
        self.assertLess(result['maximum_online_numerical_residuals']['net_energy_residual_J'], 1e-8)
        self.assertTrue(all(v['state_bitwise_unchanged'] for v in result['stage_transitions']))
        for y in profiles['diagnostic_coordinates_NOT_OP']:
            self.assertLess(abs(model.inventory_energy(y)-model.independent_inventory(y)), 1e-8)

    def test_frozen_C92_core_sources_remain_exactly_unchanged(self):
        record = json.loads((self.root/'outputs_storage_audit/caloric_restart_steady_20261117/round_storage_closeout/se21_fixed_cold_caloric_steady_fromC51_20261117_r2/continuation_execution.json').read_text(encoding='utf-8'))
        for name in ('HeatDriveECC_CaloricCheckpoint.py', 'Run_HeatDriveECC_CaloricCycle.py',
                'Run_HeatDriveECC_CurrentCaloric.py', 'Reference_HeatDriveECC_CompensatedBS3.py',
                'Reference_HeatDriveECC_CaloricCoupling.py', 'Reference_HeatDriveECC_CurrentCaloric.py',
                'Reference_HeatDriveECC_FixedColdCaloric.py', 'Reference_HeatDriveECC_ConservativeTransport.py'):
            self.assertEqual(sha256(Path(__file__).with_name(name)), record['source_sha256'][name])

    def test_frozen_C2_is_read_and_reviewed_without_another_baseline_run(self):
        model = self.model('bilateral_signed', 'sensible_only')
        record, raw = checked_baseline(Path('<local-path>'), self.c)
        review = observe_profiles(model, raw, record)
        self.assertTrue(review['cold_structural_scope_pass'])
        self.assertEqual(review['diagnostic_window_cycles'], [1, 2])
        self.assertFalse(review['long_chain_seed_qualified'])
        self.assertFalse(review['Table4_reproduction_claim'])
        self.assertEqual(json.loads(json.dumps(review, allow_nan=False)), review)
        self.assertTrue(all(type(v) is bool for v in review['cold_structural_scope_checks'].values()))

    def test_arm_contract_changes_only_the_two_explicit_structural_flags(self):
        old = copy.deepcopy(self.c)
        for force in FORCE_MODES:
            for energy in ENERGY_MODES:
                c = ablation_contract(self.c, force, energy)
                mode = c.pop('mechanical_ablation')
                self.assertEqual(c, old)
                self.assertEqual(mode['force_mode'], force); self.assertEqual(mode['solid_energy'], energy)
        self.assertEqual(self.c, old)

    def test_existing_epoch_and_metadata_can_never_be_overwritten_or_relaunched(self):
        with tempfile.TemporaryDirectory(prefix='se21_tensile_unit_') as folder:
            existing = Path(folder)
            with self.assertRaises(FileExistsError): prepare(Path('unused'), Path('unused'), existing)
            marker = existing/'MATRIX_EXECUTION_STARTED.json'
            write(marker, dict(started=True))
            with self.assertRaises(FileExistsError): write(marker, dict(started=False))
            self.assertTrue(json.loads(marker.read_text())['started'])

    def test_unsupported_json_value_never_creates_an_empty_evidence_file(self):
        with tempfile.TemporaryDirectory(prefix='se21_tensile_unit_') as folder:
            path = Path(folder)/'invalid.json'
            with self.assertRaises(TypeError): write(path, dict(check=np.bool_(True)))
            self.assertFalse(path.exists())

    def test_completed_report_only_failure_is_read_back_without_physics_rerun(self):
        expected = ablation_contract(self.c, 'bilateral_signed', 'sensible_plus_recoverable_elastic')
        evidence, review = completed_arm(Path('<local-path>'), expected)
        self.assertTrue(review['cold_structural_scope_pass'])
        self.assertFalse(evidence['new_computation'])
        self.assertEqual(evidence['raw_sha256'], 'F8BE1A2DD7ECB9D3D748F88B5EF8F81BE2A155996FBC0092176E4D463719E7B2')
        self.assertEqual(json.loads(json.dumps(review, allow_nan=False)), review)
        changed = copy.deepcopy(expected); changed['geometry']['L_r_m'] *= 1.01
        with self.assertRaises(ValueError): completed_arm(Path(evidence['root']), changed)

    def test_saved_unloading_evidence_is_passive_and_does_not_make_a_new_gate(self):
        matrix = json.loads(Path('<local-path>').read_text())
        model, profiles, _ = packet(ORDER[0], matrix['arms'][ORDER[0]])
        before = profiles['diagnostic_coordinates_NOT_OP'].copy()
        observed, p, drive = endpoint(model, profiles)
        np.testing.assert_array_equal(profiles['diagnostic_coordinates_NOT_OP'], before)
        self.assertEqual(observed['zero_based_SE_cell'], int(np.argmax(p['xr'])))
        self.assertAlmostEqual(observed['unloading_drive_MPa'], drive[np.argmax(p['xr'])]/1e6)
        self.assertTrue(observed['no_universal_phase_completion_gate_introduced'])
        self.assertNotIn('pass', observed)

    def test_conditional_heat_demand_uses_same_declared_latent_and_cp_law(self):
        matrix = json.loads(Path('<local-path>').read_text())
        model, profiles, _ = packet(ORDER[2], matrix['arms'][ORDER[2]])
        observed, p, _ = endpoint(model, profiles); j = observed['zero_based_SE_cell']
        material = model.c['materials']['SE']; mass = model.c['solid_mass_kg']['SE']/model.n
        self.assertEqual(observed['SE_stress_MPa'], 0)
        expected = mass*(material['cp_J_per_kgK']*(material['T_As_K']-p['Tr'][j])
            +material['Delta_h_J_per_kg']*p['xr'][j])
        self.assertEqual(observed['conditional_heat_to_xM0_at_declared_surface_intercept_J'], expected)


if __name__ == '__main__': unittest.main()
