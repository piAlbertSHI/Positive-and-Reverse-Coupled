from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent


class SpatialRoutedAcceleratorSeedTests(unittest.TestCase):
    def test_launcher_reads_authority_and_does_not_embed_hashes(self) -> None:
        text = (ROOT / "Run_HeatDriveECC_SpatialRoutedAcceleratorSeed.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("authority.created_from_execution.path", text)
        self.assertIn("execution.c2_inputs", text)
        self.assertIn("authority.model", text)
        self.assertIn("'accelerator'", text)
        self.assertNotIn("941D36", text)
        self.assertNotIn("EA4B8777", text)
        self.assertNotIn("5929E4D0", text)


if __name__ == "__main__":
    unittest.main()
