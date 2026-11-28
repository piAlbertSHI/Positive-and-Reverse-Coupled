"""Static regression checks for the MATLAB hydraulic split-port builder."""

from __future__ import annotations

import hashlib
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "gx101r1_R69_remote" / "verification" / "Build_HeatDriveECC_SMAHydraulicSplitPort.m"
MAPPER = ROOT / "gx101r1_R69_remote" / "verification" / "Map_HeatDriveECC_PhysicalPortHandles.m"
WRAPPER = ROOT / "gx101r1_R69_remote" / "verification" / "Run_HeatDriveECC_SMAHydraulicSplitPortBuild.m"
MANIFEST = ROOT / "gx101r1_R69_remote" / "outputs_storage_audit" / "SMA_hydraulic_split_port_build_inputs_20261125.json"


class HydraulicSplitPortBuilderContractTests(unittest.TestCase):
    def test_mapper_contract_is_cell_array(self) -> None:
        source = MAPPER.read_text(encoding="utf-8")
        self.assertIn("rows = {};", source)
        self.assertIn("rows{end + 1} = struct", source)

    def test_builder_uses_cell_indexing_for_mapped_ports(self) -> None:
        source = BUILDER.read_text(encoding="utf-8")
        self.assertIn("assert(nargin == 5", source)
        self.assertIn("Local Resistance (TL)", source)
        self.assertIn("getSimulinkBlockHandle(library)", source)
        self.assertIn("other_indices = setdiff(component, connector.index)", source)
        self.assertNotIn("component(setdiff(component, connector.index))", source)
        self.assertIn("function detach_component(vertices, component)", source)
        self.assertIn("live(1)", source)
        self.assertIn("cached line handles stale", source)
        self.assertIn("get_param(line, 'LineParent')", source)
        self.assertIn("new_system(scratch)", source)
        self.assertIn("Map_HeatDriveECC_PhysicalPortHandles(fit_path, scratch", source)
        self.assertIn("'hierarchy_connector'", source)
        self.assertIn("private_indices = find", source)
        self.assertIn("matched_private_indices", source)
        self.assertIn("numel(matched_private_indices) == 1", source)
        self.assertIn("Expected exactly one private chamber port on the valve network", source)
        self.assertIn("fit_ports{1}.name", source)
        self.assertIn("fit_ports{2}.name", source)
        self.assertNotRegex(source, r"fit_ports\(\d+\)\.name")

    def test_manifest_binds_current_builder_hash(self) -> None:
        digest = hashlib.sha256(BUILDER.read_bytes()).hexdigest().upper()
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(manifest["builder"]["sha256"], digest)

    def test_manifest_binds_one_shot_wrapper_hash(self) -> None:
        digest = hashlib.sha256(WRAPPER.read_bytes()).hexdigest().upper()
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(manifest["builder"]["wrapper"]["sha256"], digest)
        prerequisites = manifest["library_prerequisites"]
        self.assertEqual(len(prerequisites), 4)
        self.assertEqual(
            {item["library_name"] for item in prerequisites},
            {
                "ecc_inventory_endpoint_lib",
                "ecc_se_compliance_lib",
                "ecc_se_rate_lib",
                "ecc_sma_routed_cell_lib",
            },
        )
        wrapper = WRAPPER.read_text(encoding="utf-8")
        self.assertIn("load_bound_library_prerequisites", wrapper)
        self.assertIn("HeatDriveECC:HydraulicPortLibraryChanged", wrapper)
        self.assertIn("Build_HeatDriveECC_SMAHydraulicSplitPort", WRAPPER.read_text(encoding="utf-8"))
        self.assertIn("record.wrapper_path = [mfilename('fullpath') '.m']", wrapper)
        self.assertNotIn("close_bound_libraries", wrapper)


if __name__ == "__main__":
    unittest.main()
