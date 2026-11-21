import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("Build_HeatDriveECC_SegmentedRoutedLibraryPreflight.m")


class SegmentedRoutedLibraryPreflightTest(unittest.TestCase):
    def test_keeps_original_component_class_and_forbids_simulation(self):
        text = SOURCE.read_text(encoding="utf-8")
        for token in (
            "component routed_inventory",
            "ecc_sma_routed.routed_inventory",
            "simulation_calls',0",
            "state_imported',false",
            "operating_point_written',false",
        ):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
