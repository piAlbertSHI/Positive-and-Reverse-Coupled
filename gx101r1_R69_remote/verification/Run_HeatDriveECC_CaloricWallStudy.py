"""Isolate two bed heat-transfer closures at one held cold source and fixed flow."""
import argparse
import copy
import json
from pathlib import Path
import time
import traceback

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_CaloricCheckpoint import execution_provenance, read_checkpoint
from HeatDriveECC_ConvectiveWall import CompiledWall, ReferenceWall, source_transport_tables
from HeatDriveECC_ProgrammedReservoir import CompiledCaloric
from Run_HeatDriveECC_CaloricSpatialStudy import (arm, cold_face_residual, manufactured_state, require_budgets, rhs_errors)
from Run_HeatDriveECC_ReservoirBracket import ROOT, EXTRA_SOURCES, verified
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import read, write


PLAN = Path(__file__).with_name('caloric_wall_plan_20261118.json')
ROUTE = ROOT/'outputs_storage_audit/caloric_wall_intervention_20261118/native_losses/route_loss_review.json'


def build_cases(cold, properties, plan):
    models = {}
    for name, mask in plan['arms']:
        c = copy.deepcopy(cold)
        c['wall_intervention'] = dict(active_mask=mask, properties=properties, upstream='MC actual advective face',
            model='finite_NTU_inlet_film_plus_radial_conduction', surface_and_contact_changed=False,
            native_EOS_equivalence=False)
        models[name]=reconstruct(c)
    return models


def factors(results):
    metrics = ('Eq9_outlet_lift_K','Eq10_SCP_W_g','caloric_advective_W','cold_source_boundary_W','source_net_heat_W')
    out={}
    for k in metrics:
        base, a, b, both = (results[name]['metric_window'][k] for name in ('local_MC42','SMA_wall','SE_wall','both_walls'))
        out[k]=dict(reference=base,SMA_only_minus_reference=a-base,SE_only_minus_reference=b-base,
            both_minus_reference=both-base,SMA_main_effect=((a-base)+(both-b))/2.,SE_main_effect=((b-base)+(both-a))/2.,
            interaction_difference_in_differences=both-a-b+base)
    return out


def qualify_rhs(cold, models, old_dll, dll, limits, observations):
    prior, unmodified = CompiledCaloric(cold,old_dll),CompiledCaloric(cold,dll)
    original_error = dict.fromkeys(('rhs_energy_W','rhs_phase_per_s','rhs_mass_kg_s'),0.)
    for value in observations[-201:]:
        for stage in (1,2,3,4):
            error=rhs_errors(cold,prior.evaluate(value,stage,0.),unmodified.evaluate(value,stage,0.))
            for k,v in error.items(): original_error[k]=max(original_error[k],v)
    require_budgets(original_error,limits)
    proof={}
    for name,model in models.items():
        k, r = CompiledWall(model,dll), ReferenceWall(model)
        cold_state = model.initial_state(); physical=manufactured_state(model)
        np.testing.assert_array_equal(cold_state,cold.initial_state())
        errors = []
        for y in (cold_state,physical,*observations[-201::40]):
            for stage in (1,2,3,4):
                d = k.evaluate(y,stage,0.); expected = r.evaluate(y,stage,0.)
                e = rhs_errors(model,d,expected);e['cold_face_CV_W']=abs(cold_face_residual(model,y,d,stage))
                require_budgets(e,limits);errors.append(e)
        proof[name]={'checked_state_stage_pairs':len(errors),'maximum':{k:max(row[k] for row in errors) for k in errors[0]}}
    return dict(legacy_MC42_evaluator_max_abs=original_error,independent_wall_equation_comparisons=proof,
        no_observation_used_as_warm_state=True)


def run(output, build_path, digest):
    plan = read(PLAN); plan_sha = sha256(PLAN)
    provenance=execution_provenance(extra=(*EXTRA_SOURCES,Path(__file__).name,PLAN.name,
        'Run_HeatDriveECC_CaloricSpatialStudy.py','HeatDriveECC_ConvectiveWall.py','Run_HeatDriveECC_ReservoirBracket.py',
        'Prepare_HeatDriveECC_CaloricBoundaryPoint.py','Review_HeatDriveECC_NativeRouteLoss.py'))
    baseline_root=Path(plan['baseline_root']); cold=verified(baseline_root/'cold_contract.json',plan['baseline_cold_contract_sha256'])
    baseline=verified(baseline_root/'arm_execution.json',plan['baseline_execution_sha256'])
    if cold['cold_reservoir_K']!=plan['fixed_Tc_K'] or not baseline['thermal_periodic_ten_cycle_subset']:
        raise ValueError('Wrong periodic fixed-Tc baseline')
    source=Path(plan['native_settings_model']); previous=Path(plan['baseline_DLL']); build=verified(build_path,digest); dll=Path(build['dll'])
    for path,expect in ((Path(baseline['bounded_observations']['path']),baseline['bounded_observations']['sha256']),
            (source,plan['native_settings_model_sha256']),(previous,plan['baseline_DLL_sha256']),
            (dll,build['dll_sha256']),(ROUTE,plan['route_loss_review_sha256'])):
        if sha256(path)!=expect: raise ValueError('Changed physical input or evaluator: '+str(path))
    if build['source_sha256']!=provenance['source_sha256']['HeatDriveECC_CaloricKernel.cpp']:
        raise ValueError('Expected exact committed accelerator')
    control=reconstruct(cold); cp=baseline['latest_checkpoint']
    original,_=read_checkpoint(Path(cp['path']),control,baseline['arm_contract_sha256'],cp['sha256'])
    with np.load(baseline['bounded_observations']['path'],allow_pickle=False) as packet:
        evidence=packet['diagnostic_coordinates_NOT_OP'].copy()
    np.testing.assert_array_equal(original['state'],evidence[-1])
    models=build_cases(cold,source_transport_tables(source,control),plan)
    output.mkdir();started=time.perf_counter();results={'local_MC42':baseline};failures={}
    try:
        proof=qualify_rhs(control,models,previous,dll,plan['qualification'],evidence)
        write(output/'wall_preflight.json',dict(**provenance,**proof,plan_sha256=plan_sha,build_sha256=digest))
        for name,model in models.items():
            try:
                results[name]=arm(output/name,model,dll,digest,plan,plan_sha,provenance,name=='both_walls',
                    factory=CompiledWall,reference_factory=ReferenceWall)
            except Exception as error:
                failures[name]=repr(error)
                journal=output/name/'cycles.jsonl'
                if name=='both_walls' and (not journal.is_file() or not journal.stat().st_size): raise
    except Exception:
        write(output/'FAILED_WALL_STUDY_DO_NOT_PROPAGATE.json',dict(traceback=traceback.format_exc(),failures=failures))
        raise
    complete=not failures and len(results)==4 and all(row['thermal_periodic_ten_cycle_subset'] for row in results.values())
    record=dict(schema='heatdrive_ecc_MC42_bed_wall_execution_v1',**provenance,plan_sha256=plan_sha,build_sha256=digest,
        compiled_dll_sha256=build['dll_sha256'],arm_results=results,all_wall_thermal_test_arms_complete=complete,
        fixed_Tc_K=plan['fixed_Tc_K'],comparative_effects=factors(results) if complete else None,
        prior_states_imported=False,production_recovery_allowed=False,Table4_reproduction_claim=False,
        wall_seconds=time.perf_counter()-started,failures=failures)
    path=output/'wall_execution.json';write(path,record)
    print(json.dumps(dict(path=str(path),sha256=sha256(path),wall_seconds=record['wall_seconds'],
        cycles={k:v['completed_cycles'] for k,v in results.items()},failures=failures,complete=complete)))
    return 0 if complete else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--build',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    a=parser.parse_args();raise SystemExit(run(a.output,a.build,a.sha256))
