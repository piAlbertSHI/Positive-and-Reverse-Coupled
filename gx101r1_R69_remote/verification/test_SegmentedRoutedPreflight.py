import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("Build_HeatDriveECC_SegmentedRoutedPreflight.m")


class SegmentedRoutedPreflightTest(unittest.TestCase):
    def test_preflight_is_simulation_free_and_checks_both_topologies(self):
        text = SOURCE.read_text(encoding="utf-8")
        for token in (
            "simulation_calls',0",
            "state_imported',false",
            "same_network(before,after)",
            "same_network(thermal_before,thermal_after)",
            "SMA_SHEX_RoutedInventory",
            "SMA_HHEX_RoutedInventory",
        ):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
