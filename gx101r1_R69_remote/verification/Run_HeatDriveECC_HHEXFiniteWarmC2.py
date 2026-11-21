"""Run the finite bundle C2 from its exact C1 point and admit the live result only after review."""
import argparse
import json
from pathlib import Path
import sys

from Review_HeatDriveECC_HHEXFiniteColdC1 import diagnostics
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS, compare_packet
from Review_HeatDriveECC_SMARoutedCycle import check_cycle, routed_drift
from Run_HeatDriveECC_HHEXDownstreamC3 import full_gate
from Run_HeatDriveECC_HHEXDownstreamWarm import (
    COLS, CYCLE, CYCLE_REVIEW, CYCLE_TICKS, ENTRY_TICKS, FACES, RETURN, arm_output, common_rows,
    cycle_view, reference_entry,
)
from Run_HeatDriveECC_HHEXFiniteWarmEntry import registered_source
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmC3 import compact_numbers, local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    MODEL, REPO, first_sample, info, launch, record, same_record, sha256, verify_protected, window_physics,
)


REG = 'ecc_sma_hhex_finite_bundle_warm_C2_registration_v1'
TERMINAL = 'QUARANTINE_HHEX_finite_bundle_C2_operating_point.mat'
TERMINAL_SCHEMA = 'ecc_sma_hhex_finite_bundle_warm_C2_terminal_decision_v1'


def checked_inputs(reg):
    r = record(reg)
    if (r['schema']!=REG or tuple(r['absolute_ticks'])!=CYCLE_TICKS or r['native_step_s']!=.001
            or not r['previous_cycle_not_modified'] or not r['terminal_state_held_in_memory_until_review']
            or r['production_recovery_allowed'] or r['table4_eligible']):
        raise ValueError('Require one new, live-admitted native C2')
    k = r['entry_registration']
    entry = info(REPO/k['repo_path'],k['sha256'])
    s,c,c1 = registered_source(entry)
    w = r['qualified_entry_readback']
    old = record(r['qualified_entry_result'])
    evidence = record(w)
    if (not same_record(s['source_operating_point'],r['source_operating_point'])
            or Path(r['qualified_entry_result']['path']).resolve()!=Path(s['fresh_output_root']).resolve()/'finite_bundle_entry_result.json'
            or old['schema']!='ecc_sma_hhex_finite_bundle_C1_entry_result_v1' or not old['entry_pass']
            or not same_record(old['registration'],entry) or not same_record(old['source_result'],s['source_result'])
            or not same_record(old['source_operating_point'],s['source_operating_point'])
            or not same_record(old['entry_readback'],w) or old['production_recovery_allowed'] or old['Table4_eligible']
            or not old['entry_matlab']['completed'] or old['entry_matlab']['process_exit']!=0
            or not same_record(old['entry_matlab']['execution'],evidence['execution'])):
        raise ValueError('The independent named C1 entry is not admitted for this precise state')
    e,witness = reference_entry(r,s,Path(entry['path']),c.x,c1,w)
    if not e['finite_bundle_C1_origin'] or e['process_pid']==c1['e']['pid']:
        raise ValueError('The moving witness must actually import this bundle point in another MATLAB process')
    common_rows(c.x,witness)
    entry_exact = compare_packet(c1['data'],first_sample(witness),ENTRY_TICKS[0],ENTRY_TICKS[0])
    t = next(iter(witness.values()))['time_s']
    active = window_physics(c.x,witness,t,s['minimum_entry_stage1_peak_abs_flow_kg_s'],stock_faces=FACES)
    if entry_exact!=evidence['first_frame'] or active!=evidence['physical_window']:
        raise ValueError('The raw short-run witness did not replay its exact first frame and physical checks')
    refs = (reg,entry,r['qualified_entry_result'],w,evidence['execution'],e['boundary'],
            old['entry_matlab']['logfile'],*e['packets'].values())
    c.x['protected'].update({a['path']:a['sha256'] for a in refs})
    verify_protected(c.x['protected'])
    return r,c,c1,e,witness


def cycle_diagnostics(c, c1, now, t, full, shift, physics):
    before = local_cycle(c.x,common_rows(c.x,c1['data']),0,0,shift)
    diag = diagnostics(c,t,now,full[MODEL,RETURN]['values'][:,0])
    drift = routed_drift(before,now,c.x['design'])
    six = drift['legacy_formula_on_observed_beds_and_sink_stocks']
    if len(six)!=6 or drift['native_periodic_steady_state_qualified']:
        raise ValueError('Only the unchanged one-pair drift statistics may be reported')
    return dict(local_phase_origin_absolute_s=10,C1=c1['review']['separate_HHEX_and_return_diagnostics'],
        C2=diag,C1_transient=c1['review']['transient_metrics'],C2_transient=compact_numbers(physics),
        C1_to_C2_drift=drift,original_six_statistics_all_within_limits_on_this_pair=all(z['within_limit'] for z in six.values()),
        periodic_gate_evaluated=False,production_recovery_allowed=False,Table4_eligible=False)


def audit(a,reg,r,c,c1,entry,witness):
    folder = Path(r['fresh_output_root']).resolve()/CYCLE
    path = folder/'execution.json'
    if a.execution.resolve()!=path:
        raise ValueError('The independent review must use the registered immutable execution')
    src = info(path,a.execution_sha256)
    e = record(src)
    result = dict(schema='ecc_sma_hhex_finite_bundle_warm_C2_readback_v1',source=src,registration=reg,
        entry_readback=r['qualified_entry_readback'],C2_scope_pass=False,C2_original_and_routed_mechanism_pass=False,
        C2_capacity_pass=False,signed_HHEX_and_shared_sink_pass=False,full_cycle_mechanism_evaluated=False,
        candidate_may_be_quarantined_for_separate_next_seam_audit=False,restart_eligible=False,
        native_periodic_steady_state_qualified=False,production_recovery_allowed=False,Table4_eligible=False)
    if e['collection_complete']:
        e,d = arm_output(path,CYCLE,CYCLE_TICKS,reg['sha256'],r['source_operating_point'],c1)
        if (d!=src['sha256'] or not e['finite_bundle_C1_origin'] or not e['terminal_state_held_in_memory_until_review']
                or not same_record(e['entry_readback'],r['qualified_entry_readback'])
                or e['process_pid'] in (entry['process_pid'], c1['e']['pid'])
                or e['independent_readback_source_sha256']!=sha256(Path(__file__))):
            raise ValueError('The full-cycle execution, independent auditor or source was changed')
        check_producer(Path(__file__).name,e['execution_commit'],e['independent_readback_source_sha256'])
        _,template,plan,init,design,routes,prior,_ = mechanism_context(c.old,c.x)
        t,full,clock,shift,now = cycle_view(c.x,c1,template,e,path)
        head = {k:dict(v,time_s=v['time_s'][:501],values=v['values'][:501]) for k,v in full.items()}
        prefix = compare_packet(witness,head,*ENTRY_TICKS,reference_origin=CYCLE_TICKS[0])
        first = compare_packet(c1['data'],first_sample(full),CYCLE_TICKS[0],CYCLE_TICKS[0])
        g,_ = check_cycle(c1['e'],now,plan,init,design,c.x['design'],routes,cold_start=False,stock_faces=FACES)
        if len(g['checks'])!=15 or set(g['checks'])!=set(prior['checks']):
            raise ValueError('The original 15 warm mechanism checks changed')
        m = bool(all(g['checks'].values()))
        cap = bool(g['original_diagnostic_capacity_conditions_met'])
        mechanics = full_gate(prefix,first,m,cap)
        physical = folder/'cycle_02_physics_review.json'
        g['absolute_window_s']=[10,20]
        write(physical,g)
        try:
            diag = cycle_diagnostics(c,c1,now,t,full,shift,g)
        except ValueError as error:
            result['cycle_diagnostics_error'] = str(error)
            diag = None
        signed = diag is not None and diag['C2']['shared_sink_pass']
        if diag is not None:
            file = folder/'C2_diagnostics.json'
            write(file,diag | dict(schema='ecc_sma_hhex_finite_bundle_warm_C2_diagnostics_v1',
                                   source=src,cycle_review=info(physical)))
            result['cycle_diagnostics'] = info(file)
        passed = mechanics and signed
        result.update(C2_scope_pass=passed,C2_original_and_routed_mechanism_pass=m,C2_capacity_pass=cap,
                      signed_HHEX_and_shared_sink_pass=signed,full_cycle_mechanism_evaluated=True,
                      candidate_may_be_quarantined_for_separate_next_seam_audit=passed,
                      C2_cycle_checks=g['checks'],C2_failed_cycle_checks=g['failed_mechanism_checks'],
                      exact_C1_terminal_entry=first,exact_warm_prefix=prefix,cycle_review=info(physical),
                      sample_count=len(t),named_channels=len(full),max_native_clock_roundoff_from_storage_s=clock,
                      sim_wall_s=e['sim_wall_s'],vendor_wall_s=e['vendor_wall_s'])
    else:
        result.update(failure=e['failure'],simulation_calls=e['simulation_calls'],
                      physics_completed=e['physics_completed'],stop_event=e.get('solver_event'),
                      sim_error=e.get('sim_error'),capture_issues=e.get('capture_issues'))
    verify_protected(c.x['protected'])
    result.update(protected_inputs_unchanged=True,rejected_diagnostic=not result['C2_scope_pass'])
    dest = folder/CYCLE_REVIEW
    write(dest,result)
    print('C2_READBACK_JSON='+json.dumps(info(dest)|{'C2_scope_pass':result['C2_scope_pass']}))
    return 0 if result['C2_scope_pass'] else 2


def schedule(a,reg,r,c):
    root = Path(r['fresh_output_root']).resolve()
    root.mkdir(exist_ok=False)
    w = r['qualified_entry_readback']
    run = launch(a.matlab,root,CYCLE,(REPO,a.registration,a.registration_sha256,root,CYCLE,w['path'],w['sha256'],sys.executable))
    folder = root/CYCLE
    summary = dict(schema='ecc_sma_hhex_finite_bundle_warm_C2_result_v1',registration=reg,
        entry_pass=True,reused_existing_entry=True,entry_readback=w,entry_result=r['qualified_entry_result'],
        C2_scope_pass=False,candidate_written=False,cycle_matlab=run,source_operating_point=r['source_operating_point'],
        periodic_gate_evaluated=False,production_recovery_allowed=False,Table4_eligible=False)
    p = folder/CYCLE_REVIEW
    if p.is_file():
        summary['cycle_readback'] = info(p)
        proof = record(summary['cycle_readback'])
        summary['C2_scope_pass'] = proof['C2_scope_pass']
        if 'cycle_diagnostics' in proof:
            record(proof['cycle_diagnostics'])
            summary['cycle_diagnostics'] = proof['cycle_diagnostics']
    p = folder/'terminal_state_decision.json'
    if p.is_file():
        summary['terminal_decision'] = info(p)
        q = record(summary['terminal_decision'])
        if q['written']:
            summary['candidate_written'] = bool(
                run['completed'] and summary['C2_scope_pass'] and run['terminal']['terminal_written']
                and q['schema']==TERMINAL_SCHEMA and q['scope_pass'] and q['snapshot_s']==20
                and q['execution_sha256']==run['execution']['sha256'] and q['registration_sha256']==reg['sha256']
                and run['terminal']['terminal_decision_sha256']==summary['terminal_decision']['sha256']
                and same_record(summary['cycle_readback'],{'path':q['readback_path'],'sha256':q['readback_sha256']})
                and q['public_state_group_count']==73 and {k:x['width'] for k,x in q['named_public_memory'].items()}==MEMORY_WIDTHS
                and not q['restart_eligible'] and not q['production_recovery_allowed']
                and Path(q['path']).resolve()==folder/TERMINAL and sha256(folder/TERMINAL)==q['sha256'])
    verify_protected(c.x['protected'])
    dest = root/'finite_bundle_warm_C2_result.json'
    write(dest,summary)
    print('FINAL_JSON='+json.dumps(info(dest)|{k:summary[k] for k in ('entry_pass','C2_scope_pass','candidate_written')}))
    return 0 if summary['candidate_written'] else 2


def main(a):
    reg = info(a.registration,a.registration_sha256)
    r,c,c1,entry,witness = checked_inputs(reg)
    if a.execution:
        return audit(a,reg,r,c,c1,entry,witness)
    former,_,plan,init,design,routes,prior,_ = mechanism_context(c.old,c.x)
    g,_ = check_cycle(c.x['e'],former,plan,init,design,c.x['design'],routes,cold_start=False)
    if (len(g['checks'])!=15 or g['checks']!=prior['checks'] or not all(g['checks'].values())
            or compact_numbers(g)!=compact_numbers(prior)):
        raise ValueError('The unchanged original warm 15-gate baseline did not replay')
    if a.preflight:
        print('FINITE_BUNDLE_WARM_C2_READY: exact 501-row witness and unchanged 15 warm-gates.')
        return 0
    return schedule(a,reg,r,c)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--preflight',action='store_true')
    mode.add_argument('--execution',type=Path)
    cli.add_argument('--execution-sha256')
    a = cli.parse_args()
    if bool(a.execution)!=bool(a.execution_sha256):
        cli.error('Native readback requires the immutable execution SHA')
    a.registration=a.registration.resolve(strict=True)
    if a.matlab:
        a.matlab=a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
