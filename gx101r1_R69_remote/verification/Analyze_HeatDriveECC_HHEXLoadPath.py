"""Audit where heat enters the original HHEX on the measured C2 and C3 native paths."""
import argparse
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import engineering_pumps, native_value, sources, storage
from Analyze_HeatDriveECC_CoupledCVTrajectories import right_integral
from Analyze_HeatDriveECC_HHEXStageSequencing import WINDOWS, hhex_ports, isolated_net
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Audit_HeatDriveECC_ConservativeChamberResult import ENERGY_ATOL_J
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE, SE_SOURCE_ROLES
from Review_HeatDriveECC_SMARoutedColdProbe import peak
from Run_HeatDriveECC_HHEXLoadExteriorFixture import load_sources
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, same_record, verify_protected


def load_budget(d, hhex, native):
    t = d['time']
    model = d['model']
    h, stock = (hhex[k] for k in ('pipe_temperature_proxy_path', 'block_path'))
    _, _, _, h_nets = hhex_ports(d, stock, h, True)
    liquid = wire_nets(d['tl'], **LIQUID_WIRE)
    sp = model + '/SHEX/HotPipe'
    ss = model + '/SMA_SHEX_RoutedInventory'
    sx = [(sp, 'B'), (ss, 'B')]
    s_nets = {v: isolated_net(liquid, f'{p}:{f}', f'{model}/{valve}:{q}')
              for (p, f), (v, valve, q) in zip(sx, (('V5', 'SMA_V5_SMA_to_SHEX', 'B'),
                                                    ('V1', 'SMA_V1_SHEX_to_pump', 'A')), strict=True)}
    isolated_net(liquid, f'{sp}:A', f'{ss}:A')
    bed = [f'{model}/SMA/HoldPipe_{k:03d}' for k in range(1,22)]
    manifolds = [f'{model}/SMA_Pump{r}ConnectingPipeVolume' for r in ('Inlet', 'Outlet')]
    stores = {r['path']: r for r in storage(d)}
    if (d['contract']['variant'] != 'shared'
            or {p for p in stores if p.startswith(model+'/SMA/') and stores[p]['kind']=='Pipe (TL)'} != set(bed)
            or any(stores[p]['kind'] != 'Endpoint Chamber' for p in manifolds)):
        raise ValueError('Require the compiled shared bed and two conservative pump manifolds')
    inventory = [stores[p] for p in bed + manifolds]
    bath = h.rsplit('/', 1)[0]
    mass_path = bath + '/HotSinkMass'
    bath_wires = wire_nets(d['thermal'])
    for name in ('HotSinkFluidLink', 'HotSinkAmbientLink'):
        isolated_net(bath_wires, mass_path+':M', f'{bath}/{name}:A')
    isolated_net(bath_wires, bath+'/AmbientTempSource:A', bath+'/HotSinkAmbientLink:B')
    isolated_net(bath_wires, bath+'/HotPipe:H', bath+'/HotSinkFluidLink:B')
    ext = {r['path']:r for r in sources(d, expected_roles=SE_SOURCE_ROLES)}
    pump, = (r for r in ext.values() if r['role']=='native_pressure_source_thermal_input')
    ambient = ext[bath+'/AmbientTempSource']
    if not (ambient['role']=='external_fixed_temperature' and pump['path']==model+'/SMA Pressure Source (TL)'):
        raise ValueError('Unexpected ambient energy or SMA pressure source')
    val = lambda path, name, unit='W': native_value(d, path, name, unit)
    h_in, h_return = val(h, 'Phi_A'), -val(stock, 'Phi_A')
    h_mass = -val(h,'mdot_A','kg/s') - val(stock,'mdot_A','kg/s')
    s_cross = -sum(val(p,'Phi_'+f) for p,f in sx)
    s_mass = -sum(val(p,'mdot_'+f,'kg/s') for p,f in sx)
    bed_heat, manifold_heat = (sum(val(p,'Q_H') for p in group) for group in (bed, manifolds))
    incoming = h_return - h_in + s_cross + bed_heat + manifold_heat + pump['power']
    errors = dict(interior_face_power_W=peak(incoming-sum(v['power'] for v in inventory)),
                  interior_face_mass_kg_s=peak(h_mass+s_mass-sum(v['mdot'] for v in inventory)))
    U, M = (sum(r[k] for r in inventory) for k in ('U','M'))
    temperature = val(mass_path, 'T', 'K')
    bath_q = val(mass_path, 'Q')
    bath_sma, bath_se = (-val(p,'Q_H') for p in (h, bath+'/HotPipe'))
    bath_total = bath_sma + bath_se + ambient['power']
    errors['common_sink_power_W'] = peak(bath_total-bath_q)
    if errors['interior_face_mass_kg_s'] > 1e-11 or max(errors[k] for k in (
            'interior_face_power_W','common_sink_power_W')) > 1e-8:
        raise ValueError('Measured cut or shared sink does not close at sample level')

    stages = {}
    for name,(a,b) in WINDOWS.items():
        j = slice(a,b+1)
        integrate = lambda x: right_integral(t[j],x[j])
        md = ledger(t[j], M[j], U[j], (h_mass+s_mass)[j], incoming[j])
        sink = stores[mass_path]['U'][j]
        sink_error = peak(sink-sink[0]-np.r_[0.,np.cumsum(np.diff(t[j])*bath_total[j][1:])])
        if not md['mass_closure_pass'] or not md['energy_closure_pass'] or sink_error > ENERGY_ATOL_J:
            raise ValueError('Interior liquid inventory or common sink failed native BE closure')
        r = dict(HHEX_inlet_J=integrate(h_in), HHEX_return_J=integrate(h_return),
                 SMA_bed_wall_to_fluid_J=integrate(bed_heat), manifolds_wall_to_fluid_J=integrate(manifold_heat),
                 SHEX_net_liquid_in_J=integrate(s_cross), actual_pump_energy_into_liquid_J=integrate(pump['power']),
                 interior_fluid_inventory_increase_J=float(U[b]-U[a]),
                 interior_bed_inventory_increase_J=float(sum(stores[p]['U'][b]-stores[p]['U'][a] for p in bed)),
                 interior_manifolds_inventory_increase_J=float(sum(stores[p]['U'][b]-stores[p]['U'][a] for p in manifolds)))
        if any(abs(r[k]-native[name][v]) > ENERGY_ATOL_J for k,v in (
                ('HHEX_inlet_J','signed_inlet_energy_J'), ('HHEX_return_J','signed_return_energy_J'))):
            raise ValueError('Native HHEX cut differs from the independent C3 cause budget')
        stages[name] = dict(inlet_decomposition_J=r, interior_closure=md,
            actual_pump_engineering_boundary=engineering_pumps(d,float(t[a]),float(t[b]),expected_count=1)[0],
            shared_HHEX_sink=dict(temperature_span_K=[float(temperature[j].min()),float(temperature[j].max())],
                from_SMA_fluid_J=integrate(bath_sma), from_SE_fluid_J=integrate(bath_se),
                heat_to_ambient_J=-integrate(ambient['power']), storage_increase_J=float(sink[-1]-sink[0]),
                max_balance_residual_J=sink_error))
    return dict(held_bed_and_manifold_CV=[r['path'] for r in inventory], cut_nets=h_nets | s_nets,
                sample_checks=errors, stages=stages)


def compare_inlet(c2, c3):
    d = {k:c3[k]-c2[k] for k in c3}
    terms = (d['HHEX_return_J'], d['SMA_bed_wall_to_fluid_J'], d['manifolds_wall_to_fluid_J'],
             d['SHEX_net_liquid_in_J'], d['actual_pump_energy_into_liquid_J'], -d['interior_fluid_inventory_increase_J'])
    residual = d['HHEX_inlet_J']-sum(terms)
    if abs(residual) > 2*ENERGY_ATOL_J:
        raise ValueError('C3 minus C2 cannot be reconstructed from the independent cut')
    return dict(C3_minus_C2_J=d, net_heat_picked_up_between_HHEX_outlet_and_inlet_J=d['HHEX_inlet_J']-d['HHEX_return_J'],
                change_reconstruction_residual_J=residual)


def run(a):
    registration = info(a.registration,a.registration_sha256)
    s = record(registration)
    fixture = info(a.fixture_readback,a.fixture_sha256)
    report = record(fixture)
    binding = record(report['binding'])
    if (not report['component_physics_pass'] or report['closed_loop_gate_evaluated']
            or not same_record(binding['registration'],registration) or Path(fixture['path']).parent != Path(s['fresh_output_root']).resolve()):
        raise ValueError('Require the completed matching four-arm evidence')
    b, _, keep, _, _, _, h, _, cases = load_sources(s, include_native=True)
    if (not same_record(binding['C3_execution'],b['C3_execution'])
            or not same_record(binding['C2_execution'],b['C2_execution'])):
        raise ValueError('The four-arm drive and these exact native windows are not the same source')
    budgets = {k:load_budget(d,b['stock'],h[k]) for k,d in zip(('C2','C3'),cases,strict=True)}
    differences = {n:compare_inlet(*(budgets[k]['stages'][n]['inlet_decomposition_J'] for k in ('C2','C3'))) for n in WINDOWS}
    keep.update({z['path']:z['sha256'] for z in (registration,fixture,report['binding'])})
    verify_protected(keep)
    result = Path(fixture['path']).with_name('native_HHEX_recirc_load_path.json')
    write(result,dict(schema='ecc_sma_native_hhex_recirc_load_path_v1', fixture=fixture, sources={
        k:b[k+'_execution'] for k in ('C2','C3')}, analyzer=info(Path(__file__)), case_budgets=budgets,
        differences=differences, interpretation='The inlet balance includes already-warm HHEX return, bed/manifold heat, '
            'leakage across both SHEX faces, actual source heat, and interior storage. Partitioning observed circulation '
            'does not establish the response of a changed shared sink or constitute an independent benchmark.',
        new_simulations=0, operating_points_written=0, phase_gate_changed=False, production_recovery_allowed=False, Table4_eligible=False))
    print(f'PATH_READBACK_SHA256={info(result)["sha256"]}')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--fixture-readback',type=Path,required=True)
    cli.add_argument('--fixture-sha256',required=True)
    run(cli.parse_args())
