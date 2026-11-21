import unittest
from pathlib import Path


SOURCE = (Path(__file__).parent / "simscape_inventory_endpoint_friction" /
          "+ecc_inventory_endpoint_friction" / "conservative_chamber.ssc")


class EndpointFrictionInventoryTest(unittest.TestCase):
    def test_uses_explicit_mass_energy_states_and_native_friction(self):
        text = SOURCE.read_text(encoding="utf-8")
        required = (
            "stored_mass = {value",
            "stored_energy = {value",
            "rho_I == stored_mass / volume",
            "u_I == stored_energy / stored_mass",
            "der(stored_mass) == mdot_A + mdot_B",
            "der(stored_energy) == Phi_A + Phi_B + Q_H",
            "foundation.thermal_liquid.elements.pipe_friction",
            "A.p - p_I == pressure_loss_A",
            "B.p - p_I == pressure_loss_B",
        )
        for token in required:
            self.assertIn(token, text)

    def test_does_not_use_algebraic_mass_energy_definition(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertNotIn("stored_mass == volume*rho_I", text)
        self.assertNotIn("stored_energy == stored_mass*u_I", text)


if __name__ == "__main__":
    unittest.main()
