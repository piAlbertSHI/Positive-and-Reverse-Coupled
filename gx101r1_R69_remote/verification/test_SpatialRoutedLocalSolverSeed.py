from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parent


class SpatialRoutedLocalSolverSeedTests(unittest.TestCase):
    def test_local_solver_contract_is_explicit(self) -> None:
        text = (ROOT / "Run_HeatDriveECC_SpatialRoutedFullShort.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("UseLocalSolver', 'on'", text)
        self.assertIn("NE_BACKWARD_EULER_ADVANCER", text)
        self.assertIn("LocalSolverSampleTime", text)
        launcher = (ROOT / "Run_HeatDriveECC_SpatialRoutedLocalSolverSeed.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("0.001", launcher)
        self.assertIn("'accelerator'", launcher)
        self.assertNotIn("941D36", launcher)


if __name__ == "__main__":
    unittest.main()
