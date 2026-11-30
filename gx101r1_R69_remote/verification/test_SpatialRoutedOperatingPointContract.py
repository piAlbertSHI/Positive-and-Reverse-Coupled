import unittest
from pathlib import Path


class SpatialRoutedOperatingPointContractTests(unittest.TestCase):
    def test_target_rebuilder_is_not_a_simulation_or_resume_entry(self) -> None:
        source = Path(__file__).with_name(
            "Build_HeatDriveECC_SpatialRoutedOperatingPoint.m"
        ).read_text(encoding="utf-8")
        self.assertNotIn("sim(", source)
        self.assertNotIn("setInitialState", source)
        self.assertIn("cold_public_targets", source)
        self.assertIn("simulation_calls', 0", source)
        self.assertIn("production_recovery_allowed', false", source)
        self.assertIn("hasPrivateData(point)", source)


if __name__ == "__main__":
    unittest.main()
