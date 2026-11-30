import json
import unittest
from pathlib import Path

from verification.Build_HeatDriveECC_SpatialRoutedContinuationSeedContract import build


class SpatialRoutedContinuationSeedContractTests(unittest.TestCase):
    def test_seed_contract_keeps_escalation_closed(self) -> None:
        execution = Path(r"<local-path>")
        if not execution.is_file():
            self.skipTest("The retained diagnostic execution receipt is not present")
        with self.subTest("derive"):
            import tempfile
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "seed.json"
                value = build(execution, output)
                self.assertFalse(value["authorization"]["long_continuation_authorized"])
                self.assertFalse(value["authorization"]["outer_solve_allowed"])
                self.assertTrue(value["private_endpoint_targets"])
                self.assertTrue(value["private_endpoint_inventory_targets"])
                self.assertEqual(len(value["private_endpoint_inventory_json"]["sha256"]), 64)
                self.assertEqual(json.loads(output.read_text())["schema"], value["schema"])


if __name__ == "__main__":
    unittest.main()
