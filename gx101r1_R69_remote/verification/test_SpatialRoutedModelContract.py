import unittest
from pathlib import Path

from verification.Audit_HeatDriveECC_SpatialRoutedModelContract import (
    required_block_names,
    required_workspace_variables,
)


class SpatialRoutedModelContractTests(unittest.TestCase):
    def test_required_contract_includes_all_63_solid_heatflow_outputs(self) -> None:
        values = required_workspace_variables()
        self.assertEqual(len(values), 73)
        self.assertEqual(sum("heatflow_W" in value for value in values), 63)

    def test_required_contract_keeps_route_specific_blocks(self) -> None:
        names = required_block_names()
        self.assertIn("SMA_SHEX_RoutedInventory", names)
        self.assertIn("SMA_HHEX_RoutedInventory", names)
        self.assertIn("SMA_Split38_SuctionHotLoss", names)
        self.assertNotIn("HotFluidBuffer", names)
        self.assertNotIn("SMAHotFluidBuffer", names)

    def test_continuation_contract_keeps_c200_and_escalation_boundaries_closed(self) -> None:
        contract = Path(__file__).with_name("spatial_routed_continuation_contract.json")
        import json
        value = json.loads(contract.read_text(encoding="utf-8"))
        self.assertFalse(value["initial_state_contract"]["c200_state_import_allowed"])
        self.assertFalse(value["controller_contract"]["controller_retuning_allowed"])
        self.assertFalse(value["authorization"]["outer_solve_allowed_before_periodic"])
        self.assertFalse(value["authorization"]["failed_segment_may_resume"])
        self.assertEqual(value["solver_contract"]["segment_cycles"], 20)
        self.assertEqual(len(value["prepared_model_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
