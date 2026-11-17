"""Keep the isolated transport reference separate from piston/recovery claims."""
from pathlib import Path
import unittest
import numpy as np
from Analyze_HeatDriveECC_SEStroke import be_integral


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


if __name__=="__main__":unittest.main()
