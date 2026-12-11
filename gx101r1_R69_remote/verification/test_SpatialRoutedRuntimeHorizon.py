from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent


class SpatialRoutedRuntimeHorizonTests(unittest.TestCase):
    def test_horizon_extension_is_periodic_and_state_free(self) -> None:
        text = (ROOT / "Extend_HeatDriveECC_SMARoutedRuntimeHorizon.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("two_cycle_repeatable", text)
        self.assertIn("assignin('base', name, extended)", text)
        self.assertIn("no state or parameter reset", text)
        self.assertNotIn("OperatingPoint", text)
        self.assertNotIn("sim(", text)

    def test_short_runner_requires_se_flow_and_pressure_observations(self) -> None:
        text = (ROOT / "Run_HeatDriveECC_SpatialRoutedFullShort.m").read_text(
            encoding="utf-8"
        )
        for name in (
            "mass_flow_v1_cold_inlet_kgps",
            "mass_flow_v4_hot_inlet_kgps",
            "pump_pressure_se_stage2_port_a_MPa",
            "pump_pressure_se_stage4_port_b_MPa",
        ):
            self.assertIn(name, text)
        self.assertIn("se_no_reversal", text)
        self.assertIn("result.pressure_gate.pass =", text)
        self.assertIn("dual_flow_observation_contract_v1", text)
        self.assertIn("horizon_extension_source_sha256", text)
        self.assertIn("'selected_override', {selected_override}", text)
        self.assertIn("0x0 struct", text)
        self.assertIn("simulation_mode_override", text)
        self.assertIn("accelerator", text)
        self.assertIn("UseLocalSolver", text)


if __name__ == "__main__":
    unittest.main()
