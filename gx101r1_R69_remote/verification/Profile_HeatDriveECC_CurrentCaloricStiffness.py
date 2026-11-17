"""A one-sided observed-state linearization; not a native-network attribution."""
import argparse
import json
from pathlib import Path

import numpy as np
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_CurrentCaloric import packet


def profile(root,output):
    if output.exists():raise FileExistsError('Never overwrite a stiffness observation')
    e,m,t,ys,st=packet(root);index=int(np.argmin(abs(t-13.)));y=ys[index];stage=1
    base=m.evaluate(y,stage)[0];jac=np.zeros((m.size,m.size))
    for k in range(m.size):
        h=np.sqrt(np.finfo(float).eps)*max(abs(y[k]),.01 if m.slices['buffer_mass_change'].start<=k<m.slices['buffer_mass_change'].stop else 1.)
        if any(m.slices[n].start<=k<m.slices[n].stop for n in ('phase_a','phase_r')) and y[k]+h>1:h=-h
        trial=y.copy();trial[k]+=h;jac[:,k]=(m.evaluate(trial,stage)[0]-base)/h
    eigen,vectors=np.linalg.eig(jac);i=int(np.argmin(eigen.real));mode=vectors[:,i]
    groups=sorted((dict(group=k,mode_norm=float(np.linalg.norm(mode[s]))) for k,s in m.slices.items()),key=lambda r:r['mode_norm'],reverse=True)
    result=dict(schema='heatdrive_ecc_current_caloric_stiffness_v1',execution_sha256=sha256(root/'current_caloric_execution.json'),
        source_sha256=sha256(Path(__file__)),observed_time_s=float(t[index]),stage=stage,coordinates=m.size,
        finite_difference='one-sided sqrt(machine eps) dimensional coordinate scale; phase perturbation points inward at the upper bound',
        minimum_real_eigenvalue_s_1=float(eigen.real.min()),maximum_abs_eigenvalue_s_1=float(abs(eigen).max()),
        fastest_linearized_scale_s=float(1/abs(eigen).max()),fast_mode_group_norms=groups,
        original_explicit_accepted_steps=e['accepted_steps'],original_explicit_RHS_evaluations=e['RHS_evaluations'],
        native_Simscape_network_bottleneck_explained=False,material_parameter_or_scientific_gate_changed=False)
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();profile(a.root.resolve(),a.output.resolve())
