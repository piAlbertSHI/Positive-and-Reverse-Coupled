import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("Build_HeatDriveECC_SegmentedRoutedPreflight.m")
COMPONENT = Path(__file__).parent / "simscape_SMA_routed_segmented" / "+ecc_sma_routed_segmented" / "segmented_routed_inventory.ssc"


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
        component_text = COMPONENT.read_text(encoding="utf-8")
        self.assertNotIn("\n    rho_I =", component_text)
        self.assertNotIn("\n    u_I =", component_text)
        self.assertNotIn("\n    rho_I ==", component_text)
        self.assertNotIn("\n    u_I ==", component_text)
        self.assertNotIn("der(mass_offset)", component_text)
        self.assertNotIn("der(energy_offset)", component_text)
        self.assertNotIn("der(mass_1)", component_text)
        self.assertIn("der(stored_mass)", component_text)
        self.assertNotIn("Q_H == 0", component_text)
        self.assertIn("+Q_H/4", component_text)


if __name__ == "__main__":
    unittest.main()
