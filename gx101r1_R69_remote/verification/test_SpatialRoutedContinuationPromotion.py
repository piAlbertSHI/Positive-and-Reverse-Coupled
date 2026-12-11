import json
import tempfile
import unittest
from pathlib import Path

from verification.Promote_HeatDriveECC_SpatialRoutedContinuationSeed import promote


class SpatialRoutedContinuationPromotionTests(unittest.TestCase):
    def test_live_seed_promotes_only_after_registered_gate_pass(self) -> None:
        execution = Path(r"<local-path>")
        contract = Path(__file__).with_name("spatial_routed_continuation_contract.json")
        ledger = Path(__file__).parents[1] / "outputs_storage_audit" / "diagnostic_campaigns" / "spatial_routed_ea4b8777ca3c" / "campaign_ledger.json"
        if not (execution.is_file() and contract.is_file() and ledger.is_file()):
            self.skipTest("The completed r4 seed or campaign ledger is not present")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "authority.json"
            value = promote(execution, contract, ledger,
                            "split38-seed10s-dualflow-20261210-r4", output)
            self.assertTrue(value["authorization"]["long_continuation_authorized"])
            self.assertFalse(value["authorization"]["c200_state_import_allowed"])
            self.assertFalse(value["authorization"]["outer_solve_allowed"])
            self.assertEqual(json.loads(output.read_text())["schema"], value["schema"])


if __name__ == "__main__":
    unittest.main()
