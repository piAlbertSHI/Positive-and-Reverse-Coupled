"""Change only the recorded SE hot-blow wall, retaining sensible heat before unloading."""
import argparse
import copy
from pathlib import Path
from types import SimpleNamespace
import time
import traceback

import numpy as np

from HeatDriveECC_ProgrammedReservoir import CompiledCaloric
from Reference_HeatDriveECC_CompensatedBS3 import compensated_add
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_PhaseDoseReference import DT, boundary, qualify
from Run_HeatDriveECC_SEColdHoldBridge import MeteredEvolution, MeteredKernel, TRACE_COLUMNS, WEIGHTS
from Run_HeatDriveECC_SMARoutedWarmHandoff import REPO, info, record, verify_protected


ARMS = ('finite_natural_scale_contact', 'ideal_insulated_limit')
NODES = tuple(range(10, 21))
SUBSTEPS = (1, 2)
CYCLES = 4
WINDOWS = (0., 3.5, 5., 8.5, 10.)
METRICS = ('external_reservoir_heat_into_machine_J','cold_blow_advective_enthalpy_gain_J',
           'Eq10_full_window_mean_W')
COLUMNS = (*TRACE_COLUMNS[:14], 'avoided_stage2_wall_heat_cumulative_J',
           'HHEX_hot_bus_temperature_K', 'HHEX_SE_rejection_cumulative_J')


def solid_floor(phase, se, limit):
    return (se['T_As_K']+(se['T_Ms_K']-se['T_As_K'])*limit
            +(se['Delta_h_J_per_kg']/se['cp_J_per_kgK'])*np.maximum(phase-limit, 0.))


def wall_response(solid_K, liquid_K, normal_G, low_G, floor_K, width_K, mask):
    """Positive wall heat leaves solid. The link never adds a powered heat flux."""
    delta = solid_K-liquid_K
    fraction = np.clip((solid_K-floor_K)/width_K, 0., 1.)
    conductance = np.where(mask & (delta > 0.),
                          np.minimum(low_G, normal_G)*(1.-fraction)+normal_G*fraction, normal_G)
    normal = normal_G*delta
    wall = conductance*delta
    return normal, wall, normal-wall


class HotWallKernel(MeteredKernel):
    def __init__(self, evaluator, model, subdivisions, cp, limit, arm):
        super().__init__(evaluator, model, subdivisions, cp, bridge=None)
        se = model.components['bed_r']
        self.phase = model.slices['phase_r']
        self.bed = model.slices['bed_r']
        self.se = model.c['materials']['SE']
        self.capacity = model.capacities['SE']
        self.limit = limit
        self.width_K = model.c['kinetics']['drive_width_r_Pa']/self.se['C_A_Pa_per_K']
        self.rigid = model.c['active_thermal_gate_G_W_K']['SE']
        self.factor = model.c['bed_Nu']['SE']*se['surface_m2']/(model.n*se['Dh_m'])
        self.low_G = (model.c['se_natural_h_W_m2K']*se['surface_m2']/model.n
                      if arm=='finite_natural_scale_contact' else 0.)
        self.mask = np.zeros(model.n, dtype=bool)
        if arm != 'reference_meter_only':
            self.mask[list(NODES)] = True
        self.se_mass = model.masses['bed_r']
        self.hot_se = model.slices['hhex_r'].start
        self.hot_se_mass = model.masses['hhex_r']
        self.hot_bus = model.slices['bus_E'].start+1
        self.hot_bus_C = model.bus_capacity[1]
        self.hot_UA = model.components['hhex_r']['UA_W_K']
        self.hot_rates = np.empty((subdivisions, 3, 2))
        self.wall_rates = np.empty((subdivisions, 3, 2, model.n))

    def evaluate(self, y, stage, rate):
        d = super().evaluate(y, stage, rate)
        i,j = divmod(self.count-1, 3)
        if stage == 2:
            liquid = self.fluid.temperature(y[self.bed]/self.se_mass)
            solid = 303.15+y[self.solid]/self.capacity
            pipe = self.factor*np.interp(liquid, self.fluid.t, self.fluid.k)
            normal_G = pipe*self.rigid/(pipe+self.rigid)
            normal, wall, delta = wall_response(solid, liquid, normal_G, self.low_G,
                solid_floor(y[self.phase], self.se, self.limit), self.width_K, self.mask)
            self.wall_rates[i,j] = np.stack((normal,wall))
            self.rates[i,j,4:] = (float(delta.sum()), float(np.dot(wall, 1./liquid-1./solid)))
            if self.mask.any():
                # Subtract the original wall term and replace it on both owners.
                d[self.solid] += delta
                d[self.bed] -= delta
        else:
            self.wall_rates[i,j] = 0.
        hhex_T = self.tc-self.rates[i,j,3]/self.cold_UA+self.rates[i,j,0]
        bus_T = 303.15+y[self.hot_bus]/self.hot_bus_C
        h_in = y[self.bed.start]/self.se_mass
        h_out = y[self.hot_se]/self.hot_se_mass
        self.hot_rates[i,j] = (self.hot_UA*(hhex_T-bus_T), self.params.flow[1]*(h_in-h_out) if stage==2 else 0.)
        return d


class RetentionEvolution(MeteredEvolution):
    def __init__(self, model, kernel, substeps, limit, protocol):
        super().__init__(model, kernel, substeps, limit, protocol)
        self.hot_q = np.zeros(2)
        self.hot_low = np.zeros_like(self.hot_q)
        self.wall_q = np.zeros((2, model.n))
        self.wall_low = np.zeros_like(self.wall_q)

    def advance(self, stage, flow):
        super().advance(stage, flow)
        h = DT/self.subdivisions
        inc = h*np.einsum('sir,i->r', self.kernel.hot_rates, WEIGHTS)
        self.hot_q, self.hot_low = compensated_add(self.hot_q, inc, self.hot_low)
        inc = h*np.einsum('sijk,i->jk', self.kernel.wall_rates, WEIGHTS)
        self.wall_q, self.wall_low = compensated_add(self.wall_q, inc, self.wall_low)

    def observe(self, stage, flow, dose, edge=False):
        count = len(self.observations)
        super().observe(stage, flow, dose, edge)
        if len(self.observations) != count:
            k = self.kernel
            self.observations[-1].extend([303.15+self.y[k.hot_bus]/k.hot_bus_C, self.hot_q[0]])

    def entry(self):
        return self.snapshot(), self.hot_q.copy(), float(self.y[self.kernel.hot_se]), self.wall_q.copy()

    def terms(self, before):
        legacy, hot_base, hot_stock, wall_start = before
        cold = self.ledger_since(legacy)
        used = cold.pop('bridge_absolute_transfer_J')
        entropy = cold.pop('bridge_entropy_J_K')
        q_wall, q_adv = self.hot_q-hot_base
        d_stock = float(self.y[self.kernel.hot_se])-hot_stock
        residual = q_adv-q_wall-d_stock
        q_original, q_retained = self.wall_q-wall_start
        if abs(residual) > 1e-8 or abs((q_original-q_retained).sum()-used) > 1e-8:
            raise ValueError('HHEX or selective SE wall accounting failed')
        return cold, dict(HHEX_SE_wall_rejection_J=float(q_wall), HHEX_SE_advective_rejection_J=float(q_adv),
            HHEX_SE_fluid_inventory_delta_J=d_stock, HHEX_SE_heat_balance_residual_J=float(residual),
            SE_hot_blow_summed_wall_entropy_J_K=entropy, actual_SE_hot_blow_wall_out_J=q_retained.tolist(),
            same_state_unmodified_wall_out_J=q_original.tolist(),
            avoided_wall_heat_at_the_changed_state_J=used)


def run_case(model, evaluator, sub, cp, limit, protocol, profiles, arm, cold_witness):
    kernel = HotWallKernel(evaluator, model, sub, cp, limit, arm)
    s = RetentionEvolution(model, kernel, sub, limit, protocol)
    cycles = []
    for n in range(1, CYCLES+1):
        s.cycle = n
        entrance = s.entry()
        stages = []
        for stage in (1,2,3,4):
            before = s.entry()
            v = s.stage_run(stage, profiles.get(stage), live=False)
            if ((v['start_s'], v['stop_s']) != tuple((n-1)*10+x for x in WINDOWS[stage-1:stage+1])
                    or stage in (2,4) and not v['dose_complete']):
                raise ValueError('Both original doses and window chronology must be unchanged')
            v['cold_boundary'], v['hot_boundary'] = s.terms(before)
            if stage != 2 and abs(v['hot_boundary']['avoided_wall_heat_at_the_changed_state_J'])>1e-10:
                raise ValueError('The experimental wall changed outside stage 2')
            if stage == 2:
                z = model.unpack(s.y)
                f = solid_floor(z['xr'], kernel.se, limit)
                v['next_hold_thermal_reserve'] = dict(after_hot_blow_solid_temperature_K=z['Tr'].tolist(),
                    after_hot_blow_SE_phase=z['xr'].tolist(), zero_force_required_entry_temperature_K=f.tolist(),
                    sensible_reserve_minus_reverse_requirement_J=(kernel.capacity*(z['Tr']-f)).tolist())
            stages.append(v)
        if n==1 and any(stages[0][k]!=cold_witness[k] for k in ('endpoint_phase_state','phase_ready',
                                                                'worst_node_phase_residual_at_end')):
            raise ValueError('Stage 1 prior to the added wall must reproduce the archived cold baseline exactly')
        cold, hot = s.terms(entrance)
        cycles.append(dict(cycle=n, stages=stages, cold_boundary=cold, hot_boundary=hot,
            hot_ready=stages[0]['phase_ready'] and stages[1]['maximum_phase_residual_during_blow']<=limit,
            cold_ready=stages[2]['phase_ready'] and stages[3]['maximum_phase_residual_during_blow']<=limit))
    return dict(thermal_subdivisions=sub, cycles=cycles, numerical=s.maxima, low_wall_G_W_per_K=kernel.low_G,
                switch_band_K=kernel.width_K, wall_mask_zero_based=np.flatnonzero(kernel.mask).tolist()), np.asarray(s.observations)


def compare(arms, reference):
    result = {}
    for arm in ARMS:
        rows = []
        for j in range(CYCLES):
            b0,b1 = (r['cycle_evidence'][j] for r in reference)
            a0,a1 = (r['cycles'][j] for r in arms[arm])
            diffs = {}
            for k in METRICS:
                u,v = (b['cold_boundary_ledger'][k] for b in (b0,b1))
                x,y = (a['cold_boundary'][k] for a in (a0,a1))
                e = abs(v-u)+abs(y-x)
                diffs[k] = dict(original_fine=v, changed_fine=y, changed_minus_original=y-v,
                    finite_step_effect_scale=e, direction='increase' if y-v>e else 'decrease' if v-y>e else 'unresolved')
            rows.append(dict(cycle=j+1, paired_metrics=diffs,
                original_hot_worst_residual=b1['stages'][0]['worst_node_phase_residual_at_end'],
                candidate_hot_worst_residual=a1['stages'][0]['worst_node_phase_residual_at_end'],
                original_cold_worst_residual=b1['stages'][2]['worst_node_phase_residual_at_end'],
                candidate_cold_worst_residual=a1['stages'][2]['worst_node_phase_residual_at_end'],
                cold_ready_both_steps=a0['cold_ready'] and a1['cold_ready'],
                jointly_hot_and_cold_ready_both_steps=all(k['hot_ready'] and k['cold_ready'] for k in (a0,a1))))
        result[arm] = rows
    return result


def main(a):
    plan_file = info(a.plan, a.plan_sha256)
    spec = record(plan_file)
    if (spec['schema']!='ecc_SE_hot_blow_retention_v1' or tuple(spec['arms'])!=ARMS
            or spec['thermal_subdivisions']!=list(SUBSTEPS) or spec['eligible_nodes_zero_based']!=list(NODES)
            or spec['cycles']!=CYCLES or spec['native_extension_or_Table4_allowed']):
        raise ValueError('Expected only the registered finite and optimistic hot-blow temperature-floor trials')
    refs = {k:dict(v,path=str(REPO/v['path'])) if not Path(v['path']).is_absolute() else v
            for k,v in spec['references'].items()}
    baseline, phase, budget = (record(refs[k]) for k in ('baseline_four','force_window','wall_budget'))
    if (budget['source']['sha256']!=refs['force_window']['sha256'] or budget['new_system_runs']
            or phase['operating_point_loaded_or_saved'] or baseline['production_recovery_allowed']
            or baseline['recovered_original_state'] or not baseline['prior_two_fixed_reference_cycles_bit_exact']):
        raise ValueError('Require the previous cases solely as source observations')
    for c in phase['frozen_C191_to_C200'].values():
        if c['conditional_heat_screen']['nodes_without_enough_heat']!=list(NODES):
            raise ValueError('The admitted axial region must be the recorded C200 deficiency instead of a fitted selection')
    if not all(v['all_heat_affected_nodes_have_sufficient_observed_stage2_wall_removal']
               for v in budget['frozen_C191_to_C200'].values()):
        raise ValueError('Missing observed stage-2 heat for the new routing hypothesis')
    p = refs['phase_dose_plan']
    protocol, _, dll, keep, base, profiles, limit, contact = boundary(SimpleNamespace(
        plan=Path(p['path']), plan_sha256=p['sha256']))
    if any(baseline['source_profiles'][str(i)]!=p[1] for i,p in profiles.items()):
        raise ValueError('A different face-volume trace was supplied to the saved reference')
    original = baseline['results']['reference']
    if [x['thermal_subdivisions'] for x in original]!=list(SUBSTEPS) or any(
        len(x['cycle_evidence'])!=CYCLES for x in original):
        raise ValueError('Saved reference does not support two-resolution C1--C4 comparison')
    keep.update({f['path']:f['sha256'] for f in (plan_file,*refs.values(),baseline['bounded_observation'])})
    verify_protected(keep)
    model_contract = copy.deepcopy(base)
    model_contract['active_thermal_gate_G_W_K']['SMA'] = contact['native_contact']
    model = reconstruct(model_contract)
    evaluator = CompiledCaloric(model,dll['path'])
    rhs_parity = qualify(model,evaluator,profiles)
    producer = commit()
    own = info(Path(__file__))
    for r in [own,*baseline['sources']]:
        check_producer(Path(r['path']).name,producer,r['sha256'])
    a.output.mkdir()
    entered = time.perf_counter()
    out = dict(schema='ecc_SE_hot_blow_retention_execution_v1', plan=plan_file, producer=producer, source=own,
        same_archived_baseline_no_state_import=True, phase_screen_limit=limit, rhs_parity=rhs_parity, arms={},
        complete=False, original_model_or_canonical_OP_changed=False, true_pressure_pump_or_valves_solved=False,
        Table4_eligible=False, source_profiles={str(i):v[1] for i,v in profiles.items()})
    traces = {}
    cp = baseline['specific_heat_reference_J_kgK']
    try:
        for arm in ARMS:
            runs = []
            for sub, witness in zip(SUBSTEPS,original,strict=True):
                r,obs = run_case(model,evaluator,sub,cp,limit,protocol,profiles,arm,witness['cycle_evidence'][0]['stages'][0])
                runs.append(r)
                traces[f'{arm}_{sub}'] = obs
            out['arms'][arm] = runs
        out['matched'] = compare(out['arms'],original)
        potential = [k for k,rows in out['matched'].items() if all(r['cold_ready_both_steps'] and all(
            r['paired_metrics'][l]['changed_fine']>0. and r['paired_metrics'][l]['direction']!='decrease'
            for l in METRICS[:2]) for r in rows[-2:])]
        out['candidate_for_full_thermal_comparison_only'] = potential
        if potential:
            # The previous baseline did not record HHEX wall heat; this observer is
            # only run if the same-cycle thermal screening shows useful cold duty.
            r,obs = run_case(model,evaluator,2,cp,limit,protocol,profiles,'reference_meter_only',
                             original[-1]['cycle_evidence'][0]['stages'][0])
            for c,b in zip(r['cycles'],original[-1]['cycle_evidence'],strict=True):
                witness = {k:z for k,z in b['cold_boundary_ledger'].items() if not k.startswith('bridge_')}
                if c['cold_boundary']!=witness:
                    raise ValueError('Extra HHEX observation changed the saved baseline values')
            out['HHEX_reference_new_required_measurement_only'] = r
            traces['reference_HHEX_meter_2'] = obs
        path = a.output/'bounded_observations.npz'
        with path.open('xb') as f:
            np.savez_compressed(f,**traces)
        out.update(complete=True,elapsed_s=time.perf_counter()-entered,bounded_observations=info(path),
            observation_columns=COLUMNS,SE_solid_mass_kg=model.c['solid_mass_kg']['SE'],Eq10_cp_J_kgK=cp,
            fixed_boundary_K=model.c['cold_reservoir_K'],new_checkpoints=0,production_recovery_allowed=False)
        verify_protected(keep)
        answer = a.output/'hot_blow_retention_execution.json'
        write(answer,out)
        print('SE_HOT_BLOW_RETENTION_SHA256='+info(answer)['sha256'])
    except Exception:
        out['failure'] = traceback.format_exc()
        write(a.output/'FAILED_DO_NOT_RESUME.json',out)
        raise


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan',type=Path,required=True)
    cli.add_argument('--plan-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    main(cli.parse_args())
