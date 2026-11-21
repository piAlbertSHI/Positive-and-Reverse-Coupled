import unittest
from pathlib import Path


SOURCE = Path(__file__).with_name("Run_HeatDriveECC_SegmentedRoutedSmoke.m")


class SegmentedRoutedSmokeTest(unittest.TestCase):
    def test_smoke_is_bounded_and_does_not_write_state(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn("repo,'verification'", text)
        self.assertIn("function r=read_verified", text)
        self.assertIn("~isfolder(output_root)", text)
        self.assertIn("stop_s<=0.5", text)
        self.assertIn("SaveOperatingPoint','off'", text)
        self.assertIn("LoadInitialState','off'", text)
        self.assertIn("simulation_calls=1", text)


if __name__ == "__main__":
    unittest.main()
