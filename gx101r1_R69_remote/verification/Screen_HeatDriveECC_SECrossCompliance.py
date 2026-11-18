"""Reject an attractive but statically invalid cross-linked compliance proposal."""
import argparse
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SEPistonInstallation import density_at
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def necessary_lower_boundary_residual(matrix, v0, p0, masses, temperature, pressure_bounds, density, side):
    """Positive residual rules out this corner after satisfying the other stock."""
    low,high=pressure_bounds
    if (matrix.shape!=(2,2) or not np.array_equal(matrix,matrix.T) or matrix[0,1]<0
            or np.min(np.linalg.eigvalsh(matrix))<=0):
        raise ValueError('Require symmetric positive-definite passive coupling')
    other=1-side
    p=np.array(p0,copy=True)
    p[side]=low

    def residual():
        return v0+matrix@(p-p0)-masses/density_at(density,temperature,p)

    def objective(x):
        p[other]=x
        return 1e6*residual()[other]

    if objective(low)>=0 or objective(high)<=0:
        raise ValueError('Cannot certify with the other-side root at the lower pressure face')
    p[other]=brentq(objective,low,high)
    return p.tolist(),float(residual()[side])


def screen(blow_plan,plan_sha,c1_ledger,ledger_sha,output):
    p=verified(blow_plan,plan_sha)
    ledger=verified(c1_ledger,ledger_sha)
    thermal=energy_tables(p['fluid_settings'])['rho']
    C,p0,v0,M,T=(np.array(p[n],dtype=float) for n in ('compliance_m3_Pa','initial_pressure_Pa',
                                                     'initial_fluid_volume_m3','initial_mass_kg','initial_temperature_K'))
    peak=next(r for r in ledger['actual_native_discrete_delivery_attribution'] if r['stage']==4)
    root=np.sqrt(C.prod())
    gamma=-C[1]*peak['actual_supply_pressure_slope_Pa_s']/(root*peak['opposite_pressure_slope_Pa_s'])
    if not 0.<gamma<1.:
        raise ValueError('No passive cross coefficient can cancel the recorded differential-slope event')
    comparison=[]
    for coupling in (0.,gamma):
        cross=coupling*root
        c=np.array([[C[0],cross],[cross,C[1]]])
        tests=[]
        for side in (0,1):
            delta=np.full(2,5.);delta[side]=-5.
            pressures,residual=necessary_lower_boundary_residual(c,v0,p0,M,T+delta,p['design_corridor_Pa'],thermal,side)
            tests.append(dict(cooling_side='AB'[side],temperature_perturbations_K=delta.tolist(),
               static_other_stock_pressures_Pa=pressures,
               volume_minus_mass_required_at_lower_face_mL=1e6*residual,
               no_feasible_pressure_pair_in_original_design_corridor=bool(residual>0.)))
        comparison.append(dict(gamma=float(coupling),compliance_mL_per_MPa=(1e12*c).tolist(),tests=tests))
    report=dict(schema='ecc_se_cross_compliance_static_exclusion_v1',blow_plan_sha256=plan_sha,capacity_ledger_sha256=ledger_sha,
        source_sha256=sha256(Path(__file__)),method='For one p fixed at lower limit solve the other mass constraint. '
        'The first volume residual then strictly increases with its p by the positive Schur complement of '
        'the passive compliance plus positive diagonal EOS compressibility. Outside the other-side bracket the pair is infeasible.',
        custody_assumptions='keep original diagonal compliance, volumes, masses, pressure corridor. '
        'Compare unchanged and the cross coefficient that would cancel the observed reverse-blow elastic-rate term at unchanged p slopes.',
        instantaneous_slope_cancellation_not_a_new_dynamic_pressure_prediction=True,
        no_admission_for_a_new_simulation_or_simpler_joint_pressure_boundary=True,comparison=comparison)
    write(output,report)
    print(comparison)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for label in ('plan','capacity-ledger','output'):
        ap.add_argument('--'+label,type=Path,required=True)
    ap.add_argument('--plan-sha256',required=True);ap.add_argument('--ledger-sha256',required=True)
    ns=ap.parse_args()
    screen(ns.plan,ns.plan_sha256,ns.capacity_ledger,ns.ledger_sha256,ns.output)
