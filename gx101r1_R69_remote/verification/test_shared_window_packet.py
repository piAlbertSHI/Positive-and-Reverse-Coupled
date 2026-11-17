"""Do not turn diagnostic transport or equation closure into a paper pass."""
import copy
import hashlib
from pathlib import Path
import unittest

from Review_HeatDriveECC_SharedWindowPacket import subset_checks


class SharedWindowTests(unittest.TestCase):
    def setUp(self):
        flow = dict(direction_pass=True, instantaneous_target_pass=True, RMS_target_pass=True)
        self.diagnostics = dict(settled_flow_original_thresholds=[
            dict(cycle=c, SMA=copy.deepcopy(flow), SE_stage2=copy.deepcopy(flow),
                 SE_stage4=copy.deepcopy(flow)) for c in (139, 140)],
            phase_bounds_pass=True, all_fluid_pressure_temperature_domains=[
                dict(within_actual_property_interpolation_domain=True) for _ in range(52)])
        self.balance = dict(source_component_identity_max_abs_W=1e-10,
            closed_fluid_port_mass_sum_max_abs_kg_s=1e-18, source_net_input_J=3.,
            endpoint_energy_change_J=2.)
        self.bridge = dict(force_and_displacement_checks_pass=True,
            native_constitutive_heat_BE_J=2., solid_mL_delta_phase_J=1.)

    def checks(self):
        return subset_checks(self.diagnostics, self.balance, self.bridge, True)

    def test_closed_equations_and_scope_checks_pass(self):
        self.assertTrue(all(self.checks().values()))

    def test_each_flow_gate_remains_mandatory(self):
        for name in ("SMA", "SE_stage2", "SE_stage4"):
            for flag in ("direction_pass", "instantaneous_target_pass", "RMS_target_pass"):
                self.diagnostics["settled_flow_original_thresholds"][0][name][flag] = False
                self.assertFalse(all(self.checks().values()))
                self.diagnostics["settled_flow_original_thresholds"][0][name][flag] = True

    def test_thermal_balance_counts_latent_heat_once(self):
        self.balance["endpoint_energy_change_J"] += .01
        self.assertFalse(self.checks()["modeled_thermal_latent_endpoint_equation"])

    def test_pressure_failure_is_not_excused_by_closed_energy(self):
        self.assertFalse(all(subset_checks(self.diagnostics, self.balance, self.bridge, False).values()))

    def test_force_domain_and_phase_failures_stop_transport(self):
        self.bridge["force_and_displacement_checks_pass"] = False
        self.assertFalse(all(self.checks().values()))
        self.bridge["force_and_displacement_checks_pass"] = True
        self.diagnostics["all_fluid_pressure_temperature_domains"][0]["within_actual_property_interpolation_domain"] = False
        self.assertFalse(all(self.checks().values()))
        self.diagnostics["all_fluid_pressure_temperature_domains"][0]["within_actual_property_interpolation_domain"] = True
        self.diagnostics["phase_bounds_pass"] = False
        self.assertFalse(all(self.checks().values()))

    def test_different_topology_is_not_silently_accepted(self):
        self.diagnostics["all_fluid_pressure_temperature_domains"].pop()
        with self.assertRaises(ValueError):
            self.checks()

    def test_collector_preserves_logging_and_only_replaces_its_own_checkpoint(self):
        source = (Path(__file__).parent/"Collect_HeatDriveECC_SharedEndpointWindow.m").read_text(encoding="utf-8")
        self.assertIn("for k=1:5", source)
        self.assertIn("setInitialState(current)", source)
        self.assertIn("latest_complete_operating_point.mat", source)
        self.assertIn("checkpoint_retirement_receipt.json", source)
        self.assertLess(source.index("HeatDriveECC_ObserverContext('register'"),
                        source.index("output=sim("))
        self.assertLess(source.index("assert(review.diagnostic_continuation_subset_pass"),
                        source.index("movefile(pending,latest,'f')"))
        self.assertNotIn("SimscapeLogDataHistory", source)
        self.assertNotIn(".loggedStates=", source)
        self.assertIn("'outer_solve_eligible',false", source)

    def test_saved_context_horizon_requires_bound_execution_not_an_assumption(self):
        source = (Path(__file__).parent/"Review_HeatDriveECC_SharedWindowPacket.py").read_text(encoding="utf-8")
        self.assertIn('execution["context_sha256"]', source)
        self.assertIn('execution["observation_sha256"]', source)
        self.assertIn('extension["past_command_prefix_preserved"]', source)
        self.assertIn('extension["physical_parameters_changed"]', source)

    def test_frozen_observer_is_unchanged_and_window_exporter_is_separate(self):
        root = Path(__file__).parent
        self.assertEqual(hashlib.sha256((root/"Capture_HeatDriveECC_StateInterfaceTrace.m").read_bytes()).hexdigest().upper(),
                         "382B004BBEAAAD287B3936E3DE86FD39B89EB26E08557042A0E47E5B7CEFAC6F")
        collector = (root/"Collect_HeatDriveECC_SharedEndpointWindow.m").read_text(encoding="utf-8")
        self.assertIn("Capture_HeatDriveECC_WindowInterfaceTrace", collector)
        self.assertNotIn("Capture_HeatDriveECC_StateInterfaceTrace(output", collector)


if __name__ == "__main__":
    unittest.main()
