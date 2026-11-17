"""Keep the isolated transport reference separate from piston/recovery claims."""
from pathlib import Path
import copy
import unittest
from unittest.mock import patch
import numpy as np
from Analyze_HeatDriveECC_SEStroke import be_integral
from Analyze_HeatDriveECC_CoupledCVBalance import sources
from Review_HeatDriveECC_PrescribedSETransportCold import compare_blocks


class PrescribedSETransportTests(unittest.TestCase):
    def test_BE_half_open_mass_window_does_not_double_count_a_switch(self):
        x=np.array([99.,1.,2.,3.,4.])
        self.assertAlmostEqual(be_integral(x,0,2),.003)
        self.assertAlmostEqual(be_integral(x,0,2)+be_integral(x,2,4),be_integral(x,0,4))

    def test_invalid_trace_or_window_is_not_reconstructed(self):
        for values,a,b in (([1.,np.nan],0,1),([1.,2.],0,2),([[1.],[2.]],0,1),([1.,2.],1,0)):
            with self.assertRaises(ValueError):be_integral(values,a,b)

    def test_new_sources_are_not_disguised_as_pressure_sources(self):
        folder=Path(__file__).parent
        text=(folder/"Extract_HeatDriveECC_TransportBoundaryTraces.m").read_text(encoding="utf-8")
        self.assertIn("isequal(counts,[1 2 3 43])",text)
        self.assertIn("foundation.thermal_liquid.sources.flow_rate_source",text)
        frozen=(folder/"Extract_HeatDriveECC_BoundaryTraces.m").read_text(encoding="utf-8")
        self.assertNotIn("flow_rate_source",frozen)
        capture=(folder/"Capture_HeatDriveECC_CoupledCVPacket.m").read_text(encoding="utf-8")
        self.assertIn("if nargin<6,boundary_reader=@Extract_HeatDriveECC_BoundaryTraces;end",capture)

    def test_cold_only_bounded_runner_and_unchanged_physical_wire_contract(self):
        folder=Path(__file__).parent
        text=(folder/"Run_HeatDriveECC_PrescribedSETransportCold.m").read_text(encoding="utf-8")
        for token in ("duration=5.2", "'LoadInitialState','off'", "'SaveOperatingPoint','off'", "runtime.loaded_project_sources", "@Extract_HeatDriveECC_TransportBoundaryTraces"):
            self.assertIn(token,text)
        self.assertNotIn("setInitialState(",text)
        applicator=(folder/"Apply_HeatDriveECC_PrescribedSETransport.m").read_text(encoding="utf-8")
        self.assertIn("isequal(net_partition(old),net_partition(new))",applicator)
        self.assertIn("'power_spec','foundation.enum.power_spec.none'",applicator)
        builder=(folder/"Build_HeatDriveECC_PrescribedSETransport.m").read_text(encoding="utf-8")
        self.assertIn("values=-nominal*alpha.*active(:,k)",builder)
        self.assertIn("shared_piston_position_or_volume_constraint_implemented',false",builder)
        self.assertNotIn("final_operating_point",text)

    def test_every_retained_controller_geometry_and_solver_block_must_match(self):
        root='simulink/systems/system_root.xml'
        old={(root,f'SE_Stage{s}_PistonPressureSource'):'pressure' for s in (2,4)}
        old[root,'Constitutive']='frozen';new=copy.deepcopy(old)
        for s in (2,4):
            new[root,f'SE_Stage{s}_PistonPressureSource']='flow'
            for kind in ('FromWorkspace','SimulinkPS'):new[root,f'PrescribedSETransport{s}_{kind}']='declared'
        compare_blocks(old,new)
        new[root,'Constitutive']='changed'
        with self.assertRaises(ValueError):compare_blocks(old,new)

    def source_fixture(self,flow):
        t=np.arange(3)*.001;blocks=[];traces={};replacement=[]
        for k in range(49):
            path=f'm/source{k}'
            if k<3:
                kind='foundation.thermal_liquid.sources.'+('flow_rate_source' if flow and k>0 else 'pressure_source')
                name='power'
                if flow and k>0:replacement.append(dict(block_path=path))
            elif k<6:kind='foundation.thermal.sources.temperature';name='Q'
            else:
                kind='foundation.thermal.sources.controlled_heat_flow';name='Q'
                if k>6:path=f'm/SE/Subsystem2/source{k}'
            blocks.append(dict(block_path=path,source_file=kind,parameters=dict(power_spec='foundation.enum.power_spec.none')))
            traces[path,name]=dict(time_s=t,values=np.zeros((3,1)),unit='W')
        contract={} if not flow else dict(prescribed_SE_transport=dict(replacements=replacement))
        return dict(time=t,boundary=dict(blocks=blocks),thermal=dict(blocks=[],vertices=[]),sources=traces,contract=contract)

    def test_flow_source_requires_exact_explicit_transport_contract(self):
        with patch('Analyze_HeatDriveECC_CoupledCVBalance.wire_nets',return_value=[]),patch('Analyze_HeatDriveECC_CoupledCVBalance.source_sign',return_value=(1,'fixture')):
            old=self.source_fixture(False);self.assertEqual(len(sources(old)),49)
            new=self.source_fixture(True);self.assertEqual(len(sources(new)),49)
            del new['contract']['prescribed_SE_transport']
            with self.assertRaises(ValueError):sources(new)
            new=self.source_fixture(True);new['contract']['prescribed_SE_transport']['replacements'][0]['block_path']='m/foreign'
            with self.assertRaises(ValueError):sources(new)


if __name__=="__main__":unittest.main()
