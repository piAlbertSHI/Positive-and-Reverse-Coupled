"""Separate temperature and pressure effects at matched connector volumes."""
import argparse
import json
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Review_HeatDriveECC_SMARoutedColdProbe import read_trace
from Review_HeatDriveECC_SMARoutedCycle import observed
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMAPlacementNative import FLOW_ORDER, MODEL, sealed_execution
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record


TICKS = np.array([0,3500,5000,8500,10000])


def analyze(reference, output):
    rec=record(reference)
    fail=record(rec['failed_readback_result']);b=record(fail['inputs'])
    old=record(b['original_execution'])
    root=Path(rec['execution']['path']).resolve().parent
    native=sealed_execution(fail,b,root)
    proof=record(rec['readback'])
    if not (rec['scope_pass'] and proof['bounded_scope_pass'] and rec['additional_simulation_calls']==0
            and output.parent==Path(reference['path']).parent):
        raise ValueError('Require the exact completed and independently admitted cold contrast')
    old_group=observed(Path(b['original_execution']['path']).parent,old['packets']['storage'])
    new_group=observed(root,native['packets']['storage'])
    t=np.arange(TICKS[-1]+1)*.001
    table, = (x['parameters'] for x in old['control_volumes']['settings_tables']
              if x['block_path']==MODEL+'/SMA_ThermalLiquidSettings')
    density=energy_tables(table)['rho']

    def actual(group, path):
        return tuple(read_trace(group,path,k,u,t) for k,u in
                     (('T_I','K'),('p_I','Pa'),('stored_mass','kg')))

    def relative(x):
        return x-x[0]

    arms=[]
    for common in FLOW_ORDER:
        T0,p0,M0=actual(old_group,common)
        _,p1,_=actual(new_group,common)
        members=[(r['volume_m3'],*actual(new_group,r['path'])) for r in b['chambers'] if r['parent']==common]
        v=sum(r[0] for r in members)
        if any(abs(p-p1).max()>1e-5 for _,_,p,_ in members):
            raise ValueError('Pressure-transparent chamber group did not share its measured reference')
        M1=sum(r[3] for r in members)
        B=lambda p:v*density(np.column_stack((T0,p)))
        C=lambda p:sum(volume*density(np.column_stack((T,p))) for volume,T,_,_ in members)
        B0,B1,C0,C1=B(p0),B(p1),C(p0),C(p1)
        thermal=relative(.5*((C0-B0)+(C1-B1)))
        pressure=relative(.5*((B1-B0)+(C1-C0)))
        difference=relative(M1-M0)
        error=float(abs(difference-thermal-pressure).max())
        if error>1e-15:
            raise ValueError('Thermodynamic decomposition does not recover measured mass')
        arms.append(dict(common=common, stages_delta_mg=(np.diff(difference[TICKS])*1e6).tolist(),
            temperature_stages_delta_mg=(np.diff(thermal[TICKS])*1e6).tolist(),
            pressure_stages_delta_mg=(np.diff(pressure[TICKS])*1e6).tolist(),
            temperature_endpoint_delta_mg=float(thermal[-1]*1e6),
            pressure_endpoint_delta_mg=float(pressure[-1]*1e6),
            maximum_pressure_contribution_mg=float(abs(pressure).max()*1e6),closure_max_kg=error))
    write(output,dict(schema='ecc_sma_connector_C1_thermodynamic_mass_attribution_v1',
        audited_cold_pair=reference,analysis_commit=commit(),source_sha256=info(Path(__file__))['sha256'],
        symmetric_two_path_table_evaluation=True,flow_or_temperature_not_prescribed=True,
        applies_to_observed_first_cycle_not_to_warm_or_steady_state=True,arms=arms))
    print('FINAL_JSON='+json.dumps(info(output)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('audited_cold_pair',type=Path)
    p.add_argument('sha256')
    p.add_argument('output',type=Path)
    a=p.parse_args()
    analyze(info(a.audited_cold_pair.resolve(strict=True),a.sha256),a.output.resolve())
