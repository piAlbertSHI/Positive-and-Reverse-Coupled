"""Assess one new native warm cycle without promoting a transient to steady state."""
import argparse
from math import fsum
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
from scipy.io import loadmat

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import DRIVE, evaluate_cycle, scalar
from Review_HeatDriveECC_SEPrechargedC2 import observed_drift, split_cycles
from Review_HeatDriveECC_SEPrechargedRestoreProbe import (
    DT, GROUPS, REPO, _candidate, _registration, check_execution, checked_slice, compare_packet, load_native_reference,
)
from Review_HeatDriveECC_SEWarmBridge import (
    BRIDGE, EXEC_SCHEMA, REVIEW_SCHEMA, WARM, WARM_OP, all_bitwise, check_moving_gate, checked_source,
    scalar as packet_scalar, warm_registration,
)
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


OVERLAP = (10400,20000)
NEW = (20000,30000)
EVENTS = (13500,15000,18500)
COMMANDS = ('SE_compliant_requested_velocity', *(f'SE_PhaseSynchronousValve_{i}' for i in range(1,7)))
OP_NAME = 'QUARANTINE_native_C3_operating_point.mat'
READBACK_SCHEMA = 'ecc_se_native_c3_readback_v1'


def read_inputs(registration, digest):
    s = verified(registration,digest)
    if (s['schema'] != 'ecc_se_native_c3_probe_v1' or s['production_recovery_allowed'] or
            tuple(s['overlap_ticks']) != OVERLAP or tuple(s['new_cycle_ticks']) != NEW):
        raise ValueError('Only the registered C2 overlap and one new native cycle are allowed')
    ws = s['warm_registration_sha256']
    warm = warm_registration(REPO/s['warm_registration_relative_path'],ws)
    base = _registration(REPO/warm['moving_registration_relative_path'],warm['moving_registration_sha256'])
    reference = load_native_reference(base,full=True)
    ref,d = reference[:2]
    pfile = REPO/s['bridge_review_relative_path']
    ps = s['bridge_review_sha256']
    p = verified(pfile,ps)
    w = verified(REPO/s['warm_restore_review_relative_path'],s['warm_restore_review_sha256'])
    for r,arm,window,gate in ((p,'bridge',BRIDGE,'warm_candidate_admitted_to_probe'),
                              (w,'warm_restore',WARM,'bounded_warm_restart_verified')):
        if (r['schema'] != REVIEW_SCHEMA or r['arm'] != arm or r['absolute_ticks'] != list(window) or
                r['registration_sha256'] != ws or r['reference_execution_sha256'] != base['reference_execution_sha256'] or
                r['production_recovery_allowed'] or not r['separate_MATLAB_process'] or not r[gate] or
                not r['all_named_values_exact'] or not all_bitwise(r['packet_comparisons'])):
            raise ValueError('Unqualified bridge or independent warm replay')
    parent_file = Path(p['execution_path'])
    parent = verified(parent_file,p['execution_sha256'])
    warm_run = verified(Path(w['execution_path']),w['execution_sha256'])
    check_execution(parent,base,ref,d,ws,*BRIDGE,EXEC_SCHEMA,True)
    check_execution(warm_run,base,ref,d,ws,*WARM,EXEC_SCHEMA,True)
    check_moving_gate(warm,base,ref,d,parent)
    op_hash = _candidate(parent,parent_file,WARM[0]*DT,WARM_OP)
    checked_source(warm_run,warm_run['source'],pfile,ps,p,parent,op_hash,WARM[0])
    if w['source_operating_point_sha256'] != op_hash:
        raise ValueError('Warm witness verified a different OP')
    prior = verified(REPO/s['cycle2_review_relative_path'],s['cycle2_review_sha256'])
    if not (prior['observed_scope_pass'] and prior['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met']):
        raise ValueError('Frozen C2 flow reference failed its own audit')
    return s,base,reference,(pfile,ps,p,parent,op_hash),w,prior


def validate_command_array(a, last_tick=30000):
    prefix,extended = a['prefix_values'],a['extended_values']
    checked_slice(a['prefix_time_s'],0,NEW[0])
    checked_slice(a['extended_time_s'],0,last_tick)
    indices = np.arange(last_tick-20000)%10000+1
    if (last_tick < 30000 or tuple(a['names']) != COMMANDS or prefix.shape != (20001,7) or extended.shape != (last_tick+1,7) or
            prefix.dtype != np.float64 or extended.dtype != np.float64 or not np.isfinite(extended).all() or
            not np.array_equal(a['prefix_time_s'].view(np.uint64),a['extended_time_s'][:20001].view(np.uint64)) or
            not np.array_equal(prefix.view(np.uint64),extended[:20001].view(np.uint64)) or
            not np.all(extended[::10000] == 0) or
            not np.array_equal(prefix[10001:].view(np.uint64),prefix[1:10001].view(np.uint64)) or
            not np.array_equal(extended[20001:].view(np.uint64),prefix[indices].view(np.uint64))):
        raise ValueError('The seven commands were not extended by an exact copy of the first cycle')
    return prefix


def command_evidence(e,execution,ref,d,*,last_tick=30000):
    old = ref['two_cycle_program']['existing_input_horizons_s']
    if e['prior_absolute_command_horizons_s'] != old or any(old[n] != [0,20] for n in COMMANDS):
        raise ValueError('C2 command horizons changed before extension')
    stop_expected = last_tick*DT
    extended = dict(old,**{n:[0,stop_expected] for n in COMMANDS})
    if any(start > 0 or stop < stop_expected for start,stop in extended.values()):
        raise ValueError('A command is not defined on the full continuation')
    r = e['command_extension']
    path = Path(r['path'])
    if (path.resolve() != execution.resolve().parent/'SE_command_extension_witness.mat' or
            sha256(path) != r['sha256'] or tuple(r['modified_commands']) != COMMANDS or
            (r['prefix_tick_count'],r['extended_tick_count']) != (20001,last_tick+1) or
            not r['unchanged_prefix_and_periodic_tail_checked']):
        raise ValueError('Missing command witness')
    prefix = validate_command_array(loadmat(path,simplify_cells=True),last_tick)
    measured = np.column_stack([scalar(d,DRIVE,'requested_speed','m/s'),
                                *(scalar(d,DRIVE,f'opening{i}','1') for i in range(1,7))])
    error = abs(prefix-measured).max(axis=0)
    if np.any(error > np.array([1e-10]+[1e-8]*6)):
        raise ValueError('Command witness disagrees with observed C2 actuation')
    return extended, dict(r,original_C2_drive_max_abs_error_by_command=dict(zip(COMMANDS,error.tolist())))


def trace_window(packet, first, last, *, origin, end):
    if not origin <= first <= last <= end:
        raise ValueError('Requested an unobserved native window')
    sl = slice(first-origin,last-origin+1)
    rows = {}
    for key,r in packet.items():
        checked_slice(r['time_s'],origin,end)
        if r['values'].shape[0] != end-origin+1:
            raise ValueError(f'Incomplete samples on the native clock: {key}')
        rows[key] = dict(r,time_s=r['time_s'][sl],values=r['values'][sl])
    return rows


def observations(e,d,execution):
    if set(e['packets']) != set(GROUPS):
        raise ValueError('Missing an observation group')
    comparisons = {}
    actual = dict(d)
    local = np.arange(10001)*DT
    actual['time'] = local
    after = 0
    canonical = np.arange(OVERLAP[0],NEW[1]+1)*DT
    for group,count in GROUPS.items():
        item = e['packets'][group]
        path = Path(item['path'])
        if item['columns'] != count or sha256(path) != item['sha256'] or path.resolve().parent != execution.resolve().parent:
            raise ValueError('Missing exact native observation payload: '+group)
        packet = load(path)
        dest = 'native' if group == 'storage' else group
        reference = d[dest]
        if len(packet) != count or packet.keys() != reference.keys() or any(
                r['unit'] != reference[k]['unit'] or r['values'].shape[1] != reference[k]['values'].shape[1]
                for k,r in packet.items()):
            raise ValueError('Changed observed channel identity, width or unit: '+group)
        args = dict(origin=OVERLAP[0],end=NEW[1])
        overlap = trace_window(packet,*OVERLAP,**args)
        comparisons[group] = compare_packet(reference,overlap,*OVERLAP,EVENTS)
        window = trace_window(packet,*NEW,**args)
        comparisons[group]['full_record_clock_max_roundoff_s'] = max(
            float(abs(r['time_s']-canonical).max()) for r in packet.values())
        actual[dest] = {k:dict(r,time_s=local) for k,r in window.items()}
        after += sum(r['values'].size for r in window.values())
    return comparisons, actual, after


def control_volumes(record, window=(20,30)):
    data = record['native_balance']
    metric = record['transient_EQ9_EQ10']
    energy = record['energy_boundaries']
    channels = {v['pipe']:k.upper()+'_fluid' for k,v in metric['channels'].items()}
    groups = {}
    for r in data['components']:
        block,kind = r['block_path'],r['mask_type']
        if kind == 'Pipe (TL)':
            name = channels.get(block,'other_liquid_pipes')
            if '/HoldPipe_' in block:
                name = block.split('/')[1]+'_bed_liquid_pipes'
        elif kind == 'Thermal Mass':
            name = block.split('/')[1]+'_sensible_solid' if '/Subsystem2/NodeMass_' in block else 'HEX_sink_and_load_solids'
        elif kind in ('Endpoint Buffer','Endpoint Chamber','Compliant piston stock'):
            name = {'Endpoint Buffer':'SMA_common_buffer','Endpoint Chamber':'SMA_connecting_chambers',
                    'Compliant piston stock':'SE_piston_liquid_and_elastic_stocks'}[kind]
        else:
            raise ValueError('Unclassified inventory: '+block)
        groups.setdefault(name,[]).append(r)
    if len({r['block_path'] for r in data['components']}) != 97 or any(
            len(groups.get(name,())) != count for name,count in {
                **dict.fromkeys(channels.values(),1),'SMA_bed_liquid_pipes':21,'SE_bed_liquid_pipes':21,
                'SMA_sensible_solid':21,'SE_sensible_solid':21,'SMA_common_buffer':1,
                'SMA_connecting_chambers':2,'SE_piston_liquid_and_elastic_stocks':2,'HEX_sink_and_load_solids':4,
            }.items()):
        raise ValueError('Inventory partition does not cover the same compiled control volumes')
    columns = ('BE_port_mass_kg','endpoint_mass_change_kg','BE_port_energy_J','endpoint_energy_change_J')
    return dict(absolute_window_s=list(window), positive_sign='inward port transfer or increase in stored inventory',
                inventory_rows={k:dict(components=[r['block_path'] for r in rows],
                    **{n:fsum(r[n] for r in rows) for n in columns}) for k,rows in sorted(groups.items())},
                CHEX_sensor=dict(integrated_interface_heat_J=(window[1]-window[0])*metric['all_cycle_CHEX_sensor_W'],
                                 is_interface_heat_not_an_additional_source=True,
                                 native_wall_disagreement_max_W=metric['CHEX_sensor_minus_native_wall_max_abs_W']),
                SMA_pump=dict(signed_hydraulic_work_J=energy['supplemental_SMA_hydraulic_signed_work_J'],
                              counted_as_native_thermal_input_J=energy['native_SMA_source_thermal_input_J']),
                SE_piston_actuator=dict(signed_mechanical_work_into_stocks_J=energy['actual_SE_shaft_signed_work_J']),
                chemical_storage_change_J=energy['solid_chemical_inventory_change_J'],
                combined_external_thermal_J=energy['external_thermal_sources_only_J'],
                expanded_thermal_residual_J=energy['conserved_expanded_thermal_endpoint_residual_J'],
                complete_drive_and_system_COP_qualified=False)


def reset_port_proof(model_path):
    with ZipFile(model_path) as model:
        root = ElementTree.fromstring(model.read('simulink/systems/system_root.xml'))
    blocks = {b.get('Name'):b for b in root.iter('Block')}
    source = blocks['SMAPressureFeedbackResetFromWorkspace']
    integral = blocks['SMAPressurePI_Integrator']
    sink = blocks['ToWorkspace_cv_PI_sma_state']
    params = lambda b: {p.get('Name'):p.text for p in b.findall('P')}
    required = {source.get('SID')+'#out:1':integral.get('SID')+'#in:2',
                integral.get('SID')+'#out:1':sink.get('SID')+'#in:1'}
    found = {src:False for src in required}
    for wire in root.iter('Line'):
        src = wire.findtext("P[@Name='Src']")
        if src in required:
            found[src] |= any(p.text == required[src] for p in wire.iterfind(".//P[@Name='Dst']"))
    if (not all(found.values()) or integral.get('BlockType') != 'Integrator' or
            params(integral).get('ExternalReset') != 'level' or params(source).get('Interpolate') != 'off' or
            params(source).get('VariableName') != 'SMA_pressure_feedback_reset_command' or
            params(sink).get('VariableName') != 'cv_PI_sma_state'):
        raise ValueError('The frozen native PI port does not match the checked reset semantics')
    return required


def checked_terminal_reset(e,plan,pi,proof_path,digest):
    f = verified(proof_path,digest)
    if (f['schema'] != 'ecc_se_terminal_reset_semantics_v1' or f['clock_s'] != DT or f['solver'] != 'ode3' or
            f['MATLAB_release'] != e['MATLAB_release'] or f['external_reset'] != 'level' or
            f['process_pid'] == e['process_pid'] or not f['reset_semantics_verified'] or
            f['native_thermal_network_run'] or f['C3_checkpoint_loaded'] or not f['toy_event_readback_matches'] or
            f['reset_program_path'] != plan['workspace_path'] or f['reset_program_sha256'] != plan['workspace_sha256'] or
            sha256(Path(f['reset_program_path'])) != f['reset_program_sha256'] or
            f['producer_sha256'] != sha256(REPO/'verification/Audit_HeatDriveECC_SETerminalResetSemantics.m')):
        raise ValueError('Reset semantics are not verified by the scoped fixture and frozen native reset program')
    scheduled = dict(zip(f['actual_program_ticks'],f['actual_program_values']))
    if (any((scheduled[t-1],scheduled[t]) != (0,1) for t in (20000,25000,30000)) or
            any(pi[i-1] == 0 or pi[i] != 0 for i in (5000,10000))):
        raise ValueError('The sampled native PI output does not show the registered reset transition')
    return dict(fixture_path=str(proof_path.resolve()),fixture_sha256=digest,
        verified_wires=reset_port_proof(e['model_path']), reset_at_tick=30000,
        reset_command_before_and_at=[scheduled[29999],scheduled[30000]],
        standard_output_before_and_at=pi[-2:].tolist(),
        standard_output_is_post_reset_not_checkpoint_storage=True, native_endpoint_restore_verified=False)


def review(registration,digest,execution,execution_sha,output,*,reset_proof=None):
    s,base,reference,source,w,prior = read_inputs(registration,digest)
    ref,d,plan,init,design,liquid = reference
    e = verified(execution,execution_sha)
    if e['arm'] != 'cycle3' or e['snapshot_error']:
        raise ValueError('Require the completed C3 producer')
    horizons,command = command_evidence(e,execution,ref,d)
    check_execution(e,base,ref,d,digest,OVERLAP[0],NEW[1],'ecc_se_native_c3_execution_v1',True,command_horizons=horizons)
    pfile,ps,p,parent,op_hash = source
    checked_source(e,e['source'],pfile,ps,p,parent,op_hash,WARM[0])
    if (e['process_pid'] == w['process_pid'] or e['warm_gate'] != dict(review_sha256=s['warm_restore_review_sha256'],
            execution_sha256=w['execution_sha256'],same_source_point_sha256=op_hash)):
        raise ValueError('The actual C3 process did not use the independently checked warm source')
    packets,actual,new_values = observations(e,d,execution)
    candidate = _candidate(e,execution,30,OP_NAME,require_nonzero_pi=False)
    pi = packet_scalar(actual['workspace'],'cv_PI_sma_state','model-signal')
    memory = e['candidate']['named_memory']['SMAPressurePI_Integrator']
    direct = memory['min'] == memory['max'] == float(pi[-1])
    reset_context = None if reset_proof is None else checked_terminal_reset(e,plan,pi,*reset_proof)
    record,_ = evaluate_cycle(ref,actual,plan,init,design,liquid,cold_start=False,
                              expected_hex_routes=prior['transient_EQ9_EQ10']['channels'])
    metric = record['transient_EQ9_EQ10']
    metric['start_s'],metric['stop_s'] = 20,30
    drift = observed_drift(split_cycles(d)[1],actual,endpoint_seconds=(20,30))
    exact = all_bitwise(packets)
    gates = {**record['check_results'],
             'pressure_dose_and_full_blow_design':record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
             'C2_overlap_exact':exact}
    if reset_context is None:
        gates['terminal_SMA_PI_matches_actual_state'] = direct
    failed = [k for k,v in gates.items() if not v]
    result = dict(schema=READBACK_SCHEMA, registration_sha256=digest, execution_sha256=execution_sha,
        execution_path=str(execution.resolve()), reviewer_sha256=sha256(Path(__file__)), process_pid=e['process_pid'],
        reference_execution_sha256=base['reference_execution_sha256'], reference_cycle_review_sha256=s['cycle2_review_sha256'],
        source_operating_point_sha256=op_hash, candidate_sha256=candidate, terminal_actual_SMA_PI=float(pi[-1]),
        terminal_saved_SMA_PI=memory['max'], terminal_port_equals_snapshot=direct,
        terminal_reset_context=reset_context, requires_separate_native_terminal_restore=reset_context is not None,
        overlap_ticks=list(OVERLAP), new_cycle_ticks=list(NEW), command_extension=command, no_interpolation=True,
        clock_roundoff_bound_in_ulps=16,
        packet_comparisons=packets, overlap_scalar_values=sum(p['scalar_values'] for p in packets.values()),
        new_cycle_scalar_values=new_values, overlap_bitwise_exact=exact, observed_mechanism_and_design=record,
        control_volume_ledger=control_volumes(record), same_phase_C2_to_C3_drift=drift,
        diagnostic_gate_results=gates, failed_diagnostic_gates=failed, rejected_diagnostic=bool(failed),
        endpoint_eligible_for_bounded_followon_audit=not failed and direct and reset_context is None,
        production_recovery_allowed=False,
        periodic_steady_state=False, table4_eligible=False)
    write(output,result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','execution','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    parser.add_argument('--execution-sha256',required=True)
    parser.add_argument('--terminal-reset-fixture',type=Path)
    parser.add_argument('--terminal-reset-fixture-sha256')
    a = parser.parse_args()
    if bool(a.terminal_reset_fixture) != bool(a.terminal_reset_fixture_sha256):
        parser.error('Pass both the reset fixture path and its hash')
    proof = (a.terminal_reset_fixture,a.terminal_reset_fixture_sha256) if a.terminal_reset_fixture else None
    result = review(a.registration,a.registration_sha256,a.execution,a.execution_sha256,a.output,reset_proof=proof)
    print({k:result[k] for k in ('overlap_scalar_values','new_cycle_scalar_values','overlap_bitwise_exact',
          'failed_diagnostic_gates','endpoint_eligible_for_bounded_followon_audit')})
    if result['rejected_diagnostic']:
        raise SystemExit(2)
