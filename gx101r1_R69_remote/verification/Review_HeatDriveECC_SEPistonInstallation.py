"""Test a direct sealed-piston retrofit against the native cold inventories."""
import argparse
from pathlib import Path

import numpy as np
from scipy.io import loadmat
from scipy.optimize import brentq

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_TLDomainInventory import resolve_domains
from HeatDriveECC_TraceColumns import unpack
from Review_HeatDriveECC_CoupledCVPacket import on_grid
from Review_HeatDriveECC_SESharedPistonFixture import PLAN, native_scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


EXECUTION_SHA = 'A2350904F2A79EB665A4869D6782DC1314B16132B114322315701A8F805FF78D'
REVIEW_SHA = '9F512E8BB1F9D4C871FA6DE4B72082ED276C18581A2E968AE36B7BC9462678A0'
COLD_SHA = 'F1DFE34E5B0A9D6D467F129765B870E17DA00C1AC4AFD6CE4A062B254E330E2C'
THERMAL_GRAPH_SHA = '7284B40062E61BBB0F362CFD2EC3C7BB49F8D1FA4063549D1A97583AC502C054'
BUFFER_SHA = '84657B41CB9A8B3C947BD1DE1C2BB67EFAF4BEE892DBA79B9DC95381808EF248'
EOS_FIELDS = (
    'table_dimensions', 'T_TLU', 'T_TLU_unit', 'T_min_1D', 'T_max_1D',
    'p_min_1D', 'p_min_1D_unit', 'p_max_1D', 'p_max_1D_unit',
    'rho_parameterization_1D', 'rho_TLU_4', 'rho_TLU_4_unit',
    'beta_const_4', 'beta_const_4_unit', 'p_ref_4', 'p_ref_4_unit',
    'u_parameterization_1D', 'u_TLU_4', 'u_TLU_4_unit',
)


def density_at(lookup, temperatures, pressure):
    return lookup(np.column_stack((temperatures, np.broadcast_to(pressure, temperatures.shape))))


def pressure_in_rigid_volume(lookup, temperatures, volumes, total_mass):
    """Common pressure with mass exchange permitted; do not extrapolate the EOS."""
    lower, upper = lookup.grid[1][[0, -1]]

    def residual(pressure):
        return float(volumes @ density_at(lookup, temperatures, pressure) - total_mass)

    at_lower, at_upper = residual(lower), residual(upper)
    if at_lower > 0.:
        position, root = 'below_domain', None
    elif at_upper < 0.:
        position, root = 'above_domain', None
    else:
        position, root = 'inside_domain', float(brentq(residual, lower, upper))
    return dict(position=position, pressure_Pa=root, mass_capacity_minus_inventory_at_bounds_kg=[at_lower, at_upper])


def blocked_advance(lookup, temperatures, masses, volumes, area, stroke_volume):
    """An isothermal trapped-side bound at x=0, before either valve opens."""
    lower, upper = lookup.grid[1][[0, -1]]
    alternatives = np.array([
        volumes[0]-masses[0]/density_at(lookup, temperatures, upper)[0],
        masses[1]/density_at(lookup, temperatures, lower)[1]-volumes[1],
    ])
    if not np.all(alternatives >= 0.) or area <= 0. or stroke_volume <= 0.:
        raise ValueError('Initial volume/pressure is infeasible or actuator geometry is invalid')
    return dict(side_A_compression_limit_m3=float(alternatives[0]),
                side_B_expansion_limit_m3=float(alternatives[1]),
                limiting_side=('A', 'B')[int(alternatives.argmin())],
                maximum_forward_displacement_m=float(alternatives.min()/area),
                maximum_fraction_of_full_stroke=float(alternatives.min()/stroke_volume))


def stock_bridge(cv, cold, thermal, assignment, tables, settings, swept):
    if cold['has_private_data'] or cold['source_time_s'] != 0:
        raise ValueError('Require the independent public cold targets')
    targets = {row['path']: row for row in cold['targets']}
    if len(targets) != len(cold['targets']):
        raise ValueError('Duplicate initialization coordinate')
    blocks = {row['block_path']: row for row in cv['storage_blocks']}
    ports = {v['key']: i for i, v in enumerate(thermal['vertices'], 1)}
    topology = {row['vertex_index']: row for row in thermal['port_connectivity']}
    rows = []
    for short, side, thermal_port in (('ColdFluidBuffer', 'A', 'HA'), ('HotFluidBuffer', 'B', 'HB')):
        path = next(row['block_path'] for row in cold['targets'] if row['path'] == short+'/stored_mass')
        b = blocks[path]
        if b['source_file'] != 'ecc_buffer_coupled_offset.conservative_buffer' or assignment[path] != settings:
            raise ValueError('Need the deployed offset buffer in the shared SE property domain')
        def value(field, unit):
            record = targets[short+'/'+field]
            if record['unit'] != unit or record['source_time_s'] != 0 or record['block_path'] != path:
                raise ValueError('Unexpected public coordinate basis')
            return float(record['value'])
        def parameter(field, unit):
            record = b['mask_parameters'][field]
            if record['unit'] != unit:
                raise ValueError('Unexpected compiled buffer units')
            return float(record['value'])
        idx = ports[path+':H']
        if (topology[idx]['destination_indices'] or topology[idx]['destination_handles']
                or any(idx in (edge['a'], edge['b']) for edge in thermal['edges'])):
            raise ValueError('A real external thermal attachment needs explicit migration')
        mass = value('stored_mass','kg')
        t, tref = value('T_I','K'), parameter('reference_temperature','K')
        p_env = parameter('p_environment','Pa')
        tank_area, gravity = parameter('tank_area','m^2'), parameter('gravity','m/s^2')
        p_face = p_env + mass*gravity/tank_area
        if mass != parameter('initial_stored_mass','kg'):
            raise ValueError('Native mass target disagrees with compiled parameter')
        def property_value(name, temperature, pressure):
            return float(tables[name]([[temperature, pressure]])[0])
        old_v = mass/property_value('rho',t,p_env)
        aux = (tank_area*parameter('auxiliary_depth','m')
               * property_value('rho',tref,p_env)*property_value('cp',tref,p_env))
        extended = mass*property_value('u',t,p_env) + p_env*old_v + mass*gravity*old_v/(2*tank_area) + aux*(t-tref)
        old_energy = value('stored_energy','J')
        if abs(extended-old_energy) > 1e-7 or abs(old_v/tank_area-value('level','m')) > 1e-9:
            raise ValueError('Buffer inventory oracle does not reconstruct the cold target')
        initial_v = mass/property_value('rho',t,p_face)
        dead = initial_v - (swept if side == 'A' else 0.)
        if dead <= 0.:
            raise ValueError('Swept A volume consumes the entire original cold stock')
        rows.append(dict(original_buffer=path, new_side=side, proposed_piston_thermal_port=thermal_port,
            old_port_externally_connected=False, temperature_K=t, mass_kg=mass, old_face_pressure_Pa=p_face,
            old_liquid_volume_m3=old_v, initial_volume_at_old_face_pressure_m3=initial_v,
            dead_volume_for_x0_m3=dead, old_extended_energy_J=old_energy,
            extended_energy_readback_error_J=extended-old_energy,
            new_fluid_internal_energy_Mu_J=mass*property_value('u',t,p_face),
            separate_old_auxiliary_heat_capacity_J_K=aux))
    return rows


def accommodation(lookup, temperatures, masses, volumes):
    lower, upper = lookup.grid[1][[0, -1]]
    return [masses/density_at(lookup, temperatures, p)-volumes for p in (upper, lower)]


def sizing(lookup, stock, geometry, stage_duration, ramp):
    t = np.array([r['temperature_K'] for r in stock])
    m = np.array([r['mass_kg'] for r in stock])
    v = np.array([r['initial_volume_at_old_face_pressure_m3'] for r in stock])
    p = np.array([r['old_face_pressure_Pa'] for r in stock])
    q = geometry['swept_volume_m3']
    holds = blocked_advance(lookup, t, m, v, geometry['piston_area_m2'], q)
    scenarios = []
    for da, db in ((0.,0.),(1.,0.),(0.,1.),(1.,1.),(5.,5.),(-5.,-5.)):
        shifted = t + [da,db]
        at_high, at_low = accommodation(lookup, shifted, m, v)
        scenarios.append(dict(delta_K=[da,db], common_pressure_with_exchange_allowed=
            pressure_in_rigid_volume(lookup, shifted, v, float(m.sum())),
            isolated_side_pressure=[pressure_in_rigid_volume(lookup, ti, vi, float(mi))
                                    for ti, vi, mi in zip(shifted[:,None],v[:,None],m)],
            sidewise_expansion_required_at_upper_limit_m3=np.maximum(at_high,0.).tolist(),
            sidewise_contraction_required_at_lower_limit_m3=np.maximum(-at_low,0.).tolist()))
    rho = density_at(lookup, t, p)
    nominal_m = geometry['nominal_flow_kgps']*(stage_duration-ramp)
    profile = dict(ramp_s=ramp, duration_s=stage_duration, swept_volume_per_blow_m3=q,
        nominal_trapezoidal_mass_per_blow_kg=nominal_m,
        nominal_mass_volume_at_each_cold_face_m3=(nominal_m/rho).tolist(),
        nominal_mass_profile_volume_upper_envelope_m3=float(nominal_m/lookup.values.min()),
        no_stock_change_kinematic_plateau_mass_rate_kg_s=(q*rho/(stage_duration-ramp)).tolist(),
        no_stock_change_kinematic_transferred_mass_kg=(q*rho).tolist(),
        swept_and_through_volume_equality_assumed=False)
    return holds, scenarios, profile


def draw(output, execution, summary, lookup, stock):
    from Review_HeatDriveECC_ReservoirBracket import axes_style, plt, save

    plt.rcParams.update({'font.family':'DejaVu Sans', 'font.size':10, 'axes.labelsize':10,
                         'axes.titlesize':11, 'legend.fontsize':9, 'svg.fonttype':'none'})
    native = next(c for c in execution['cases'] if c['step_s'] == .0005 and c['name'].startswith('case_2_'))
    record = next(c for c in summary['cases'] if c['name'] == native['name'])
    path = Path(record['original_observation_path'])
    if record['original_observation_sha256'] != native['sha256'] or sha256(path) != native['sha256']:
        raise ValueError('Figure source does not match the verified native readback')
    packet = unpack(loadmat(path,simplify_cells=True,variable_names=['packet'])['packet'])
    model = 'ecc_SE_shared_piston_fixture/'
    clock = packet[model+'Piston','x']['time_s']

    def series(block, var, unit):
        data = packet[model+block,var]
        return native_scalar(on_grid(data,clock)[:,0],data['unit'],unit)

    last = clock >= 10.
    time = clock[last]-10.
    blue, orange, green = '#0072B2', '#C54F17', '#007D67'
    fig, axes = plt.subplots(3,1,figsize=(7.55,6.6),sharex=True,layout='constrained')
    fig.suptitle('Native shared-piston fixture: cycle 2, split-temperature start, 0.5 ms')
    axes[0].plot(time,1e3*series('Piston','x','m')[last],color=green)
    axes[0].set_ylabel('Displacement (mm)')
    axes[0].set_title('(a) Common shaft displacement',loc='left')
    for side,color in (('A',blue),('B',orange)):
        axes[1].plot(time,1e-6*series('Piston','p_'+side,'Pa')[last],color=color,label=f'Chamber {side}')
    axes[1].set_ylabel('Pressure (MPa)')
    axes[1].set_title('(b) Chamber pressures',loc='left')
    axes[1].legend(loc='upper left',ncol=2,frameon=False)
    force = -series('Drive','f','N')[last]
    speed = series('Drive','v','m/s')[last]
    axes[2].plot(time,np.r_[0.,np.cumsum(np.diff(time)*force[1:]*speed[1:])],color='#293241')
    axes[2].set_ylabel('Drive work (J)')
    axes[2].set_title('(c) Cumulative work into both liquids',loc='left')
    for ax in axes:
        for left,right in ((3.5,5.),(8.5,10.)):
            ax.axvspan(left,right,color='#E3ECF2',lw=0,zorder=0)
        ax.set_xlim(0.,10.)
    for center,stage in ((4.25,2),(9.25,4)):
        axes[0].text(center,.08,f'Stage {stage}',ha='center',va='bottom',
                     transform=axes[0].get_xaxis_transform())
    axes[2].set_xticks([0,2,3.5,5,7,8.5,10])
    axes[2].set_xlabel('Time within cycle (s)')
    axes_style(axes)
    save(fig, output, 'fig01_native_fixture_motion_pressure_work')

    temperatures = np.array([r['temperature_K'] for r in stock])
    masses = np.array([r['mass_kg'] for r in stock])
    volumes = np.array([r['initial_volume_at_old_face_pressure_m3'] for r in stock])
    dt = np.linspace(-5.,5.,201)
    volume_range = 1e6*np.asarray([accommodation(lookup,temperatures+delta,masses,volumes)
                                  for delta in dt]).sum(axis=-1)
    fig, ax = plt.subplots(figsize=(7.5,3.85),layout='constrained')
    ax.fill_between(dt, *volume_range.T, color='#DCEBE5', label='Volume range within 0.45–5 MPa')
    ax.plot(dt,volume_range[:,0],color=green,label='At upper pressure limit')
    ax.plot(dt,volume_range[:,1],color=blue,label='At lower pressure limit')
    ax.axhline(0.,color='#3C4145',ls='--',lw=1.,label='Rigid chamber volume')
    ax.set(xlabel='Uniform liquid temperature change from cold start (K)',ylabel='Required volume change (mL)',
           title='Static accommodation of the original buffer masses')
    ax.legend(loc='upper left',ncol=2,frameon=False)
    axes_style([ax])
    save(fig, output, 'fig02_original_stocks_volume_feasibility')


def run(execution_path, review_path, output):
    execution = verified(execution_path, EXECUTION_SHA)
    summary = verified(review_path, REVIEW_SHA)
    if not summary['all_four_fixture_cases_pass'] or summary['execution_sha256'] != EXECUTION_SHA:
        raise ValueError('Require the accepted fixture, not a device operating point')
    plan = verified(PLAN, execution['plan_sha256'])
    root = Path(plan['source_root'])
    old_source = PLAN.parent/'simscape_buffer_coupled_offset/+ecc_buffer_coupled_offset/conservative_buffer.ssc'
    opts_path = root/'CV_options.mat'
    if sha256(old_source) != BUFFER_SHA or sha256(opts_path) != plan['source_options_sha256']:
        raise ValueError('Old buffer energy basis or schedule has changed')
    cv = verified(root/'CV_contract.json',plan['source_CV_contract_sha256'])
    cold = verified(root/'cold_public_targets.json',COLD_SHA)
    thermal = verified(root/'CV_thermal_topology.json',THERMAL_GRAPH_SHA)
    hydraulic = verified(root/'CV_tl_topology.json',plan['source_TL_topology_sha256'])
    assignment, _ = resolve_domains(hydraulic)
    settings = next(assignment[b['block_path']] for b in cv['storage_blocks'] if b['block_path'].endswith('/ColdFluidBuffer'))
    fields = next(row['parameters'] for row in cv['settings_tables'] if row['block_path'] == settings)
    if any(fields[k] != execution['fluid_settings'][k] for k in EOS_FIELDS):
        raise ValueError('Fixture thermodynamic settings differ from the actual old buffer domain')
    tables = energy_tables(fields)
    options = loadmat(opts_path,simplify_cells=True,variable_names=['options'])['options']
    duration = options['schedule']['stage_durations_s']
    ramp = options['branch']['stage_command_ramp_s']
    if duration[1] != duration[3] or not np.isclose(ramp,plan['ramp_s'],rtol=0,atol=1e-15):
        raise ValueError('Command comparison must use the same original two blow durations and ramps')
    geometry = execution['geometry']
    stock = stock_bridge(cv,cold,thermal,assignment,tables,settings,geometry['swept_volume_m3'])
    holds, scenarios, profile = sizing(tables['rho'],stock,geometry,float(duration[1]),ramp)
    output.mkdir(parents=True)
    draw(output,execution,summary,tables['rho'],stock)
    report = dict(schema='se_shared_piston_native_installation_preflight_v1',
        fixture_execution_sha256=EXECUTION_SHA, fixture_readback_sha256=REVIEW_SHA,
        source_CV_contract_sha256=plan['source_CV_contract_sha256'], cold_public_targets_sha256=COLD_SHA,
        source_options_sha256=plan['source_options_sha256'], source_TL_topology_sha256=plan['source_TL_topology_sha256'],
        source_thermal_topology_sha256=THERMAL_GRAPH_SHA, original_buffer_source_sha256=BUFFER_SHA,
        analysis_sha256=sha256(Path(__file__)), fluid_settings_block=settings, matching_EOS_fields=EOS_FIELDS,
        pressure_domain_Pa=tables['rho'].grid[1][[0,-1]].tolist(), stock=stock, valve_closed_forward_advance=holds,
        temperature_scenarios=scenarios, nominal_profile_sizing=profile,
        direct_fixed_volume_envelope_covers_tested_temperatures=all(
            case['common_pressure_with_exchange_allowed']['position']=='inside_domain'
            and all(side['position']=='inside_domain' for side in case['isolated_side_pressure'])
            for case in scenarios),
        interpretation='Static end-buffer bounds only; excludes other liquid volumes, dynamic flow/heat, and actual actuator compliance.',
        next_architecture='Preserve each side mass and auxiliary capacity. Provide pressure accommodation without short-circuiting the hot and cold branches, and interlock travel to verified open paths.',
        coupled_device_simulated=False, new_op_produced=False, Table4_eligible=False,
        figures={p.name:sha256(p) for p in sorted(output.iterdir())})
    write(output/'native_installation_preflight.json',report)
    print(dict(swept_mL=1e6*geometry['swept_volume_m3'],
               trapped_maximum_fraction=holds['maximum_fraction_of_full_stroke'],
               common_pressure_positions=[c['common_pressure_with_exchange_allowed']['position'] for c in scenarios],
               direct_rigid_envelope=report['direct_fixed_volume_envelope_covers_tested_temperatures']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution',type=Path,required=True)
    parser.add_argument('--review',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    run(args.execution,args.review,args.output)
