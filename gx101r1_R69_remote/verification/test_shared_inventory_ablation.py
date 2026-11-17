"""Keep the cold inventory intervention narrow and its claim boundary explicit."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from Analyze_HeatDriveECC_SharedInventoryAblation import (
    CHAMBERS, MAP_FIELDS, check_graphs, check_storage_parameters,
    initial_check, matched_initial_states, metadata_equal, pressure_faces, same_options)


class InventoryAblationTests(unittest.TestCase):
    def graphs(self, thermal=False):
        domain = "foundation.thermal.thermal" if thermal else "foundation.thermal_liquid.thermal_liquid"
        blocks = [dict(block_path="m/"+name, source_file="ecc_inventory_endpoint.conservative_chamber")
                  for name in sorted(CHAMBERS)]
        a = dict(domain=domain, blocks=blocks, vertices=[dict(key="m/a:A"), dict(key="m/b:B")],
                 edges=[dict(kind="physical_wire_net", a=1, b=2)])
        b = copy.deepcopy(a)
        for block in b["blocks"]:
            block["source_file"] = "ecc_inventory_pressure_only.conservative_chamber"
        return a, b

    def test_exact_two_component_change_and_both_typed_graphs(self):
        for thermal in (False, True):
            a, b = self.graphs(thermal)
            self.assertEqual(len(check_graphs(a, b, thermal)), 2)
        with self.assertRaises(ValueError):
            check_graphs(a, b)

    def test_wire_change_or_other_component_replacement_is_rejected(self):
        a, b = self.graphs()
        b["edges"] = []
        with self.assertRaises(ValueError):
            check_graphs(a, b)
        a, b = self.graphs()
        a["blocks"].append(dict(block_path="m/Pipe", source_file="old"))
        b["blocks"].append(dict(block_path="m/Pipe", source_file="new"))
        with self.assertRaises(ValueError):
            check_graphs(a, b)

    def test_one_changed_chamber_cannot_masquerade_as_two(self):
        a, b = self.graphs()
        b["blocks"][0]["source_file"] = a["blocks"][0]["source_file"]
        with self.assertRaises(ValueError):
            check_graphs(a, b)

    def test_only_filesystem_option_metadata_may_change(self):
        a = dict(model_path="a", outputs_dir="a", report_path="a",
                 PI=dict(kp=237, ki=20), material=dict(latent=12000), step=.001)
        b = copy.deepcopy(a)
        b.update(model_path="b", outputs_dir="b", report_path="b")
        same_options(a, b)
        for key in ("PI", "material"):
            c = copy.deepcopy(b)
            c[key][next(iter(c[key]))] += 1
            with self.assertRaises(ValueError):
                same_options(a, c)
        self.assertEqual(a["model_path"], "a")

    def storage(self):
        a = dict(storage_blocks=[dict(block_path="m/"+name, mask_type="Endpoint Chamber",
                 source_file="baseline", reference_block="baseline", mask_parameters=dict(volume=2., area=3.))
                 for name in sorted(CHAMBERS)])
        b = copy.deepcopy(a)
        for row in b["storage_blocks"]:
            row.update(source_file="candidate", reference_block="candidate")
            row["mask_parameters"].update({key: 1. for key in MAP_FIELDS})
        return a, b

    def test_same_nan_placeholders_are_not_false_physical_differences(self):
        a = dict(active=[3., 4.], unused=dict(Cp1=float("nan")))
        b = dict(active=[3., 4.], unused=dict(Cp1=float("nan")))
        self.assertTrue(metadata_equal(a, b))
        b["unused"]["Cp1"] = 2.
        self.assertFalse(metadata_equal(a, b))
        b["unused"]["Cp1"] = float("nan")
        b["active"][1] = 5.
        self.assertFalse(metadata_equal(a, b))

    def test_storage_map_is_not_permission_to_change_volume(self):
        a, b = self.storage()
        check_storage_parameters(a, b)
        b["storage_blocks"][0]["mask_parameters"]["volume"] += .1
        with self.assertRaises(ValueError):
            check_storage_parameters(a, b)

    def test_missing_inverse_map_is_not_inferred(self):
        a, b = self.storage()
        b["storage_blocks"][0]["mask_parameters"].pop("inventory_density_grid")
        with self.assertRaises(ValueError):
            check_storage_parameters(a, b)

    def test_initial_temperature_retains_strict_error_and_original_physical_limit(self):
        target = dict(value=300., path="p/T_I", priority="Low", unit="K")
        result = initial_check(300.+1e-7, target)
        self.assertFalse(result["within_strict_comparison"])
        self.assertTrue(result["selected_initial_match"])
        self.assertEqual(result["selected_limit"], 1e-6)
        self.assertFalse(initial_check(300.+2e-6, target)["selected_initial_match"])

    def test_mass_target_is_not_given_temperature_tolerance(self):
        target = dict(value=.001, path="p/stored_mass", priority="High", unit="kg")
        self.assertFalse(initial_check(.001+1e-8, target)["selected_initial_match"])
        with self.assertRaises(ValueError):
            initial_check(float("nan"), target)

    def test_existing_target_reader_retains_nonbase_energy_and_pressure_units(self):
        from Analyze_HeatDriveECC_SharedInventoryAblation import initial_target_value
        time = np.array([0., .001])
        data = dict(time=time, native={})
        for name, stored, requested, value, expected in (("u_I", "kJ/kg", "kJ/kg", 25., 25.),
                ("p_I", "Pa", "MPa", 850000., .85), ("level", "m", "m", .1, .1)):
            data["native"]["p", name] = dict(time_s=time, unit=stored, values=np.full((2, 1), value))
            target = dict(block_path="p", state_name=name, unit=requested)
            self.assertEqual(initial_target_value(data, target), expected)

    def test_actual_state_matching_does_not_demand_exact_dependent_pressure(self):
        rows = [dict(path="p/T_I", unit="K", priority="Low", actual=300.),
                dict(path="p/stored_energy", unit="J", priority="High", actual=700.),
                dict(path="p/p_I", unit="MPa", priority="Low", actual=.85)]
        left = dict(initial_coordinates=rows)
        right = copy.deepcopy(left)
        right["initial_coordinates"][0]["actual"] += 1e-8
        right["initial_coordinates"][2]["actual"] += 1e-7
        self.assertTrue(matched_initial_states(left, right)["independent_state_and_temperature_match_pass"])
        right["initial_coordinates"][1]["actual"] += .01
        self.assertFalse(matched_initial_states(left, right)["independent_state_and_temperature_match_pass"])

    def pressure_fixture(self):
        time = np.array([0., .001])
        probes, workspace, wires, assignment = [], {}, {}, {}
        for i in range(3):
            assignment[f"m/source{i}"] = "fluid"
            for face in ("A", "B"):
                name = f"source{i}{face}"
                probes.append(dict(source_block=f"source{i}", source_port_name=face,
                                   sensor_block="sensor"+name, workspace_variable=name, unit="MPa"))
                wires[f"m/source{i}:"+face] = name
                wires["m/sensor"+name+":A"] = name
                workspace["m", name] = dict(time_s=time, values=np.ones((2, 1)))
        return dict(model="m", time=time, tl={}, workspace=workspace, assignment=assignment,
                    contract=dict(pump_pressure_contract=dict(probes=probes)),
                    tables=dict(fluid=dict(u=SimpleNamespace(grid=(None, np.array([1e5, 2e6])))))), wires

    def test_all_six_pressure_faces_use_absolute_values_and_actual_wire(self):
        data, wires = self.pressure_fixture()
        with patch("Analyze_HeatDriveECC_SharedInventoryAblation.liquid_wire_labels", return_value=wires):
            self.assertTrue(all(r["pass_"] for r in pressure_faces(data)))
            data["workspace"]["m", "source0A"]["values"][:] = 3.
            self.assertFalse(pressure_faces(data)[0]["pass_"])
            wires["m/sensorsource0A:A"] = "wrong_face"
            with self.assertRaises(ValueError):
                pressure_faces(data)

    def test_missing_or_duplicate_pressure_probe_fails(self):
        data, wires = self.pressure_fixture()
        data["contract"]["pump_pressure_contract"]["probes"].pop()
        with patch("Analyze_HeatDriveECC_SharedInventoryAblation.liquid_wire_labels", return_value=wires):
            with self.assertRaises(ValueError):
                pressure_faces(data)

    def test_runner_never_loads_a_full_operating_point_or_saves_one(self):
        source = (Path(__file__).parent/"Run_HeatDriveECC_SharedInventoryAblation.m").read_text(encoding="utf-8")
        self.assertIn("'LoadInitialState','off'", source)
        self.assertIn("'SaveState','off'", source)
        self.assertIn("'SaveOperatingPoint','off'", source)
        self.assertIn("row.values=row.values(1,:)", source)
        self.assertNotIn("setInitialState(", source)
        self.assertNotIn("load(runtime.operating_point_path", source)
        self.assertNotIn("path=contract.endpoint_chamber_paths", source)
        self.assertIn("sim(input.setModelParameter('CaptureErrors','on'))", source)
        self.assertLess(source.index("HeatDriveECC_ObserverContext('register'"), source.index("output=sim("))

    def test_counterfactual_keeps_mass_energy_ports_and_constitutive_fluxes(self):
        root = Path(__file__).parent
        baseline = (root/"simscape_inventory_endpoint/+ecc_inventory_endpoint/conservative_chamber.ssc").read_text()
        counterfactual = (root/"simscape_inventory_pressure_only/+ecc_inventory_pressure_only/conservative_chamber.ssc").read_text()
        for statement in ("der(stored_mass) == mdot_A + mdot_B;",
                          "der(stored_energy) == Phi_A + Phi_B + Q_H;",
                          "u_I == stored_energy / stored_mass;",
                          "rho_I == stored_mass / volume;",
                          "convection_A.u_I == u_I;", "convection_B.u_I == u_I;"):
            self.assertIn(statement, baseline)
            self.assertIn(statement, counterfactual)
        self.assertIn("not a real-fluid EOS replacement", counterfactual)


if __name__ == "__main__":
    unittest.main()
