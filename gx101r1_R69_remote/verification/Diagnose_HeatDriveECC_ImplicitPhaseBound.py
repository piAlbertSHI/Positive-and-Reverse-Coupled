"""Analytic directional phase limit: diagnose numerical overshoot, not fit material."""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.integrate import BDF,Radau
from Audit_HeatDriveECC_SegmentedEvidence import sha256


def diagnose(output):
    if output.exists():raise FileExistsError('Never overwrite an implicit-bound diagnostic')
    rows=[]
    for method in (BDF,Radau):
        for target,initial in ((1.,0.),(0.,1.)):
            solver=method(lambda t,y:2000*(target-y),0.,np.array([initial]),.25,first_step=1e-6,
                max_step=.005,rtol=1e-8,atol=1e-11,jac=np.array([[-2000.]]))
            low,high=initial,initial;steps=0
            while solver.status=='running':
                solver.step();steps+=1;low=min(low,float(solver.y[0]));high=max(high,float(solver.y[0]))
            rows.append(dict(method=method.__name__,target=target,minimum=low,maximum=high,steps=steps,
                original_phase_interval_budget_pass=low>=-1e-10 and high<=1+1e-10))
    result=dict(schema='heatdrive_ecc_implicit_phase_bound_diagnosis_v1',source_sha256=sha256(Path(__file__)),
        equation='dx/dt=2000*(target-x), target in {0,1}; exact solution remains in [0,1]',
        original_phase_budget=[-1e-10,1+1e-10],cases=rows,
        scalar_test_is_not_a_coupled_material_or_positivity_proof=True)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);a=p.parse_args();diagnose(a.output.resolve())
