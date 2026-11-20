"""Temperature and tensile-force headroom at an unchanged cold dose; no new plant solve."""
import argparse
from pathlib import Path

from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record


def duty_window(fluid, cold_reservoir_K, mass_kg, target_J, phase_surface_K, slope_Pa_K, stress_Pa):
    if min(mass_kg, target_J, phase_surface_K, cold_reservoir_K, slope_Pa_K) <= 0. or stress_Pa < 0.:
        raise ValueError('Require positive dose/duty and nonnegative tensile stress')
    h_c = fluid.enthalpy(cold_reservoir_K)
    T_max = float(fluid.temperature(h_c-target_J/mass_kg))
    T_floor = phase_surface_K+stress_Pa/slope_Pa_K
    heat = float(mass_kg*(h_c-fluid.enthalpy(T_floor)))
    return dict(CHEX_inlet_equivalent_upper_K=T_max,
        optimistic_compatible_tensile_stress_upper_Pa=slope_Pa_K*(T_max-phase_surface_K),
        tested_tensile_stress_Pa=stress_Pa, minimum_temperature_at_phase_crossing_K=T_floor,
        ideal_capped_outlet_no_storage_duty_J=heat,
        needed_fraction_of_that_ideal_duty=None if heat<=0. else target_J/heat,
        overlap_exists_at_tested_stress=T_floor<T_max)


def main(a):
    source=info(a.readback,a.readback_sha256)
    review=record(source)
    if review['schema']!='ecc_SE_hot_blow_retention_readback_v1' or review['restore_or_Table4_allowed']:
        raise ValueError('Only the checked diagnostic may provide the unchanged cold duty')
    e=record(review['source'])
    refs=record(e['plan'])['references']
    b=record(refs['baseline_four'])
    def local_ref(key):
        x=refs[key]
        return record(dict(x,path=str(REPO/x['path'])))
    base=record(local_ref('phase_dose_plan')['cold_graph'])
    observed=local_ref('force_window')['native']['downstream_C2']
    stress=observed['measured_SE_stress_Pa_at_both_ends'][1]
    p=base['fluid_caloric_contracts']['SE']
    f=CaloricFluid(p['temperature_K'],p['cp_J_kgK'],p['conductivity_W_mK'],p['fixed_density_kg_m3'],p['reference_temperature_K'])
    m=base['materials']['SE']
    limit=e['phase_screen_limit']
    surface=m['T_As_K']+(m['T_Ms_K']-m['T_As_K'])*limit
    face=e['source_profiles']['4']
    mass=face['target_volume_m3']*face['reference_density_kg_m3']
    T=base['cold_reservoir_K']
    cases={}
    for c in b['results']['reference'][-1]['cycle_evidence'][2:]:
        duty=c['cold_boundary_ledger']['cold_blow_advective_enthalpy_gain_J']
        cases[str(c['cycle'])]=dict(unchanged_reference_target_J=duty,
            zero_force=duty_window(f,T,mass,duty,surface,m['C_A_Pa_per_K'],0.),
            native_C2_stress_scale_only=duty_window(f,T,mass,duty,surface,m['C_A_Pa_per_K'],stress))
    producer=commit()
    check_producer(Path(__file__).name,producer,info(Path(__file__))['sha256'])
    write(a.output,dict(schema='ecc_SE_CHEXDuty_conditional_overlap_v1', source=source, producer=producer,
        dose_mass_kg=mass,fixed_cold_reservoir_K=T,phase_line=limit,baseline_warm_cases=cases,
        scope='Equivalent inlet enthalpy only. Ideal outlet at Tc, no CHEX inventory drawdown or warming overshoot, '
              'no previously colder fluid or post-crossing solid cooling. Assume exchange with phase-compatible '
              'solid at the crossing surface and the same reduced latent/material contract. Not a bound for '
              'arbitrary transient operation, no pressure/force trajectory, no additional admissibility gate.',
        physical_solver_calls=0, Table4_or_restore_eligible=False))
    print('SE_CONDITIONAL_DUTY_WINDOW_SHA256='+info(a.output)['sha256'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--readback',type=Path,required=True)
    cli.add_argument('--readback-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    main(cli.parse_args())
