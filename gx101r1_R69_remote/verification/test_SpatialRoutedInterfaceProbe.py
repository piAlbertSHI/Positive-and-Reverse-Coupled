import unittest
from pathlib import Path


class SpatialRoutedInterfaceProbeTests(unittest.TestCase):
    def test_probe_is_bounded_and_cannot_write_state(self) -> None:
        source = Path(__file__).with_name(
            "Run_HeatDriveECC_SpatialRoutedInterfaceProbe.m"
        ).read_text(encoding="utf-8")
        self.assertIn("stop_time_s == 0.2", source)
        self.assertIn("SaveOperatingPoint', 'off'", source)
        self.assertIn("SaveFinalState', 'off'", source)
        self.assertIn("operating_point_written', false", source)
        self.assertIn("long_continuation_authorized', false", source)
        self.assertIn("interface_contract_pass", source)


if __name__ == "__main__":
    unittest.main()
