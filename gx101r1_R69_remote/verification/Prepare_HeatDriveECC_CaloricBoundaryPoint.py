"""Attribute actual water heat and seal one cold reservoir-boundary diagnostic."""
import argparse
import copy
import csv
import json
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, fingerprint
from Review_HeatDriveECC_CurrentCaloric import temperatures
from Run_HeatDriveECC_CurrentCaloric import reconstruct, material_scope_matches
from Run_HeatDriveECC_MechanicalMatrix import read, write


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
BASE_SHA = 'CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3'
STEADY = ROOT/'outputs_storage_audit/caloric_restart_steady_20261117/round_storage_closeout/se21_fixed_cold_caloric_steady_fromC51_20261117_r2/continuation_execution.json'
STEADY_SHA = '4C9B7D13E2EE28756511281C0E998BF52F95B973A2D2E0BDA131EC4CEF075A84'
RAW = Path('<local-path>')
RAW_SHA = 'CE293B8B6D08279A2F116861A4F4832225A8EB32B50BDB57408FF95484110344'
MATERIAL = ROOT/'outputs_storage_audit/current_caloric_alignment_20261117/material_parity_review_r1.json'
MATERIAL_SHA = 'AC22B49EF179AFF1718B0E10F5FFC0369A58B76B30B2FA6EE343049ED83EDCD4'


def cold_role(group, cell):
    return group in ('bed_r', 'chex') or (group == 'buffer_H' and cell == 2) or (group == 'bus_E' and cell in (2, 3))


def ambient_cold_contract(base):
    if base.get('cold_boundary_mode') != 'fixed_reservoir_temperature':
        raise ValueError('Require the explicit fixed-reservoir source, not a free-cold trial')
    result = copy.deepcopy(base); target = base['ambient_K']
    result['cold_reservoir_K'] = target
    initial = result['initial']
    initial['fluid_T_K']['bed_r'] = [target]*result['nodes']
    initial['fluid_T_K']['chex'] = [target]
    initial['buffer_T_K'][2] = target
    initial['bus_T_K'][2:4] = [target, target]
    for row in result['native_storage_mapping']:
        if cold_role(row['reference_group'], row['reference_cell']): row['temperature_target_K'] = target
    return result


def invariant_projection(contract):
    result = copy.deepcopy(contract)
    result['cold_reservoir_K'] = None
    for group in ('bed_r', 'chex'): result['initial']['fluid_T_K'][group] = None
    result['initial']['buffer_T_K'][2] = None
    result['initial']['bus_T_K'][2:4] = [None, None]
    for row in result['native_storage_mapping']:
        if cold_role(row['reference_group'], row['reference_cell']): row['temperature_target_K'] = None
    return result


def validate_family(base, candidate):
    if (invariant_projection(base) != invariant_projection(candidate)
            or candidate != ambient_cold_contract(base)):
        raise ValueError('Only the declared ambient cold-reservoir/initial-temperature case is authorized')
    model = reconstruct(candidate)
    declared = np.array([row['temperature_target_K'] for row in candidate['native_storage_mapping']])
    error = float(abs(temperatures(model, model.unpack(model.initial_state()))-declared).max())
    if error > 1e-10: raise ValueError('Actual cold construction does not match all declared temperatures')
    return model, error


def inventory_attribution(base):
    if sha256(RAW) != RAW_SHA: raise ValueError('Changed C92 actual endpoint evidence')
    model = reconstruct(base); s = model.slices
    with np.load(RAW, allow_pickle=False) as data:
        times = data['time_s']; coordinates = data['diagnostic_coordinates_NOT_OP']
    def at(clock):
        indices = np.flatnonzero(times == clock)
        if len(indices) != 1: raise ValueError('Require a unique actual stage endpoint')
        return coordinates[indices[0]]
    rows = []
    for cycle in range(83, 93):
        delta = at((cycle-1)*10.+5.)-at((cycle-1)*10.)
        row = dict(cycle=cycle, SMA_bed_water_J=float(delta[s['bed_a']].sum()),
            SHEX_water_J=float(delta[s['shex']].sum()),
            pressure_chamber_water_J=float(delta[s['water_chambers']][0]),
            return_chamber_water_J=float(delta[s['water_chambers']][1]),
            water_side_compensator_J=float(delta[s['buffer_H']][0]))
        row['water_total_J'] = sum(value for key, value in row.items() if key != 'cycle')
        rows.append(row)
    mean = {key: float(np.mean([row[key] for row in rows])) for key in rows[0] if key != 'cycle'}
    names = [row['native_path'] for row in base['native_storage_mapping']]
    if len(names) != len(set(names)): raise ValueError('Duplicate native body attribution')
    items = []
    for group in ('bed_a', 'bed_r', 'shex', 'hhex_a', 'hhex_r', 'chex'):
        item = base['fluid_components'][group]
        mapped = sum(row['mass_kg'] for row in base['native_storage_mapping'] if row['reference_group'] == group)
        if abs(mapped-item['fixed_mass_kg']) > 1e-15: raise ValueError('Mapped mass was duplicated or dropped')
        nominal_geometry_mass = base['fluid_caloric_contracts'][item['fluid']]['fixed_density_kg_m3']*item['area_m2']*item['length_m']
        items.append(dict(group=group, mapped_mass_kg=mapped, contract_fixed_mass_kg=item['fixed_mass_kg'],
            geometric_mass_at_caloric_reference_density_kg=nominal_geometry_mass,
            mapped_over_geometric_mass=mapped/nominal_geometry_mass,
            mass_basis='Saved native nominal pipe mass, not recomputed rho_ref*V; retain the declared difference'))
    volumes = {material: base['fluid_components'][group]['area_m2']/base['geometry'][area]
        for material, group, area in (('SMA', 'bed_a', 'S_a_m2'), ('SE', 'bed_r', 'S_r_m2'))}
    return rows, dict(actual_cycles=[83, 92], actual_heating_span_s=5., means_J=mean,
        mapped_bodies=len(names), duplicate_native_paths=0, fluid_masses=items,
        fluid_over_solid_volume_ratios=volumes, state_or_mass_correction_applied=False,
        conclusions=[
            'Water heating is dominated by the bed, not duplicate paths or a through-flow SMA buffer',
            'The two actual connecting-chamber contributions are separate physical bodies, not duplicate copies',
            'The caloric rho_ref versus saved native nominal mass discrepancy is explicit; it is not silently repaired or attributed to the full SCP gap',
            'Large water heat allocation alone does not establish an inventory error or justify changing published porosity'])


def prepare(output):
    if output.exists(): raise FileExistsError('Never replace a boundary-point input epoch')
    for path, expected in ((BASE, BASE_SHA), (STEADY, STEADY_SHA), (MATERIAL, MATERIAL_SHA)):
        if sha256(path) != expected: raise ValueError('Changed frozen construction input')
    base, parent = read(BASE), read(STEADY)
    if any(parent['source_sha256'][name] != digest for name, digest in fingerprint().items()):
        raise ValueError('The frozen physical/integrator epoch changed')
    candidate = ambient_cold_contract(base); model, initial_error = validate_family(base, candidate)
    if not material_scope_matches(candidate, BASE, read(MATERIAL)):
        raise ValueError('The bounded material implementation parity does not cover this family')
    rows, attribution = inventory_attribution(base)
    provenance = execution_provenance((Path(__file__).name, 'Review_HeatDriveECC_CurrentCaloric.py'))
    output.mkdir(parents=True)
    contract_path = output/'ambient_Tc_contract.json'; write(contract_path, candidate)
    with (output/'C92_water_inventory_heat.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    record = dict(schema='heatdrive_ecc_caloric_ambient_boundary_point_plan_v1', **provenance,
        collection_complete=True, contract_path=str(contract_path), contract_sha256=sha256(contract_path),
        base_contract_path=str(BASE), base_contract_sha256=BASE_SHA,
        C92_evidence=dict(execution_path=str(STEADY), execution_sha256=STEADY_SHA, raw_path=str(RAW), raw_sha256=RAW_SHA),
        material_review_path=str(MATERIAL), material_review_sha256=MATERIAL_SHA,
        target_reservoir_K=candidate['cold_reservoir_K'], target_selected_from='The same unchanged ambient_K, not a fit to Table4 SCP',
        diagnostic='Common-physics cold-reservoir point at equal reservoir temperatures; actual Eq9 outlet lift must still be measured',
        no_C200_or_C92_state_import=True, only_declared_cold_initial_temperature_roles_changed=True,
        all_97_declared_initial_temperatures_max_error_K=initial_error,
        physical_geometry_masses_fluids_transport_kinetics_and_timing_unchanged=True,
        inventory_attribution=attribution, min_cycles=20, max_cycles=120,
        stop_rule='At least C20 and ten consecutive original thermal periodic pairs, otherwise bounded C120',
        checkpoint_policy='Only the latest verified whole-cycle 150 coordinates plus all numerical low parts and history; atomic replacement, no full history',
        numerical_policy=dict(max_step_s=.005, rtol=1e-8, dimensioned_atol='The unchanged core driver'),
        scientific_budgets=dict(energy_J=1e-8, SE_mass_kg=1e-15, phase_interval=[-1e-10, 1+1e-10]),
        gate_applicability=dict(thermal_graph='evaluated at every accepted step and saved cycle',
            pressure_piston_pump_and_full_EOS='not represented: no pass or failure claim for this caloric diagnostic',
            material_identification='not established; same restricted law, not newly identified Qian kinetics',
            Table4_endpoints='not established: equal reservoir temperatures are not proof of zero outlet lift'),
        full_EOS_equivalence=False, production_recovery_allowed=False,
        qualified_outer_solve_allowed=False, paired_Table4_reproduction_claim=False)
    write(output/'boundary_point_plan.json', record)
    print(json.dumps(dict(output=str(output), plan_sha256=sha256(output/'boundary_point_plan.json'),
        contract_sha256=record['contract_sha256'], target_reservoir_K=record['target_reservoir_K'],
        water_heat_means_J=attribution['means_J'], full_Table4_claim=False)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--output', type=Path, required=True)
    prepare(p.parse_args().output.resolve())
