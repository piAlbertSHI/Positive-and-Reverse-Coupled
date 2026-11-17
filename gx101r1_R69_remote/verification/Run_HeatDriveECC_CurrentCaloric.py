"""Reuse the existing coupled integrator on the explicitly adapted cold graph."""
import argparse
import json
from pathlib import Path
import platform
import subprocess
import time
import traceback

import numpy as np
import scipy

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid
from Reference_HeatDriveECC_CurrentCaloric import CurrentCaloricCycle
from Run_HeatDriveECC_CaloricCycle import simulate


def reconstruct(contract):
    fluids={m:CaloricFluid(r['temperature_K'],r['cp_J_kgK'],r['conductivity_W_mK'],r['fixed_density_kg_m3'],r['reference_temperature_K'])
        for m,r in contract['fluid_caloric_contracts'].items()}
    return CurrentCaloricCycle(contract,fluids)


def run(contract_path,material_review,output,cycles,max_step):
    if output.exists():raise FileExistsError('Never overwrite a current caloric trial')
    c=json.loads(contract_path.read_text(encoding='utf-8-sig'));p=json.loads(material_review.read_text(encoding='utf-8-sig'))
    if not p['parity_pass'] or p['contract_sha256']!=sha256(contract_path):raise ValueError('Current material parity is missing')
    for path,expected in c['input_sha256'].items():
        if sha256(Path(path))!=expected:raise ValueError('Changed cold construction input')
    if cycles not in (2,20) or not 0<max_step<=.005:raise ValueError('Unexpected independent cold trial')
    model=reconstruct(c);output.mkdir(parents=True)
    names=['Run_HeatDriveECC_CurrentCaloric.py','Reference_HeatDriveECC_CurrentCaloric.py','Run_HeatDriveECC_CaloricCycle.py',
        'Reference_HeatDriveECC_CaloricCoupling.py','Reference_HeatDriveECC_ConservativeTransport.py','Reference_HeatDriveECC_CompensatedBS3.py']
    record=dict(schema='heatdrive_ecc_current_caloric_execution_v1',collection_complete=False,
        execution_commit=subprocess.check_output(['git','-C',str(Path(__file__).resolve().parents[2]),'rev-parse','HEAD'],text=True).strip(),
        source_sha256={name:sha256(Path(__file__).with_name(name)) for name in names},contract_path=str(contract_path),
        contract_sha256=sha256(contract_path),material_review_path=str(material_review),material_review_sha256=sha256(material_review),
        runtime=dict(python=platform.python_version(),numpy=np.__version__,scipy=scipy.__version__),
        requested_cycles=cycles,max_step_s=max_step,actual_rtol=1e-8,network_contract=c,
        coordinate_slices={k:[s.start,s.stop] for k,s in model.slices.items()},
        complete_state_imported=False,checkpoint_saved=False,full_step_history_saved=False,
        full_EOS_or_native_Pipe_heat_law_equivalence_claimed=False,all_mechanism_gates_evaluated=False,
        production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False)
    def write(name,value):
        path=output/name
        if path.exists():raise FileExistsError('Never overwrite trial metadata')
        path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    write('current_caloric_plan.json',record);wall=time.perf_counter()
    try:
        with (output/'completed_stage_observations.jsonl').open('x',encoding='utf-8') as stream:
            def stage_sink(row):stream.write(json.dumps(row,allow_nan=False)+'\n');stream.flush()
            profiles,result=simulate(model,cycles,max_step,1e-8,stage_sink)
        raw=output/'selected_current_profiles.npz';np.savez_compressed(raw,**profiles)
        record.update(result,collection_complete=True,wall_seconds=time.perf_counter()-wall,
            raw=dict(file=raw.name,sha256=sha256(raw),bytes=raw.stat().st_size))
        write('current_caloric_execution.json',record)
        print(json.dumps(dict(collection_complete=True,cycles=cycles,wall_seconds=record['wall_seconds'],raw_bytes=raw.stat().st_size,
            numerical_residuals=result['maximum_online_numerical_residuals'],output=str(output),production_recovery_allowed=False)))
    except Exception:
        record.update(error_traceback=traceback.format_exc(),wall_seconds=time.perf_counter()-wall)
        write('FAILED_DO_NOT_RESUME.json',record);raise


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('contract','material-review','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--cycles',type=int,choices=(2,20),required=True);p.add_argument('--max-step',type=float,default=.005)
    a=p.parse_args();run(a.contract.resolve(),a.material_review.resolve(),a.output.resolve(),a.cycles,a.max_step)
