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


if __name__ == "__main__":
    unittest.main()
