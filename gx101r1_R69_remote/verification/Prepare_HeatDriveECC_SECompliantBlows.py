"""Size a passive SE pressure accommodation without fitting flow or Table 4."""
import argparse
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SEPistonInstallation import density_at
from Review_HeatDriveECC_SESharedPistonFixture import PLAN
from Run_HeatDriveECC_MechanicalMatrix import read, write
from Run_HeatDriveECC_ReservoirBracket import verified


AUDIT = PLAN.parents[1]/'outputs_storage_audit'
FIXTURE = AUDIT/'SE_shared_piston_20261118'
PREFLIGHT_SHA = 'D76A9F0D3AC57CB158C6D9163C759B814F661CE673F71BB91AAF6DA41ADD98D2'


def minimum_compliance(eos, temperatures, initial_pressures, volumes, masses, corridor, excursion):
    low, high = corridor
    if not np.all((low < initial_pressures) & (initial_pressures < high)) or excursion <= 0.:
        raise ValueError('Need two positive pressure margins and independent temperature excursions')
    warm_volume = masses/density_at(eos, temperatures+excursion, high)
    cool_volume = masses/density_at(eos, temperatures-excursion, low)
    return np.maximum.reduce((np.zeros_like(masses), (warm_volume-volumes)/(high-initial_pressures),
                              (volumes-cool_volume)/(initial_pressures-low)))


def charge(masses, volumes, rho, area, dead, stroke, travel):
    parts = []
    for initial in (0.,travel):
        cylinder = dead+area*np.array([stroke-initial,initial])
        compensation = volumes-cylinder
        if np.any(compensation <= 0.) or not np.allclose((cylinder+compensation)*rho,masses,atol=1e-15,rtol=0):
            raise ValueError('Split does not retain the old initial liquid stock')
        parts.append(compensation.tolist())
    return parts


def prepare(output):
    geometry_plan = read(PLAN)
    source = Path(geometry_plan['source_root'])
    old = verified(source/'common_expansion_execution.json',geometry_plan['source_execution_sha256'])
    preflight = verified(FIXTURE/'installation_verified/native_installation_preflight.json',PREFLIGHT_SHA)
    graph_review_path = FIXTURE/'verified_readback/piston_fixture_review.json'
    graph = verified(graph_review_path,preflight['fixture_readback_sha256'])['graph_bridge']
    cv = verified(source/'CV_contract.json',geometry_plan['source_CV_contract_sha256'])
    fluid = next(x['parameters'] for x in cv['settings_tables'] if x['block_path']==preflight['fluid_settings_block'])
    lookup = energy_tables(fluid)['rho']
    options_path = source/'CV_options.mat'
    assert sha256(options_path)==geometry_plan['source_options_sha256']
    o = loadmat(options_path,simplify_cells=True,variable_names=['options'])['options']
    design = verified(Path(old['design_file']),old['design_sha256'])
    runtime_path = Path(design['source_epoch'])/'state_interface_roundtrip.json'
    runtime = verified(runtime_path,design['source_runtime_sha256'])
    construction = verified(Path(design['construction_path']),design['construction_sha256'])
    stocks = preflight['stock']
    pressure = np.array([x['old_face_pressure_Pa'] for x in stocks])
    temperatures = np.array([x['temperature_K'] for x in stocks])
    volumes = np.array([x['initial_volume_at_old_face_pressure_m3'] for x in stocks])
    mass = np.array([x['mass_kg'] for x in stocks])
    rho = density_at(lookup, temperatures, pressure)
    excursion, design_margin = 5., 1.25
    corridor = (600000.,4000000.)
    minimum = minimum_compliance(lookup,temperatures,pressure,volumes,mass,corridor,excursion)
    c = design_margin*minimum
    assert np.all(c > 0.)
    area = geometry_plan['fixture_piston_area_m2']
    d = float(o['geometry']['se_fluid_void_volume_m3'])
    stroke = float(o['geometry']['se_utilization']*d/area)
    duration = 1.5
    enable, stop, ramp = .11, 1.49, .10
    nominal = float(o['branch']['m_dot_se_the_kg_per_s'])
    assert o['branch']['m_dot_se_chex_kg_per_s']==nominal and o['simulation']['fixed_step_s']==.001
    speed = nominal/(float(rho.mean())*area)
    travel = speed*(stop-enable-ramp)
    assert 0. < travel < stroke
    charge_volumes = charge(mass,volumes,rho,area,d,stroke,travel)
    all_pressure_limits = lookup.grid[1][[0,-1]]
    for v in charge_volumes:
        assert np.all(v+c*(all_pressure_limits[0]-pressure)>0.)
    val = o['validation']
    record = dict(schema='ecc_native_SE_passive_compliant_blows_v1',
        source_root=str(source), source_model_sha256=geometry_plan['source_model_sha256'],
        source_TL_sha256=geometry_plan['source_TL_topology_sha256'], source_options_sha256=geometry_plan['source_options_sha256'],
        source_targets_sha256=preflight['cold_public_targets_sha256'], source_execution_sha256=geometry_plan['source_execution_sha256'],
        source_runtime_path=str(runtime_path), source_runtime_sha256=design['source_runtime_sha256'],
        original_sources=runtime['loaded_project_sources'], workspace_path=runtime['base_workspace']['path'],
        workspace_sha256=runtime['base_workspace']['sha256'], component_dependencies=construction['source_components'],
        fixture_preflight_sha256=PREFLIGHT_SHA, old_wire_plan=graph['proposed_interfaces'], fluid_settings=fluid,
        pressure_domains_Pa=all_pressure_limits.tolist(), design_corridor_Pa=corridor,
        sizing_temperature_excursion_per_side_K=excursion, design_capacity_factor=design_margin,
        minimum_compliance_m3_Pa=minimum.tolist(), compliance_m3_Pa=c.tolist(),
        initial_pressure_Pa=pressure.tolist(), initial_temperature_K=temperatures.tolist(), initial_mass_kg=mass.tolist(),
        initial_fluid_volume_m3=volumes.tolist(), old_auxiliary_capacity_J_K=[x['separate_old_auxiliary_heat_capacity_J_K'] for x in stocks],
        piston_area_m2=area, cylinder_dead_volume_m3=d, physical_maximum_stroke_m=stroke,
        port_area_m2=float(o['branch']['se_pipe_flow_area_m2']), geometric_full_sweep_m3=area*stroke,
        request_speed_m_s=speed, request_travel_m=travel, request_sweep_m3=area*travel,
        request_window_in_stage_s=[enable,stop], request_ramp_s=ramp, nominal_mass_rate_kg_s=nominal,
        model_installed_valve_open_min=.999, other_route_max=.001, step_s=.001,
        flow_readback=dict(settled_start_s=float(val['se_settled_guard_s'])+.001,
            settled_end_s=duration-float(o['branch']['stage_command_ramp_s']),
            instant_relative_error_limit=float(val['max_se_settled_flow_relative_error'])),
        cases=[dict(stage=stage,start_s=t0,stop_s=t0+duration, direction=sign,
                    x_start_m=x,charged_compliance_volume_m3=v)
               for stage,t0,sign,x,v in zip((2,4),(3.5,8.5),(1,-1),(0.,travel),charge_volumes)],
        work_definition='U=M*u+C_aux*(T-T0)+C*p^2/2; dU=enthalpy+heat+shaft work, with C*p_dot=elastic volume rate',
        initial_boundary_changes='Cold public targets retained outside retired SE buffers. Separate stocks and compliant elastic energy; no state transfer between blows.',
        explicitly_not_full_stroke_or_full_cycle=True, production_recovery_allowed=False, long_chain_seed_eligible=False)
    output.parent.mkdir(parents=True,exist_ok=True)
    write(output,record)
    print(dict(compliance_mL_MPa=(c*1e12).tolist(), requested_sweep_mL=1e6*area*travel,
               max_sweep_mL=1e6*area*stroke, output_sha256=sha256(output)))


def explicit_start(rejected, digest, output):
    from Review_HeatDriveECC_SECompliantBlows import PLAN_SHA, predicted_cold_energies

    plan = verified(AUDIT/'SE_compliant_blows_20261118/preregistered_plan.json',PLAN_SHA)
    review = verified(rejected,digest)
    if (review['plan_sha256'] != PLAN_SHA or review['both_local_stage_probes_admitted']
            or [c['stage'] for c in review['cases']] != [2,4]):
        raise ValueError('Require the recorded initialization rejection')
    defaults = np.asarray([[s['initial']['total_energy_J']['actual'] for s in r['side_ledgers']]
                           for r in review['cases']])
    np.testing.assert_allclose(defaults,np.broadcast_to([8000.,18000.],defaults.shape),atol=1e-5,rtol=0.)
    record = dict(schema='ecc_SE_explicit_extensive_cold_init_and_blocked_witness_v1',
        geometry_plan_sha256=PLAN_SHA, predecessor_rejected_review_sha256=digest,
        initial_total_energy_J=predicted_cold_energies(plan).tolist(),
        default_energy_readback_previous_J=defaults.tolist(),
        primary_targets='Only the two mass offsets, the two finite total energy stores and shaft position are high priority.',
        temperature_pressure_solved_by_same_EOS=True, independent_stocks_initialized_from_public_thermodynamic_coordinates=True,
        original_active_motion_unchanged=True, blocked_request_window_in_stage_s=[.020,.045],
        blocked_request_ramp_s=.005, blocked_request_fraction_of_nominal_speed=.1,
        no_state_transfer=True, full_cycle_gate_released=False, Table4_eligible=False)
    write(output,record)
    print(dict(energies_J=record['initial_total_energy_J'],spec_sha256=sha256(output)))


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--from-rejected-review',type=Path)
    p.add_argument('--rejected-review-sha256')
    args = p.parse_args()
    if args.from_rejected_review:
        explicit_start(args.from_rejected_review,args.rejected_review_sha256,args.output)
    else:
        prepare(args.output)
