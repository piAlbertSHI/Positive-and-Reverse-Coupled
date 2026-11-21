"""Verify a moving 20 s handoff on the admitted finite-bundle model."""
import argparse
import json
from pathlib import Path

from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS
from Run_HeatDriveECC_HHEXDownstreamC3 import ENTRY, SEAM, preflight, review_entry
from Run_HeatDriveECC_HHEXDownstreamWarm import COLS, CYCLE, CYCLE_TICKS, arm_output
from Run_HeatDriveECC_HHEXFiniteWarmC2 import TERMINAL, TERMINAL_SCHEMA, checked_inputs
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    REPO, exact, info, launch, record, same_record, verify_protected,
)


REG = 'ecc_sma_hhex_finite_bundle_C2_entry_registration_v1'


def registered_C2(reg):
    c = record(reg)
    if (c['schema']!=REG or tuple(c['seam_ticks'])!=SEAM or c['native_step_s']!=.001
            or c['command_end_tick']!=30000 or c['minimum_entry_stage1_peak_abs_flow_kg_s']!=.01
            or c['entry_saves_state'] or c['production_recovery_allowed'] or c['table4_eligible']):
        raise ValueError('Require the native 20 s same-model entry check')
    base = c['C2_registration']
    r2 = info(REPO/base['repo_path'],base['sha256'])
    r,ctx,c1,_,_ = checked_inputs(r2)
    z = record(c['C2_result'])
    run = z['cycle_matlab']
    p,q,d = (record(z[k]) for k in ('cycle_readback','terminal_decision','cycle_diagnostics'))
    root = Path(r['fresh_output_root']).resolve()
    if (Path(c['C2_result']['path']).resolve()!=root/'finite_bundle_warm_C2_result.json'
            or Path(c['fresh_output_root']).resolve()==root or not same_record(z['registration'],r2)
            or z['schema']!='ecc_sma_hhex_finite_bundle_warm_C2_result_v1'
            or not z['entry_pass'] or not z['reused_existing_entry'] or not same_record(z['entry_readback'],r['qualified_entry_readback'])
            or not z['C2_scope_pass'] or not z['candidate_written'] or z['production_recovery_allowed'] or z['Table4_eligible']
            or not run['completed'] or run['process_exit']!=0 or not run['terminal']['terminal_written']
            or not p['C2_scope_pass'] or not p['C2_original_and_routed_mechanism_pass'] or not p['C2_capacity_pass']
            or not p['signed_HHEX_and_shared_sink_pass'] or not p['full_cycle_mechanism_evaluated']
            or len(p['C2_cycle_checks'])!=15 or not all(p['C2_cycle_checks'].values()) or p['sample_count']!=10001
            or not exact(p['exact_warm_prefix'],COLS) or p['exact_warm_prefix']['window_samples']!=501
            or not exact(p['exact_C1_terminal_entry'],COLS) or p['exact_C1_terminal_entry']['window_samples']!=1
            or not same_record(p['source'],run['execution']) or not same_record(p['registration'],r2) or p['restart_eligible']
            or not same_record(d['source'],run['execution']) or not d['C2']['shared_sink_pass']
            or q['schema']!=TERMINAL_SCHEMA or not q['written'] or not q['scope_pass'] or q['snapshot_s']!=20
            or q['restart_eligible'] or q['production_recovery_allowed'] or q['public_state_group_count']!=73
            or {k:v['width'] for k,v in q['named_public_memory'].items()}!=MEMORY_WIDTHS
            or q['registration_sha256']!=r2['sha256'] or q['execution_sha256']!=run['execution']['sha256']
            or q['readback_sha256']!=z['cycle_readback']['sha256']
            or run['terminal']['terminal_decision_sha256']!=z['terminal_decision']['sha256']
            or not same_record(q,c['C2_operating_point']) or Path(q['path']).resolve()!=root/CYCLE/TERMINAL):
        raise ValueError('Require the live admitted finite-bundle C2 and its original 20 s full state')
    src = run['execution']
    path = Path(src['path'])
    if path.resolve()!=root/CYCLE/'execution.json':
        raise ValueError('Unexpected bundle C2 execution path')
    e,sha = arm_output(path,CYCLE,CYCLE_TICKS,r2['sha256'],r['source_operating_point'],c1)
    if sha!=src['sha256'] or not e['finite_bundle_C1_origin'] or not e['terminal_state_held_in_memory_until_review']:
        raise ValueError('The bundle C2 origin changed')
    refs = (reg,r2,c['C2_result'],c['C2_operating_point'],run['logfile'],src,z['cycle_readback'],z['terminal_decision'],
            z['cycle_diagnostics'],p['cycle_review'],e['boundary'],*e['packets'].values())
    ctx.x['protected'].update({item['path']:item['sha256'] for item in refs})
    verify_protected(ctx.x['protected'])
    return c,ctx,c1,dict(e=e,result=z,proof=p,q=q,execution=src)


def main(a):
    reg = info(a.registration,a.registration_sha256)
    c,ctx,c1,src = registered_C2(reg)
    preflight(c,ctx.x,c1,ctx.old,src)
    if a.preflight:
        print('FINITE_BUNDLE_C2_HANDOFF_READY: exact admitted original 20 s point and native ledger replay.')
        return 0
    root = Path(c['fresh_output_root']).resolve()
    root.mkdir(exist_ok=False)
    run = launch(a.matlab,root,ENTRY,(REPO,a.registration,a.registration_sha256,root,ENTRY,'',''))
    r = dict(schema='ecc_sma_hhex_finite_bundle_C2_entry_result_v1',registration=reg,
        C2_result=c['C2_result'],source_operating_point=c['C2_operating_point'],
        entry_matlab=run,entry_pass=False,production_recovery_allowed=False,Table4_eligible=False)
    if run['completed']:
        e = record(run['execution'])
        if not e['finite_bundle_C2_origin'] or e['process_pid']==c1['e']['pid']:
            raise ValueError('The 20 s entry did not import the admitted point in a new process')
        q,passed = review_entry(a,c,ctx.x,c1,src,run)
        r.update(entry_readback=q,entry_pass=passed)
    verify_protected(ctx.x['protected'])
    p = root/'finite_bundle_C2_entry_result.json'
    write(p,r)
    print('FINAL_JSON='+json.dumps(info(p)|{'entry_pass':r['entry_pass']}))
    return 0 if r['entry_pass'] else 2


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--registration',type=Path,required=True)
    p.add_argument('--registration-sha256',required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--matlab',type=Path)
    mode.add_argument('--preflight',action='store_true')
    a = p.parse_args()
    a.registration=a.registration.resolve(strict=True)
    if a.matlab:
        a.matlab=a.matlab.resolve(strict=True)
    raise SystemExit(main(a))
