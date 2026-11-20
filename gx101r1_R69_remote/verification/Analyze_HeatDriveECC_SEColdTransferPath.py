"""Explain which part of the actual warmed cold blow supplies SE reverse conversion."""
import argparse
from pathlib import Path

import numpy as np

from Analyze_HeatDriveECC_CoupledCVBalance import native_value, signal, storage
from Analyze_HeatDriveECC_SEForceHeatWindow import material_scales
from Audit_HeatDriveECC_ColdCoordinateSmoke import ledger
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SENativeCycleChain import Chain
from Run_HeatDriveECC_SMARoutedWarmHandoff import info, record, sha256


A, B, N = 8500, 10000, 21


def local_heat_deficit(T, phase, threshold, C, L, target_T):
    """At zero tension, without new mechanical heat or transfer from other nodes."""
    return np.where(phase > threshold, np.maximum(C*(target_T-T)+L*(phase-threshold), 0.), 0.)


def right_sum(dt, q):
    return dt @ q[1:]


def transfer(d, overlap):
    time = d['time']; start = overlap['cycle']['absolute_s'][0]
    a, b = A, B
    late = overlap['force_and_phase']['concurrent_delivery']['worst_node']
    deadline = late['latest_possible_readiness_to_deliver_observed_forward_mass_s']
    k = int(np.searchsorted(time+start, deadline, side='right')-1)
    if not a < k < b:
        raise ValueError('Require an identifiable latest dose time during the measured cold blow')
    prefix = d['model']+'/SE/'
    names = [prefix+f'HoldPipe_{j+1:03}' for j in range(N)]
    if {p for (p,key) in d['native'] if p.startswith(prefix) and key=='Q_H'} != set(names):
        raise ValueError('All and only the original 21 SE liquid walls are required')
    storages = {r['path']:r for r in storage(d)}
    pipes = [storages[name] for name in names]
    if any(r['kind'] != 'Pipe (TL)' for r in pipes):
        raise ValueError('This view must use the observed fixed-inventory SE pipes')
    qwall = -np.column_stack([native_value(d,p,'Q_H','W') for p in names])
    ma,U,mdot,power = (sum(r[key] for r in pipes) for key in ('M','U','mdot','power'))
    solid = np.column_stack([storages[prefix+f'Subsystem2/NodeMass_{n+1:02}']['U'] for n in range(N)])
    temp = signal(d,'SE_Tx21_internal'); obs = signal(d,'ECC_constitutive21_output')
    x = obs[:,3*N:4*N]; qse = obs[:,N:2*N]
    _,_,model,_,_,C,L = material_scales(d['options'])
    if np.max(abs(np.diff(C*temp-solid,axis=0))) > 1e-9:
        raise ValueError('Sensible capacity does not match the 21 compiled solid inventories')

    def span(i,j):
        sl = slice(i,j+1); dt = np.diff(time[sl])
        wall = right_sum(dt,qwall[sl]); source = right_sum(dt,qse[sl])
        sensible = solid[j]-solid[i]; latent = L*(x[i]-x[j])
        liquid_cv = ledger(time[sl],ma[sl],U[sl],mdot[sl],power[sl])
        solid_residual = sensible-wall-source
        if not (liquid_cv['mass_closure_pass'] and liquid_cv['energy_closure_pass']
                and abs(solid_residual.sum()) <= 1e-8):
            raise ValueError('Native pipe or combined solid conservation does not close')
        return dict(absolute_time_s=[float(start+time[i]),float(start+time[j])],
            SE_pipe_net_port_energy_into_liquid_J=float(right_sum(dt,power[sl])+wall.sum()),
            SE_pipe_internal_energy_change_J=float(U[j]-U[i]),
            wall_heat_from_liquid_into_SE_solid_J=float(wall.sum()),
            solid_sensible_energy_change_J=float(sensible.sum()),
            native_solid_material_heat_to_thermal_mass_J=float(source.sum()),
            solid_latent_inventory_absorbed_J=float(latent.sum()),
            material_thermal_source_plus_latent_J=float((source+latent).sum()),
            wall_heat_into_each_SE_solid_node_J=wall.tolist(),
            solid_global_residual_J=float(solid_residual.sum()),
            solid_max_residual_per_node_J=float(abs(solid_residual).max()),
            native_SE_liquid_closure=liquid_cv)

    fraction = overlap['force_and_phase']['phase_residual_reporting_line']
    target_T = model['T_As_K']+(model['T_Ms_K']-model['T_As_K'])*fraction
    deficit = local_heat_deficit(temp[k],x[k],fraction,C,L,target_T)
    tail = int(deficit.argmax())
    report = dict(cold_hold=span(5000,a), start_cold_blow_to_dose_deadline=span(a,k),
        measured_cold_blow_after_deadline=span(k,b), cold_blow=span(a,b),
        local_zero_tension_budget_at_deadline=dict(optimistic_exact_deadline_s=deadline,
            last_observed_sample_at_or_before_deadline_s=float(start+time[k]),
            reference_temperature_at_residual_line_K=target_T, target_residual=fraction,
            critical_node_1_based=tail+1, its_residual=float(x[k,tail]), its_temperature_K=float(temp[k,tail]),
            actual_SE_common_stress_MPa=float(obs[k,5*N:6*N].mean()*1e-6),
            per_node_heat_deficit_J=deficit.tolist(),
            critical_node_heat_deficit_J=float(deficit[tail]), summed_positive_heat_deficits_J=float(deficit.sum()),
            later_actual_wall_heat_at_that_node_J=float(right_sum(np.diff(time[k:b+1]),qwall[k:b+1,tail])),
            not_a_prediction='Necessary local sensible-plus-latent endpoint at zero tension; no credit for new '
                'mechanical work, no heat sharing across nodes, no kinetics claim. Observed later wall heat '
                'cannot be advanced without changing the coupled liquid/solid solution.'))
    inlet = overlap['inlet']
    q = np.maximum(native_value(d,overlap['CHEX_pipe'],'mdot_'+inlet,'kg/s')[a+1:b+1],0.)
    inc = np.diff(time[a:b+1])*q
    figure_data = dict(t=time[a:b+1]-time[a], mean=x[a:b+1].mean(1), maximum=x[a:b+1].max(1),
        deadline=deadline-start-time[a], threshold=fraction,
        readiness=late['sustained_readiness_absolute_s']-start-time[a], dose_g=np.r_[0.,np.cumsum(inc)]*1000,
        dose_percent_after_readiness=100*late['after_sustained_forward_mass_fraction'])
    return report, figure_data


def draw(root, data):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    outputs = [root.with_suffix(s) for s in ('.png','.pdf')]
    if any(p.exists() for p in outputs):
        raise FileExistsError('Preserve prior diagnostic figures')
    with plt.rc_context({'font.size':10, 'pdf.fonttype':42, 'axes.spines.right':False, 'axes.spines.top':False}):
        fig,(phase,mass) = plt.subplots(2,1,figsize=(7.1,4.65),sharex=True,layout='constrained')
        t = data['t']; deadline = data['deadline']; ready = data['readiness']
        colors = dict(mean='#21618C', slow='#A3431D', dose='#1A1A1A')
        phase.plot(t,100*data['mean'],lw=1.8,color=colors['mean'],label='Bed mean')
        phase.plot(t,100*data['maximum'],lw=1.8,color=colors['slow'],label='Slowest node')
        phase.axhline(100*data['threshold'],color='#555555',lw=.8,ls=':')
        phase.set(ylabel='SE martensite (%)',title='(a) Reverse conversion during the native C27 cold blow')
        phase.set_title(phase.get_title(),loc='left',fontsize=10,fontweight='bold')
        phase.legend(loc='upper right',frameon=False)
        mass.plot(t,data['dose_g'],lw=1.9,color=colors['dose'])
        pct = data['dose_percent_after_readiness']
        mass.set(xlabel='Time since start of cold blow (s)',ylabel='Forward CHEX dose (g)',
                 ylim=(0,1.1*data['dose_g'][-1]),
                 title=f'(b) Cold-side delivery: {pct:.2f}% of dose after all-node readiness')
        mass.set_title(mass.get_title(),loc='left',fontsize=10,fontweight='bold')
        mass.text(deadline-.02,.95,'Latest for full dose\nat 5 g/s',ha='right',va='top',
                  transform=mass.get_xaxis_transform(),color='#333333',fontsize=8.5)
        mass.text(ready-.02,.16,'All nodes at or below 1%',ha='right',va='bottom',
                  transform=mass.get_xaxis_transform(),color=colors['slow'],fontsize=8.5)
        for ax in (phase,mass):
            ax.axvline(deadline,color='#454545',lw=.9,ls='--')
            ax.axvline(ready,color=colors['slow'],lw=.9,ls='--')
            ax.set_xlim(t[0],t[-1]); ax.grid(axis='y',alpha=.22); ax.set_axisbelow(True)
        for path in outputs:
            fig.savefig(path,dpi=280)
        plt.close(fig)
    return [info(p) for p in outputs]


def main(a):
    source = info(a.overlap,a.overlap_sha256); prior = record(source)
    if (prior['schema'] != 'ecc_native_chex_same_window_overlap_v1' or prior['production_recovery_allowed']
            or prior['Table4_eligible'] or prior['new_physical_simulation_calls']):
        raise ValueError('Require the sealed no-simulation CHEX transport analysis')
    head = commit(); producer = info(Path(__file__))
    check_producer(Path(__file__).name,head,producer['sha256'])
    base,ext = (prior['sources'][k] for k in ('C27_base','C27_extension'))
    ch = Chain(Path(base['path']),base['sha256']); ch.allow_extension(Path(ext['path']),ext['sha256'])
    r,_,_,d = ch.read_passed(prior['C27_cycle_review'],27)
    if info(Path(r['execution_path']),r['execution_sha256']) != prior['C27_execution']:
        raise ValueError('The C27 liquid and solid traces do not match the same sealed execution')
    report, data = transfer(d,prior['cycles']['native_C27'])
    figures = draw(a.figure, data) if a.figure else []
    write(a.output,dict(schema='ecc_native_C27_cold_transfer_path_v1', analyzer_commit=head, producer=producer,
        same_cycle_overlap=source, input_execution=prior['C27_execution'], native_C27=report, figures=figures,
        physical_simulation_calls=0, checkpoints_written=0, source_states_changed=False,
        existing_scientific_limits_changed=False, Table4_eligible=False, production_recovery_allowed=False))
    print('NATIVE_C27_COLD_TRANSFER_PATH_SHA256='+sha256(a.output))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--overlap',type=Path,required=True)
    cli.add_argument('--overlap-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--figure',type=Path)
    main(cli.parse_args())
