"""Cost attribution cannot silently alter physical blocks, wires or controls."""
import copy
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch
import numpy as np

from Review_HeatDriveECC_CommonExpansionCost import physical_xml_signature, compare_options, check_numerics
from Review_HeatDriveECC_CommonBlockProfile import compare_traces


class CommonExpansionCostTests(unittest.TestCase):
    def model(self,path,area="1",tolerance="0.001",line="1#out:1",solver="ode3"):
        with zipfile.ZipFile(path,"w") as archive:
            archive.writestr("simulink/systems/system_root.xml",'<System><Block Name="Solver&#10;Configuration"><P Name="ResidualTolerance">'+tolerance+'</P><P Name="UseLocalSolver">on</P></Block><Block Name="Pipe"><P Name="area">'+area+'</P></Block><Line><P Name="Src">'+line+'</P></Line></System>')
            archive.writestr("simulink/configSet0.xml",'<Config><P Name="SolverName">'+solver+'</P></Config>')

    def test_only_registered_solver_fields_are_removed_from_physical_signature(self):
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/"a.slx",Path(folder)/"b.slx"
            self.model(a);baseline=physical_xml_signature(a)
            self.model(b,tolerance="1e-12",solver="ode23t")
            self.assertEqual(baseline,physical_xml_signature(b))
            self.model(b,area="2")
            self.assertNotEqual(baseline,physical_xml_signature(b))
            self.model(b,line="2#out:1")
            self.assertNotEqual(baseline,physical_xml_signature(b))

    def test_only_registered_options_change(self):
        a=dict(model_path="old",outputs_dir="old",report_path="old",physical=dict(area=1.),simulation=dict(solver="ode3",mode="accelerator",fixed_step_s=.001))
        b=copy.deepcopy(a);b["simulation"]["mode"]="normal";b["simulation"]["solver"]="ode23t"
        compare_options(a,b,"ode23t")
        b["physical"]["area"]=2
        with self.assertRaises(ValueError):
            compare_options(a,b,"ode23t")
        b=copy.deepcopy(a);b["simulation"]["mode"]="normal";b["simulation"]["fixed_step_s"] = .01
        with self.assertRaises(ValueError):
            compare_options(a,b,"ode3")

    def test_actual_and_persisted_solver_and_local_step_must_agree(self):
        after=dict(global_Solver="ode3",global_SolverType="Fixed-step",global_SimulationMode="normal",UseLocalSolver="on",
            LocalSolverChoice="NE_BACKWARD_EULER_ADVANCER",LocalSolverSampleTime=".001",DoFixedCost="off",
            ConsistencyTolSource="LOCAL",ConsistencyAbsTol="1e-12",ConsistencyRelTol="1e-9",ResidualTolerance="1e-12")
        row=dict(profile=dict(name="ode3_tight",solver="ode3",consistency="local_tight"),actual_numerics_before=after,actual_numerics_after=copy.deepcopy(after))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"model.slx";self.model(path)
            check_numerics(row,path)
            bad=copy.deepcopy(row);bad["actual_numerics_after"]["LocalSolverSampleTime"]=".01"
            with self.assertRaises(ValueError):
                check_numerics(bad,path)
            self.model(path,solver="ode23t")
            with self.assertRaises(ValueError):
                check_numerics(row,path)

    def test_new_producer_does_not_load_or_save_diagnostic_complete_state(self):
        text=(Path(__file__).parent/"Profile_HeatDriveECC_CommonExpansionCost.m").read_text(encoding="utf-8")
        self.assertIn("'SaveState','off'",text)
        self.assertIn("'LoadInitialState','off'",text)
        self.assertIn("'SaveOperatingPoint','off'",text)
        self.assertIn("'cold_public_targets',point",text)
        self.assertNotIn("setInitialState(",text)
        self.assertNotIn("latest_complete_operating_point",text)
        self.assertIn("timing.ExecutionElapsedWallTime",text)
        self.assertIn("runtime.loaded_project_sources",text)
        self.assertIn("Test_HeatDriveECC_CostPhysicalContract",text)
        self.assertLess(text.index("simulation_timing_before_capture.json"),text.index("capture=Capture_HeatDriveECC_CoupledCVPacket"))

    def test_typed_contract_restores_container_shapes_without_weakening_capture_assertion(self):
        text=(Path(__file__).parent/"Read_HeatDriveECC_CostPhysicalContract.m").read_text(encoding="utf-8")
        self.assertIn("contract.type_counts=reshape(double(contract.type_counts),1,[])",text)
        self.assertIn("isequal(contract.type_counts,[46 3 2 46])",text)
        frozen=(Path(__file__).parent/"Extract_HeatDriveECC_NativeStorageTraces.m").read_text(encoding="utf-8")
        self.assertIn("isequal(observed_counts,inventory_contract.type_counts)",frozen)

    def test_block_profiler_uses_public_trees_and_explicit_bounded_mode(self):
        folder=Path(__file__).parent
        text=(folder/"Export_HeatDriveECC_BlockCostProfile.m").read_text(encoding="utf-8")
        self.assertIn("data.rootUINode",text);self.assertIn("data.rootExecNode",text)
        self.assertIn("self_time_s",text)
        self.assertNotIn("simscape.internal",text)
        producer=(folder/"Profile_HeatDriveECC_CommonExpansionCost.m").read_text(encoding="utf-8")
        self.assertIn("if ~strcmp(mode,'factorial'),settings=settings(2);end",producer)
        self.assertIn("duration=.35",producer)
        self.assertIn("'classic_accelerator_check'",producer)
        self.assertIn("set_param(0,'GlobalUseClassicAccelMode','on')",producer)
        self.assertIn("clear cleanup_classic",producer)
        self.assertIn("row.compiled_MEX_artifacts=generated",producer)
        self.assertLess(producer.index("row=struct('profile'"),producer.index("row.compiled_MEX_artifacts=generated"))

    def test_profile_passivity_compares_real_shared_samples_without_interpolation(self):
        key=("m/pipe","T_I")
        short={key:dict(unit="K",time_s=np.arange(201)*.001,values=np.arange(201)[:,None].astype(float))}
        long={key:dict(unit="K",time_s=np.arange(351)*.001,values=np.arange(351)[:,None].astype(float))}
        with patch("Review_HeatDriveECC_CommonBlockProfile.load",side_effect=[long,short]*3):
            result=compare_traces(Path("new"),Path("old"),.2)
        self.assertTrue(result["all_observed_values_bit_identical"])
        changed=copy.deepcopy(short);changed[key]["values"][100,0]+=.01
        with patch("Review_HeatDriveECC_CommonBlockProfile.load",side_effect=[long,changed]*3):
            result=compare_traces(Path("new"),Path("old"),.2)
        self.assertFalse(result["all_observed_values_bit_identical"])
        self.assertFalse(result["interpolation_or_state_reconstruction_used"])


if __name__=="__main__":
    unittest.main()
