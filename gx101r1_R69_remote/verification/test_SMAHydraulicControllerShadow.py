"""Regression tests for the static split38 controller-shadow contract."""

from __future__ import annotations

import unittest

from gx101r1_R69_remote.verification.Audit_HeatDriveECC_SMAHydraulicControllerShadow import (
    compare_contracts,
    is_controller_block,
    selected_contract,
)


class SMAHydraulicControllerShadowTests(unittest.TestCase):
    def test_layout_only_changes_do_not_change_numeric_contract(self) -> None:
        reference = {
            "model/SMAPressurePI_Kp": {
                "name": "SMAPressurePI_Kp",
                "block_type": "Gain",
                "source_file": "",
                "params": {"Gain": "sma_pressure_pi_kp", "Position": "[0,0,1,1]", "ZOrder": "1"},
            }
        }
        candidate = {
            "model/SMAPressurePI_Kp": {
                **reference["model/SMAPressurePI_Kp"],
                "params": {"Gain": "sma_pressure_pi_kp", "Position": "[2,2,3,3]", "ZOrder": "9"},
            }
        }
        result = compare_contracts(
            selected_contract(reference, is_controller_block),
            selected_contract(candidate, is_controller_block),
        )
        self.assertTrue(result["pass"])

    def test_numeric_change_is_rejected(self) -> None:
        reference = {"model/SMAPressurePI_Kp": {"name": "SMAPressurePI_Kp", "block_type": "Gain", "source_file": "", "params": {"Gain": "kp_a"}}}
        candidate = {"model/SMAPressurePI_Kp": {"name": "SMAPressurePI_Kp", "block_type": "Gain", "source_file": "", "params": {"Gain": "kp_b"}}}
        result = compare_contracts(
            selected_contract(reference, is_controller_block),
            selected_contract(candidate, is_controller_block),
        )
        self.assertFalse(result["pass"])
        self.assertEqual(result["parameter_differences"], ["model/SMAPressurePI_Kp"])

    def test_added_or_missing_controller_blocks_are_rejected(self) -> None:
        reference = {"model/SMAValveCommandFromWorkspace": {"name": "SMAValveCommandFromWorkspace", "block_type": "FromWorkspace", "source_file": "", "params": {"VariableName": "SMA_L_valve_command"}}}
        candidate = {}
        result = compare_contracts(
            selected_contract(reference, is_controller_block),
            selected_contract(candidate, is_controller_block),
        )
        self.assertFalse(result["pass"])
        self.assertEqual(result["missing_candidate_paths"], ["model/SMAValveCommandFromWorkspace"])

    def test_controller_selector_includes_required_signals_and_valves(self) -> None:
        expected = (
            "SMAFlowTargetFromWorkspace",
            "SMAPressurePI_Integrator",
            "SMA_V6_SMA_to_HHEX",
            "PressurePI_ErrorLag",
            "SMA Pressure Source (TL)",
        )
        for name in expected:
            self.assertTrue(is_controller_block("model/" + name, {"name": name}))
        self.assertFalse(is_controller_block("model/CooldownPipe_001", {"name": "CooldownPipe_001"}))


if __name__ == "__main__":
    unittest.main()
