"""Static regression checks for the compact control-volume evidence path."""

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "verification"


class ControlVolumePacketContractTests(unittest.TestCase):
    def test_builder_is_diagnostic_and_covers_all_gate_groups(self):
        source = (VERIFY / "Build_HeatDriveECC_ControlVolumePacket.m").read_text(
            encoding="utf-8"
        )
        for token in (
            "exchanger_boundaries",
            "solid_mechanism",
            "buffers",
            "pipes_and_manifolds",
            "pumps",
            "buffer_inventory_mass_kg",
            "pipe_port_energy_A_W",
            "pump_pressure_port_A_MPa",
            "production_recovery_allowed',false",
            "outer_solve_eligible',false",
        ):
            self.assertIn(token, source)

    def test_capture_uses_full_inventory_extraction(self):
        source = (VERIFY / "Capture_HeatDriveECC_ControlVolumePacket.m").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "Extract_HeatDriveECC_PhysicalLogs( ...\n            sim_out, options, model_name, true, inventory_metadata)",
            source,
        )
        self.assertIn("Control-volume capture failed", source)

    def test_physical_extractor_uses_diagnostic_inventory_and_conservative_state(self):
        source = (ROOT / "Extract_HeatDriveECC_PhysicalLogs.m").read_text(
            encoding="utf-8"
        )
        for token in (
            "inventory_metadata",
            "Conservative Buffer (TL)",
            "conservative_buffer",
            "SourceFile",
            "stored_mass",
            "stored_energy",
            "storage_blocks_for_mask",
            "finite_volume_internal_energy_or_state",
        ):
            self.assertIn(token, source)

    def test_control_volume_packet_crops_to_native_log_window(self):
        source = (VERIFY / "Capture_HeatDriveECC_ControlVolumePacket.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("crop_physical_to_native_window", source)
        self.assertIn("native_log_window_start_s", source)
        self.assertIn("simulation_stop_s", source)

    def test_cold_runner_persists_sidecar_and_failure_contract(self):
        source = (VERIFY / "Run_HeatDriveECC_ColdChamberDiagnostic.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("Capture_HeatDriveECC_ControlVolumePacket", source)
        self.assertIn("control_volume_observations.mat", source)
        self.assertIn("control_volume_observation_contract.json", source)

    def test_production_runner_explicitly_requests_inventory_extraction(self):
        source = (ROOT / "Run_HeatDriveECC_EighthRound_Simulink_Cycles.m").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "Extract_HeatDriveECC_PhysicalLogs( ...\n        sim_out, options, model_name, true)",
            source,
        )

    def test_independent_launcher_writes_matlab_compatible_json(self):
        source = (VERIFY / "Start_HeatDriveECC_IndependentColdDiagnostic.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("Write-Utf8JsonNoBom", source)
        self.assertIn("UTF8Encoding]::new($false)", source)
        self.assertNotIn(
            "$config | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $configPath -Encoding utf8",
            source,
        )

    def test_cold_runner_hash_binds_only_the_protected_model_delta(self):
        source = (VERIFY / "Run_HeatDriveECC_ColdChamberDiagnostic.m").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "protected_model_git_relative='gx101r1_R69_remote/heatdrive_ecc_coupled_se21.slx'",
            source,
        )
        self.assertIn("protected_model_sha256=file_hash", source)
        self.assertIn(
            "Tracked source is dirty outside the protected Simulink model.",
            source,
        )
        self.assertIn("regexp(dirty,'\\r?\\n','split')", source)
        self.assertNotIn("regexp(strtrim(dirty),'\\r?\\n','split')", source)
        self.assertIn("protected_model_dirty", source)


if __name__ == "__main__":
    unittest.main()
