import unittest
from pathlib import Path

from verification.Audit_HeatDriveECC_SpatialRoutedContinuationInputs import build


class SpatialRoutedContinuationInputAuditTests(unittest.TestCase):
    def test_retained_contract_is_closed_without_escalation(self) -> None:
        root = Path(__file__).parents[1]
        contract = root / "verification" / "spatial_routed_continuation_contract.json"
        output = root / "outputs_storage_audit" / "diagnostic_campaigns" / "spatial_routed_ea4b8777ca3c" / "_test_spatial_input_audit.json"
        result = build(contract, output)
        self.assertTrue(result["input_contract_pass"], result)
        self.assertFalse(result["long_continuation_authorized"])
        self.assertFalse(result["outer_solve_eligible"])
        if output.exists():
            output.unlink()


if __name__ == "__main__":
    unittest.main()
