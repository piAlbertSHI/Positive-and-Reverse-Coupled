"""Static contract checks for the C200 control-volume snapshot builder."""

from pathlib import Path
import unittest


SOURCE = Path(__file__).with_name("Build_HeatDriveECC_C200ControlVolumeTable.py")


class C200ControlVolumeTableTests(unittest.TestCase):
    def test_builder_binds_freeze_hashes_and_current_reaudit(self) -> None:
        text = SOURCE.read_text(encoding="utf-8")
        for token in (
            "c200_mainline_freeze_contract.json",
            "c200_control_volume_contract_20261003",
            "c200_control_volume_reaudit_20261128.json",
            "physical_result_sha256",
            "final_operating_point_sha256",
            "outer_solve_eligible",
            "paired_table4_eligible",
            "mass_basis_contract",
            "sampling_contract",
        ):
            self.assertIn(token, text)

    def test_builder_does_not_promote_unknown_or_partial_status(self) -> None:
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn("not_classified_in_reaudit_summary", text)
        self.assertIn("actual_complete_control_volume_observations", text)
        self.assertIn("scientific_gates_changed", text)


if __name__ == "__main__":
    unittest.main()
