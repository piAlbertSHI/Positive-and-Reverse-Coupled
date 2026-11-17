"""Conservative consolidation does not invent mass, energy or compliance."""
import copy
import json
import unittest
import numpy as np

from Prepare_HeatDriveECC_CommonExpansionBoundary import aggregate, initialization_budget
from Review_HeatDriveECC_CommonExpansionCold import (restricted_partition, mechanism_checks,
    expected_retained_targets, check_numerical_profile, bounded_initial_review, check_actual_numerics)
from pathlib import Path
from Analyze_HeatDriveECC_CommonExpansionC2 import stage_indices
import tempfile
import zipfile


class CommonExpansionTests(unittest.TestCase):
    def fixture(self):
        # Fixed-density, constant-cp fixture with a known exact mixed state.
        table = dict(rho=lambda q: np.full(len(q), 1000.),
            cp=lambda q: np.full(len(q), 4000.),
            u=lambda q: np.asarray(q)[:, 0]*4000.)
        buffers = [dict(block_path="m/"+name, p_environment_Pa=1e5, gravity_m_s2=9.81,
            tank_area_m2=.001, initial_mass_kg=.1, initial_volume_m3=.0001,
            initial_extended_energy_J=.1*4000*T+1e5*.0001+.1*9.81*.1/2,
            reference_temperature_K=T, auxiliary_depth_m=.001)
            for name, T in (("SHEXFluidBuffer", 390.), ("SMAHotFluidBuffer", 300.))]
        return buffers, table

    def test_combination_preserves_extensive_quantities_and_auxiliary_capacity(self):
        buffers, table = self.fixture()
        result = aggregate(buffers, table, 8e-6)
        self.assertAlmostEqual(result["initial_mass_kg"], .2)
        self.assertAlmostEqual(result["initial_extended_energy_J"], sum(b["initial_extended_energy_J"] for b in buffers))
        self.assertAlmostEqual(result["tank_area_m2"], .002)
        self.assertAlmostEqual(result["reference_temperature_K"], 345.)
        self.assertAlmostEqual(result["initial_temperature_K"], 345.)
        self.assertAlmostEqual(result["preserved_reference_auxiliary_capacity_J_K"], 8.)
        self.assertAlmostEqual(result["auxiliary_depth_m"], .001)
        self.assertLess(abs(result["initial_energy_reconstruction_residual_J"]), 1e-8)
        self.assertFalse(result["spatial_temperature_history_preserved"])

    def test_summing_temperatures_instead_of_energy_is_not_used(self):
        buffers, table = self.fixture()
        buffers[0]["initial_mass_kg"] = .2
        buffers[0]["initial_volume_m3"] = .0002
        buffers[0]["initial_extended_energy_J"] = .2*4000*390+20+.2*9.81*.2/2
        result = aggregate(buffers, table, 8e-6)
        self.assertNotAlmostEqual(result["initial_temperature_K"], 345.)
        self.assertAlmostEqual(result["initial_mass_kg"], .3)

    def test_different_external_pressure_or_wrong_buffer_identity_is_rejected(self):
        buffers, table = self.fixture()
        for key in ("p_environment_Pa", "gravity_m_s2"):
            other = copy.deepcopy(buffers)
            other[1][key] += 1
            with self.assertRaises(ValueError):
                aggregate(other, table, 8e-6)
        buffers[1]["block_path"] = "m/ColdFluidBuffer"
        with self.assertRaises(ValueError):
            aggregate(buffers, table, 8e-6)

    def test_merged_auxiliary_reference_keeps_its_original_energy_zero(self):
        buffers, table = self.fixture()
        buffers[1]["tank_area_m2"] = .002
        buffers[1]["initial_extended_energy_J"] = .1*4000*300+10+.1*9.81*.05/2
        result = aggregate(buffers, table, 8e-6)
        self.assertAlmostEqual(result["reference_temperature_K"], 330.)
        self.assertAlmostEqual(result["preserved_reference_auxiliary_capacity_J_K"], 12.)
        self.assertLess(result["initial_temperature_K"],345.)
        self.assertTrue(result["auxiliary_reference_conserves_initial_wall_energy"])
        self.assertLess(abs(result["initial_energy_reconstruction_residual_J"]),1e-8)

    def test_invalid_port_geometry_and_impossible_energy_are_not_fitted(self):
        buffers, table = self.fixture()
        for area in (0, -.1, .01):
            with self.assertRaises(ValueError):
                aggregate(buffers, table, area)
        buffers[0]["initial_extended_energy_J"] = 1e9
        with self.assertRaises(ValueError):
            aggregate(buffers, table, 8e-6)

    def test_removing_only_dead_leaves_preserves_a_wire_partition(self):
        old = {"m/a:A": 1, "m/b:B": 1, "m/old:A": 1, "m/c:A": 2}
        new = {"m/a:A": 9, "m/b:B": 9, "m/c:A": 7, "m/new:A": 7}
        self.assertEqual(restricted_partition(old, {"m/old"}), restricted_partition(new, {"m/new"}))
        new["m/b:B"] = 7
        self.assertNotEqual(restricted_partition(old, {"m/old"}), restricted_partition(new, {"m/new"}))

    def test_new_storage_count_does_not_relax_original_flow_limits(self):
        passed = dict(direction_pass=True, instantaneous_target_pass=True, RMS_target_pass=True)
        diagnostics = dict(settled_flow_original_thresholds=[{n:copy.deepcopy(passed)
            for n in ("SMA", "SE_stage2", "SE_stage4")} for _ in range(2)], phase_bounds_pass=True,
            all_fluid_pressure_temperature_domains=[dict(within_actual_property_interpolation_domain=True) for _ in range(51)])
        balance = dict(source_component_identity_max_abs_W=0.,closed_fluid_port_mass_sum_max_abs_kg_s=0.)
        bridge = dict(force_and_displacement_checks_pass=True)
        self.assertTrue(all(mechanism_checks(diagnostics,balance,bridge,[dict(pass_=True)]*6).values()))
        diagnostics["settled_flow_original_thresholds"][0]["SE_stage4"]["RMS_target_pass"] = False
        self.assertFalse(mechanism_checks(diagnostics,balance,bridge,[dict(pass_=True)]*6)["original_flow_and_direction_gates"])
        diagnostics["all_fluid_pressure_temperature_domains"].pop()
        with self.assertRaises(ValueError):
            mechanism_checks(diagnostics,balance,bridge,[dict(pass_=True)]*6)

    def test_new_runner_preserves_frozen_sources_and_is_cold_only(self):
        source = (Path(__file__).parent/"Run_HeatDriveECC_CommonExpansionCold.m").read_text(encoding="utf-8")
        self.assertIn("'LoadInitialState','off'",source)
        self.assertIn("'SaveOperatingPoint','off'",source)
        self.assertNotIn("setInitialState(",source)
        self.assertNotIn("ssc_build(",source)
        self.assertIn("runtime.loaded_project_sources",source)
        self.assertIn("'old_heat_ports_all_adiabatic',true",source)
        self.assertIn("mass_offset_priority','High'",source)
        self.assertIn("live=cellfun(@(r)get_param(r.handle,'Line'),vertices(indices))",source)
        self.assertIn("The complete old conserving wire net must be detached",source)

    def test_temperature_primary_protocol_does_not_reuse_an_old_pressure_energy_constraint(self):
        design = dict(original_SMA_buffer_paths=["m/retired"], temperature_primary_pipe_paths=["m/SMA/pipe"],
                      temperature_primary_chamber_paths=["m/chamber"])
        rows = [dict(path="SMA/pipe/u_I", block_path="m/SMA/pipe", state_name="u_I", priority="High", value=1.),
                dict(path="SMA/pipe/T_I", block_path="m/SMA/pipe", state_name="T_I", priority="Low", value=303.15),
                dict(path="chamber/stored_mass", block_path="m/chamber", state_name="stored_mass", priority="High", value=.002),
                dict(path="chamber/T_I", block_path="m/chamber", state_name="T_I", priority="Low", value=393.15),
                dict(path="SE/u_I", block_path="m/SE", state_name="u_I", priority="High", value=2.)]
        expected = expected_retained_targets(dict(public_targets=rows), design)
        self.assertEqual(expected["SMA/pipe/u_I"]["priority"],"None")
        self.assertEqual(expected["SMA/pipe/T_I"]["priority"],"High")
        self.assertEqual(expected["chamber/stored_mass"]["priority"],"None")
        self.assertEqual(expected["chamber/T_I"]["priority"],"High")
        self.assertEqual(expected["SE/u_I"],rows[-1])
        self.assertEqual(rows[0]["priority"],"High")

    def test_tight_consistency_is_not_permission_to_change_the_integrator(self):
        before = dict(ConsistencyTolSource="GLOBAL",ConsistencyAbsTol=".001",ConsistencyRelTol=".001",ResidualTolerance=".001",
            UseLocalSolver="on",LocalSolverChoice="NE_BACKWARD_EULER_ADVANCER",LocalSolverSampleTime=".001",global_Solver="ode3")
        after = dict(before,ConsistencyTolSource="LOCAL",ConsistencyAbsTol="1e-12",ConsistencyRelTol="1e-9",ResidualTolerance="1e-12")
        record = dict(profile="local_tight",changed_parameters=["ConsistencyTolSource","ConsistencyAbsTol","ConsistencyRelTol","ResidualTolerance"],before=before,after=after)
        check_numerical_profile(record)
        record["after"]["LocalSolverSampleTime"] = ".01"
        with self.assertRaises(ValueError):
            check_numerical_profile(record)

    def test_bounded_initial_resolution_is_derived_not_a_new_seed_gate(self):
        buffers, table = self.fixture()
        p = aggregate(buffers, table, 8e-6)
        validation = dict(max_periodic_endpoint_drift_K=.05,
            max_periodic_same_phase_temperature_drift_K=.05,
            max_periodic_same_phase_temperature_p99_drift_K=.05,
            max_periodic_same_phase_temperature_rms_drift_K=.01)
        budget = initialization_budget(p, table, validation)
        self.assertEqual(budget["temperature_budget_K"], 1e-4)
        self.assertAlmostEqual(budget["expanded_thermal_capacity_J_K"], 808.)
        self.assertAlmostEqual(budget["common_expanded_energy_budget_J"], .0808)
        self.assertFalse(budget["authorizes_long_chain_seed"])
        design = dict(compensator=p, initialization_admission=budget)
        initial = [dict(path="body"+str(k)+"/T_I", unit="K", abs_error=9e-5) for k in range(97)]
        initial.append(dict(path=p["block_name"]+"/stored_mass", unit="kg", abs_error=0.,actual=p["initial_mass_kg"]))
        review = bounded_initial_review(initial, design, np.float64(p["initial_extended_energy_J"]))
        self.assertTrue(json.loads(json.dumps(review,allow_nan=False))["pass_"])
        self.assertTrue(review["pass_"])
        self.assertTrue(review["not_strict_coordinate_equivalence"])
        initial[0]["abs_error"] = 1.01e-4
        self.assertFalse(bounded_initial_review(initial,design,p["initial_extended_energy_J"])["pass_"])
        initial[0]["abs_error"] = 0.
        self.assertFalse(bounded_initial_review(initial,design,p["initial_extended_energy_J"]+.081)["pass_"])
        initial[-1]["abs_error"] = budget["common_mass_budget_kg"]*1.01
        self.assertFalse(bounded_initial_review(initial,design,p["initial_extended_energy_J"])["pass_"])

    def test_options_or_get_param_alone_do_not_prove_saved_solver(self):
        after = dict(Solver="ode3",SolverType="Fixed-step",FixedStep="0.001",SimulationMode="normal")
        record = dict(after=after,old_complete_OP_or_frozen_SLX_modified=False)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"model.slx"
            for solver in ("ode3","ode23t"):
                with zipfile.ZipFile(path,"w") as model:
                    model.writestr("simulink/configSet0.xml",'<Config><P Name="SolverName">'+solver+'</P><P Name="FixedStep">0.001</P></Config>')
                    model.writestr("simulink/blockdiagram.xml",'<Model><P Name="SimulationMode">normal</P></Model>')
                if solver == "ode3":
                    check_actual_numerics(record,after,path)
                    with self.assertRaises(ValueError):
                        check_actual_numerics(record,dict(after,FixedStep=".01"),path)
                else:
                    with self.assertRaises(ValueError):
                        check_actual_numerics(record,after,path)

    def test_bounded_runner_cannot_propagate_diagnostic_checkpoint(self):
        source = (Path(__file__).parent/"Run_HeatDriveECC_CommonExpansionCold.m").read_text(encoding="utf-8")
        self.assertIn("Configure_HeatDriveECC_ActualExecutionNumerics(model,options)",source)
        self.assertIn("result.long_chain_seed_eligible=false",source)
        self.assertNotIn("'SaveState','on'",source)
        self.assertNotIn("'SaveOperatingPoint','on'",source)
        self.assertNotIn("latest_complete_operating_point.mat",source)

    def test_four_stage_budgets_keep_shared_endpoints_without_time_shifts(self):
        np.testing.assert_array_equal(stage_indices([3.5,5.,8.5,10.]),[10000,13500,15000,18500,20000])
        np.testing.assert_array_equal(stage_indices([3.5,5.,8.5,10.],1),[0,3500,5000,8500,10000])
        for invalid in ([3.5,5.,8.5,11.],[3.5,3.5,8.5,10.],[3.50001,5.,8.5,10.]):
            with self.assertRaises(ValueError):
                stage_indices(invalid)


if __name__ == "__main__":
    unittest.main()
