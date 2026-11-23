import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Run_HeatDriveECC_SpatialRoutedFullShort.m')


class SpatialRoutedFullShortTests(unittest.TestCase):
    def test_full_probe_is_short_fresh_and_state_free(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("stop_time_s = 0.2", text)
        self.assertIn("'simulation_calls', 0", text)
        self.assertIn("'source_model'", text)
        self.assertIn("selected_template", text)
        self.assertIn("cell_%d/p_I", text)
        self.assertIn("cell_%d/T_I", text)
        self.assertIn("spatial_cell_initial_targets", text)
        self.assertIn("apply_cell_initial_parameters", text)
        self.assertIn("'state_imported', false", text)
        self.assertIn("'operating_point_written', false", text)
        self.assertIn("addpath(fileparts(candidate_library), '-begin')", text)
        self.assertIn("Extract_HeatDriveECC_SpatialRoutedInternalLedger", text)
        self.assertIn("if result.physics_completed", text)
        self.assertIn("original_flow_gate_evaluated", text)
        self.assertIn("include_private_endpoint_targets", text)
        self.assertIn("route_cold_temperature", text)
        self.assertIn("private_endpoint_inventory_json", text)
        self.assertIn("ecc_sma_private_connector_MU_cold_targets_v1", text)
        self.assertIn("Only 0.2 s structural and 10 s seed-gate windows are supported", text)
        self.assertIn("local_solver_sample_time_override", text)
        self.assertIn("bounded 0.5 ms local diagnostic step", text)
        self.assertIn("mass_flow_sma_stage13_kgps", text)
        self.assertIn("exact_cell_mass_balance_residual_kg", text)
        self.assertIn("exact_cell_energy_balance_with_H_residual_J", text)
        self.assertIn("raw_cell_energy_balance_with_H_residual_J", text)
        self.assertIn("auxiliary_energy_change_included", text)
        self.assertIn("energy_quadrature_half_range_J", text)
        self.assertIn("mass_quadrature_half_range_kg", text)
        self.assertIn("energy_gate_basis", text)
        self.assertIn("strcmp(unit, 'kW')", text)
        self.assertIn("matrix_available = isfield(signals, matrix_names)", text)
        self.assertIn("ECC_Q_SMA_constitutive_W", text)
        self.assertIn("max_energy_residual_fraction", text)
        self.assertIn("solid_energy_gate", text)
        self.assertIn("hydraulic_power_diagnostic", text)
        self.assertIn("exact_ledger_gate", text)
        self.assertIn("workspace_matrix", text)
        self.assertIn("phase_gate", text)
        self.assertIn("inspect_sma_source_port", text)
        self.assertIn("energy_residual_max_abs_W", text)
        self.assertIn("Private endpoint targets must match the selected source-model identity", text)
        self.assertNotIn("setInitialState", text)


if __name__ == '__main__':
    unittest.main()
