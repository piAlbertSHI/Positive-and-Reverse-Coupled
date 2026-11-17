"""Dimensional floating-point parity, not material identification/validation."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CurrentMaterial import frozen_advance


def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def review(folder,output):
    if output.exists():raise FileExistsError('Never overwrite material parity evidence')
    contract=read(folder/'current_caloric_contract.json');inputs=read(folder/'material_parity_inputs.json')
    native=read(folder/'MATLAB_material_parity.json')
    if (native['simulation_or_model_loaded'] or native['complete_state_imported'] or native['production_recovery_allowed']
            or native['inputs_sha256']!=sha256(folder/'material_parity_inputs.json')
            or native['contract_sha256']!=sha256(folder/'current_caloric_contract.json') or len(native['cases'])!=32):
        raise ValueError('Unbound or wrong-scope material witness')
    project=Path(__file__).resolve().parents[2]
    blob=subprocess.check_output(['git','-C',str(project),'show',native['execution_commit']+
        ':gx101r1_R69_remote/verification/Export_HeatDriveECC_CurrentMaterialParity.m'])
    if hashlib.sha256(blob).hexdigest().upper()!=native['producer_sha256']:raise ValueError('Unbound MATLAB producer')
    frozen=Path(__file__).with_name('HeatDriveECC_StableKernelCandidate.m')
    if sha256(frozen)!=native['frozen_material_source_sha256']:raise ValueError('Changed frozen material function')
    eps=np.finfo(float).eps;g=contract['geometry'];a,r=contract['materials']['SMA'],contract['materials']['SE']
    stress_scale=(g['L_a_m']*a['epsilon_T']+g['L_r_m']*r['epsilon_T'])/(g['L_a_m']*(g['S_r_m2']/g['S_a_m2'])/a['E_m_Pa']+g['L_r_m']/r['E_m_Pa'])
    driver_scale=max(a['C_A_Pa_per_K'],a['C_M_Pa_per_K'],r['C_A_Pa_per_K'],r['C_M_Pa_per_K'])*414+stress_scale
    driver_budget=4096*eps*driver_scale
    rate=max(v for k,v in contract['kinetics'].items() if k.startswith('rate_'))
    rate_budget=rate*driver_budget/min(contract['kinetics']['drive_width_a_Pa'],contract['kinetics']['drive_width_r_Pa'])+2048*eps*rate
    heat=[]
    for m,suffix in (('SMA','a'),('SE','r')):
        material=contract['materials'][m]
        scale=contract['solid_mass_kg'][m]/21*material['Delta_h_J_per_kg']/.001
        scale+=stress_scale*material['epsilon_T']*g['S_'+suffix+'_m2']*g['L_'+suffix+'_m']/21/.001
        heat.append(4096*eps*scale)
    names=('SMA_heat_W','SE_heat_W','SMA_phase','SE_phase','SMA_stress_Pa','SE_stress_Pa','SMA_strain','SE_strain','SMA_drive_Pa','SE_drive_Pa','SMA_rate_s-1','SE_rate_s-1')
    budgets=[*heat,2048*eps,2048*eps,2048*eps*stress_scale,2048*eps*stress_scale,2048*eps,2048*eps,driver_budget,driver_budget,rate_budget,rate_budget]
    maxima=np.zeros(12);clamps=0;stages=[]
    for fixture,observed in zip(inputs['cases'],native['cases']):
        if fixture['stage']!=observed['stage']:raise ValueError('Phase-stage fixture changed')
        actual,count=frozen_advance(fixture['input'],contract);expected=np.asarray(observed['output']).reshape(-1)
        if expected.shape!=(252,) or not np.isfinite(expected).all():raise ValueError('Wrong native material output')
        maxima=np.maximum(maxima,np.max(abs(actual-expected).reshape(12,21),axis=1));clamps+=count;stages.append(fixture['stage'])
    if {s:stages.count(s) for s in set(stages)}!={s:8 for s in (1,2,3,4)}:raise ValueError('Missing a material direction fixture')
    rows=[dict(group=n,max_abs_error=float(x),dimensional_roundoff_budget=float(b),pass_=bool(x<=b)) for n,x,b in zip(names,maxima,budgets)]
    result=dict(schema='heatdrive_ecc_current_material_parity_review_v1',native_execution_commit=native['execution_commit'],
        contract_path=str(folder/'current_caloric_contract.json'),contract_sha256=sha256(folder/'current_caloric_contract.json'),
        inputs_sha256=sha256(folder/'material_parity_inputs.json'),native_outputs_sha256=sha256(folder/'MATLAB_material_parity.json'),
        analysis_sha256=sha256(Path(__file__)),oracle_sha256=sha256(Path(__file__).with_name('Reference_HeatDriveECC_CurrentMaterial.py')),
        cases=32,groups=rows,oracle_clamp_activations=clamps,
        parity_pass=all(r['pass_'] for r in rows) and clamps==0,
        parity_scope='Frozen-temperature 1ms/32-substep current reduced material kernel; independent coupled time integration still differs',
        budgets_are_not_new_scientific_or_material_acceptance_limits=True,
        MAS_parameters_identified=False,full_hydraulic_or_material_validation=False,production_recovery_allowed=False)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(dict(output=str(output),parity_pass=result['parity_pass'],clamps=clamps,groups=rows)))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--folder',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();r=review(a.folder.resolve(),a.output.resolve())
    if not r['parity_pass']:raise SystemExit(1)
