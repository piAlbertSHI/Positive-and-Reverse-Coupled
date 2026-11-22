import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name('Run_HeatDriveECC_SpatialRoutedFullShort.m')


class SpatialRoutedFullShortTests(unittest.TestCase):
    def test_full_probe_is_short_fresh_and_state_free(self):
        text = SOURCE.read_text(encoding='utf-8')
        self.assertIn("'StopTime', '0.2'", text)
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
        self.assertIn("Private endpoint targets must match the selected source-model identity", text)
        self.assertNotIn("setInitialState", text)


if __name__ == '__main__':
    unittest.main()
