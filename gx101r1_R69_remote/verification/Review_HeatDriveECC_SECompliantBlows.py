"""Independent native readback of two isolated active blows; not a cycle gate."""
import argparse
import csv
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_ColdCoordinateSmoke import compare_initial, ledger
from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_SESharedPistonFixture import native_scalar, storage_error
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


PLAN_SHA = '2D632FC45A90C7CE2C2DF486AB1B0978D4AC2BA91DB89E2ECC9915E7E9104BBF'
VERSION = 'ecc_native_SE_compliant_blows_independent_review_v1'
MODEL = 'heatdrive_ecc_coupled_se21'
PISTON = MODEL+'/SE_CompliantSharedPiston'
DRIVE = MODEL+'/SE_SharedMechanicalDrive'


def scalar_with_elastic_units(values, unit, target):
    if target == 'J':
        scale = {'bar^2*m^4*s^2/kg':1e10, 'kg*m^2/s^2':1., 'kJ':1e3}
        if unit in scale:
            return values*scale[unit]
    return native_scalar(values,unit,target)


def predicted_cold_energies(plan):
    tables = energy_tables(plan['fluid_settings'])
    coordinates = np.column_stack((plan['initial_temperature_K'],plan['initial_pressure_Pa']))
    m, c, p = (np.asarray(plan[name]) for name in ('initial_mass_kg','compliance_m3_Pa','initial_pressure_Pa'))
    return m*tables['u'](coordinates) + .5*c*p*p


def interlocked_speed(request, openings, high, low):
    allowed_forward = (request>0.) & np.all(openings[:,:3]>=high,axis=1) & np.all(openings[:,3:]<=low,axis=1)
    allowed_reverse = (request<0.) & np.all(openings[:,3:]>=high,axis=1) & np.all(openings[:,:3]<=low,axis=1)
    return np.where(allowed_forward|allowed_reverse,request,0.)


def analyze_case(case, trial, plan, validation, temperature_budget, init):
    for key in ('model','packet'):
        if sha256(Path(case[key+'_path'])) != case[key+'_sha256']:
            raise ValueError(f'Changed native {key}')
    root = Path(case['model_path']).parent
    wire = verified(root/'native_wire_change.json',case['wire_change_sha256'])
    if (not wire['unchanged_all_other_TL_groups'] or not wire['unchanged_hierarchy_bridges']
            or not wire['no_ideal_SE_pressure_source_remaining_at_old_positions']):
        raise ValueError('Unexpected candidate topology')
    if [r['drive_input'] for r in wire['valve_signal_witness']] != [f'l{i}' for i in range(1,7)]:
        raise ValueError('Actual six valve inputs not verified')
    packet = unpack(loadmat(case['packet_path'],simplify_cells=True,variable_names=['packet'])['packet'])
    t = packet[PISTON,'x']['time_s']
    dt = plan['step_s']
    relative = np.arange(round((trial['stop_s']-trial['start_s'])/dt)+1)*dt
    if len(t)!=len(relative) or np.max(abs(t-(trial['start_s']+relative)))>1e-12:
        raise ValueError('Incomplete original clocks, or stage time was shifted')

    def get(block,name,unit):
        r = packet[block,name]
        if not np.array_equal(t,r['time_s']) or r['values'].shape!=(len(t),1):
            raise ValueError('A measurement is missing its native clock or is not scalar')
        return scalar_with_elastic_units(r['values'][:,0],r['unit'],unit)

    x, v, f = (get(PISTON,k,u) for k,u in (('x','m'),('v','m/s'),('effort','N')))
    req, drive_v, drive_f = (get(DRIVE,k,u) for k,u in (('requested_speed','m/s'),('v','m/s'),('f','N')))
    openings = np.column_stack([get(DRIVE,f'opening{i}','1') for i in range(1,7)])
    expected = interlocked_speed(req,openings,plan['model_installed_valve_open_min'],plan['other_route_max'])
    blocked = (expected==0.) & (abs(req)>1e-12)
    challenge_verified = False
    if init:
        low, high = init['blocked_request_window_in_stage_s']
        ramp = init['blocked_request_ramp_s']
        on = (relative>low+1e-12)&(relative<high-1e-12)
        intended = (trial['direction']*plan['request_speed_m_s']*init['blocked_request_fraction_of_nominal_speed']
                    *np.clip(np.minimum(relative-low,high-relative)/ramp,0.,1.))
        challenge_verified = bool(np.count_nonzero(on)>=2 and np.array_equal(on,blocked)
            and np.all(abs(req[on]-intended[on])<=1e-12) and np.all(abs(v[on])<=1e-12)
            and np.all(openings[on,:]<=plan['other_route_max']))
    max_v_error = float(abs(v-expected).max())
    drive_error = float(abs(v-drive_v).max())
    travel_error = float(abs((x[-1]-x[0])-trial['direction']*plan['request_travel_m']))
    position_error = storage_error(t,x,v)
    dt_n = np.diff(t)
    shaft = -drive_f*drive_v
    area = plan['piston_area_m2']
    integrated = lambda value: float(dt_n@value[1:])
    # The original solver initial-temperature admission is reported separately
    # from strict coordinate comparisons and local first-law residuals.
    expected_E = predicted_cold_energies(plan)
    native_tables = energy_tables(plan['fluid_settings'])
    side_results = []
    series = {}
    for j,side in enumerate('AB'):
        side_data = {k:get(PISTON,k+'_'+side,unit) for k,unit in (
            ('p','Pa'),('T','K'),('volume','m^3'),('cylinder','m^3'),('elastic_volume','m^3'),('rho','kg/m^3'),
            ('u','J/kg'),('stored_mass','kg'),('mass_offset','kg'),('stored_energy','J'),('mdot','kg/s'),('Phi','W'),
            ('Q','W'),('work','W'),('face_rho','kg/m^3'),('elastic_energy','J'),('fluid_energy','J'),('auxiliary_energy','J'))}
        series[side] = side_data
        h = side_data
        p, T, M, E = h['p'], h['T'], h['stored_mass'], h['stored_energy']
        p0, T0, M0, C, Ca = (plan[key][j] for key in (
            'initial_pressure_Pa','initial_temperature_K','initial_mass_kg','compliance_m3_Pa','old_auxiliary_capacity_J_K'))
        coord = np.column_stack((T,p))
        rho, u = native_tables['rho'](coord), native_tables['u'](coord)
        geom = plan['cylinder_dead_volume_m3']+area*((plan['physical_maximum_stroke_m']-x) if j==0 else x)
        elastic = trial['charged_compliance_volume_m3'][j] + C*(p-p0)
        elastic_work = .5*(p[1:]+p[:-1])*np.diff(h['elastic_volume'])
        mass_residual = float(abs(M-rho*(geom+elastic)).max())
        energy_residual = float(abs(E-(M*u+.5*C*p*p+Ca*(T-T0))).max())
        checks = {
            'mass_identity_kg':mass_residual,
            'energy_identity_J':energy_residual,
            'volume_partition_m3':float(abs(h['volume']-(geom+elastic)).max()),
            'elastic_energy_J':float(abs(h['elastic_energy']-.5*C*p*p).max()),
            'elastic_pressure_work_interval_J':float(abs(np.diff(h['elastic_energy'])-elastic_work).max()),
            'auxiliary_energy_J':float(abs(h['auxiliary_energy']-Ca*(T-T0)).max()),
            'fluid_internal_energy_J':float(abs(h['fluid_energy']-M*u).max()),
            'port_energy_input_max_W':float(abs(h['Q']).max()),
        }
        local = ledger(t,M,E,h['mdot'],h['Phi']+h['Q']+h['work'])
        initial = {key:compare_initial(observed,reference) for key,observed,reference in (
            ('mass_kg',M[0],M0),('temperature_K',T[0],T0),('pressure_Pa',p[0],p0),('total_energy_J',E[0],expected_E[j]))}
        side_results.append(dict(side=side,initial=initial,initial_temperature_within_bounded_budget=
            initial['temperature_K']['abs_error']<=temperature_budget,pressure_range_Pa=[float(p.min()),float(p.max())],
            temperature_range_K=[float(T.min()),float(T.max())],ledger=local,constitutive_identities=checks,
            identity_pass=mass_residual<=1e-15 and checks['volume_partition_m3']<=1e-14
                and all(value<=1e-8 for key,value in checks.items() if key.endswith(('_J','_W'))),
            net_fluid_mass_into_kg=integrated(h['mdot']),net_face_volume_into_m3=integrated(h['mdot']/h['face_rho']),
            elastic_volume_min_max_m3=[float(elastic.min()),float(elastic.max())],
            elastic_energy_change_J=float(h['elastic_energy'][-1]-h['elastic_energy'][0]),
            imposed_external_heat_W=checks['port_energy_input_max_W']))

    stage = case['stage']
    f2 = get(MODEL,'mass_flow_v1_cold_inlet_kgps','kg/s')
    f4 = get(MODEL,'mass_flow_v4_hot_inlet_kgps','kg/s')
    r2 = get(MODEL,'mass_flow_v3_sma_to_hot_kgps','kg/s')
    r4 = get(MODEL,'mass_flow_v6_sma_to_chip_cold_kgps','kg/s')
    inlet,inactive,outlet = (f2,f4,r2) if stage==2 else (f4,f2,r4)
    expected_mass = plan['nominal_mass_rate_kg_s']
    cfg = plan['flow_readback']
    core = (relative>=cfg['settled_start_s']-1e-12)&(relative<=cfg['settled_end_s']+1e-12)
    error = inlet[core]/expected_mass-1.
    rms = float(np.sqrt(np.mean(error**2)));peak = float(abs(error).max())
    cross_relative = float(np.mean(abs(inactive[core]))/expected_mass)
    rms_limit = float(validation.get('max_se_settled_flow_rms_relative_error',.05))
    cross_limit = float(validation.get('max_cross_route_flow_fraction_of_target',.01))
    flow = dict(samples=int(core.sum()),reference_kg_s=expected_mass,mean_inlet_kg_s=float(inlet[core].mean()),
        signed_inlet_bounds_kg_s=[float(inlet[core].min()),float(inlet[core].max())],rms_relative_error=rms,
        max_relative_error=peak,cross_route_mean_relative=cross_relative,whole_stage_inlet_kg=integrated(inlet),
        whole_stage_outlet_kg=integrated(outlet),negative_switch_min_kg_s=float(inlet.min()),
        full_window_reversal_but_not_settled=bool(inlet.min()<0 and np.all(inlet[core]>0)),
        native_SE_settled_flow_gate=bool(np.all(inlet[core]>0.) and peak<=cfg['instant_relative_error_limit']
                                      and rms<=rms_limit and cross_relative<=cross_limit),
        rms_limit=rms_limit,cross_limit=cross_limit,instant_limit=cfg['instant_relative_error_limit'])
    aa,bb = series['A'],series['B']
    shaft_residual = float(abs(shaft-aa['work']-bb['work']).max())
    force_residual = max(float(abs(f+drive_f).max()),float(abs(f-area*(aa['p']-bb['p'])).max()))
    mechanical = dict(actual_drive_energy_J=integrated(shaft),peak_effort_N=float(abs(drive_f).max()),
        observed_advance_m=float(x[-1]-x[0]),physical_interlock_velocity_error_m_s=max(max_v_error,drive_error),
        motion_integral_error_m=position_error,requested_travel_error_m=travel_error,
        blocked_nonzero_request_samples=int(blocked.sum()),observed_blocked_speed_max_m_s=float(abs(v[blocked]).max()) if blocked.any() else None,
        independently_registered_closed_valve_challenge_pass=challenge_verified,
        combined_power_residual_W=shaft_residual,force_residual_N=force_residual,
        mechanics_pass=max(max_v_error,drive_error)<=1e-11 and max(position_error,travel_error)<=1e-9
                       and shaft_residual<=1e-8 and force_residual<=1e-8)
    initial_pass = all(r['initial_temperature_within_bounded_budget'] and
                       r['initial']['mass_kg']['within_strict_comparison'] for r in side_results)
    closed_initial = all(all(q['within_strict_comparison'] for q in r['initial'].values()) for r in side_results)
    properties = all(r['pressure_range_Pa'][0]>=plan['pressure_domains_Pa'][0] and
                     r['pressure_range_Pa'][1]<=plan['pressure_domains_Pa'][1] and
                     min(r['elastic_volume_min_max_m3'])>0 for r in side_results)
    local = all(s['identity_pass'] and s['ledger']['mass_closure_pass'] and s['ledger']['energy_closure_pass']
                for s in side_results)
    r = dict(stage=stage,native_window_s=[float(t[0]),float(t[-1])],load_slice_only=True,
        model_sha256=case['model_sha256'],packet_path=case['packet_path'],packet_sha256=case['packet_sha256'],
        flow=flow,mechanical=mechanical,side_ledgers=side_results,initial_temperature_budget_K=temperature_budget,
        local_initial_mass_and_temperature_admission=initial_pass,all_four_CV_initial_coordinates_strict=closed_initial,
        pressure_volume_domain_pass=properties,local_energy_mass_ledgers_pass=local)
    return r, (relative,x,v,req,openings,inlet,inactive,shaft,aa['p'],bb['p'])


def run(execution, digest, plan_path, output):
    e = verified(execution,digest)
    plan = verified(plan_path,PLAN_SHA)
    if e['plan_sha256']!=PLAN_SHA or not e['collection_complete'] or [c['stage'] for c in e['cases']]!=[2,4]:
        raise ValueError('Require both separately completed active-phase cases')
    init = None
    if 'explicit_initialization_sha256' in e:
        init = verified(Path(e['explicit_initialization_path']),e['explicit_initialization_sha256'])
        if init['geometry_plan_sha256']!=PLAN_SHA or not init['no_state_transfer']:
            raise ValueError('Initial state proof does not refer to the same two cold stocks')
        np.testing.assert_array_equal(init['initial_total_energy_J'],predicted_cold_energies(plan))
    src = Path(plan['source_root'])
    options_path = src/'CV_options.mat'
    if sha256(options_path)!=plan['source_options_sha256']:
        raise ValueError('Original flow thresholds changed')
    val = loadmat(options_path,simplify_cells=True,variable_names=['options'])['options']['validation']
    baseline = verified(src/'common_expansion_execution.json',plan['source_execution_sha256'])
    thermal_budget = verified(Path(baseline['design_file']),baseline['design_sha256'])['initialization_admission']
    results = [analyze_case(c,r,plan,val,thermal_budget['temperature_budget_K'],init)
               for c,r in zip(e['cases'],plan['cases'])]
    records = [r for r,_ in results]
    admit = all(r['flow']['native_SE_settled_flow_gate'] and r['mechanical']['mechanics_pass'] and
                r['local_initial_mass_and_temperature_admission'] and r['pressure_volume_domain_pass'] and
                r['local_energy_mass_ledgers_pass'] and r['mechanical']['independently_registered_closed_valve_challenge_pass']
                for r in records)
    output.mkdir(parents=True)
    table = output/'stage_observation.csv'
    with table.open('x',encoding='utf-8',newline='') as stream:
        w=csv.writer(stream)
        w.writerow(['stage','elapsed_s','x_m','actual_speed_m_s','requested_speed_m_s','l1','l2','l3','l4','l5','l6',
                    'inlet_kg_s','inactive_inlet_kg_s','shaft_W','p_A_Pa','p_B_Pa'])
        for r,(t,x,v,req,o,m,other,watt,pa,pb) in results:
            w.writerows(zip(np.full(t.shape,r['stage']),t,x,v,req,*o.T,m,other,watt,pa,pb))
    record = dict(schema=VERSION,execution_sha256=digest,plan_sha256=PLAN_SHA,cases=records,
        explicit_initialization_sha256=e.get('explicit_initialization_sha256'),
        both_local_stage_probes_admitted=admit,full_device_cycle_computed=False,complete_phase_and_energy_gates_evaluated=False,
        periodic=False,outer_solve_eligible=False,restart_eligible=False,Table4_eligible=False,
        observation_csv_sha256=sha256(table),audit_sha256=sha256(Path(__file__)))
    write(output/'compliant_blow_review.json',record)
    if not admit:
        write(output/'REJECTED_DO_NOT_RESUME.json',dict(reason='Local initialization, blocked-request witness, or probe admission not satisfied',
              execution_sha256=digest,periodic=False,production_recovery_allowed=False))
    print(dict(local_admission=admit, details=[(r['stage'],r['flow']['mean_inlet_kg_s'],r['flow']['max_relative_error'],
        r['mechanical']['actual_drive_energy_J'],r['local_initial_mass_and_temperature_admission']) for r in records]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.execution,args.sha256,args.plan,args.output)
