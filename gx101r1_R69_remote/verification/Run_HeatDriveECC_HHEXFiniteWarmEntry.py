"""Test the selected bundle's verified cold-C1 point in a fresh moving MATLAB entry."""
import argparse
import json
from pathlib import Path

from Review_HeatDriveECC_HHEXFiniteColdC1 import CANDIDATE, EXECUTION, model_checks, prerequisites
from Review_HeatDriveECC_SEPrechargedRestoreProbe import MEMORY_WIDTHS
from Run_HeatDriveECC_HHEXDownstreamWarm import ENTRY, ENTRY_TICKS, FACES, common_rows, review_entry
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_SMARoutedWarmHandoff import (
    GROUPS, REPO, arm_packets, info, launch, record, same_record, verify_protected,
)


REG = 'ecc_sma_hhex_finite_bundle_C1_entry_registration_v1'


def registered_source(reg):
    s = record(reg)
    if (s['schema']!=REG or tuple(s['absolute_ticks'])!=ENTRY_TICKS or s['native_step_s']!=.001
            or s['required_trace_identities']!=751 or s['unchanged_command_count']!=28 or s['clock_reference_s']!=0
            or s['minimum_entry_stage1_peak_abs_flow_kg_s']!=.01 or s['checked_stocks_shared_faces']!=FACES
            or s['periodic_gate_eligible'] or s['production_recovery_allowed'] or s['table4_eligible']):
        raise ValueError('Require the registered complete 10 s state on one moving short entry')
    p = s['source_registration']
    c = prerequisites(info(REPO/p['repo_path'],p['sha256']))
    r = record(s['source_result'])
    e,g,q = (record(r[k]) for k in ('execution','readback','terminal_decision'))
    root = Path(c.r['fresh_output_root']).resolve()
    if (Path(s['source_result']['path']).resolve()!=root/'C1_result.json' or
            Path(r['execution']['path']).resolve()!=root/EXECUTION
            or r['schema']!='ecc_sma_hhex_finite_bundle_cold_C1_result_v1' or r['matlab_exit']!=0
            or not same_record(r['registration'],c.reg) or not r['C1_scope_pass'] or not r['candidate_written']
            or r['production_recovery_allowed'] or r['native_periodic_steady_state_qualified'] or r['Table4_eligible']
            or not same_record(g['source'],r['execution']) or not g['C1_scope_pass'] or g['named_channels']!=751
            or not g['C1_original_and_routed_mechanism_pass'] or not g['C1_capacity_pass']
            or not g['separate_HHEX_and_return_diagnostics']['shared_sink_pass'] or not e['collection_complete']
            or e['complete_state_imported'] or not q['written'] or not q['scope_pass'] or q['snapshot_s']!=10
            or q['restart_eligible'] or q['production_recovery_allowed'] or not same_record(q,s['source_operating_point'])
            or Path(q['path']).resolve()!=root/CANDIDATE or q['public_state_group_count']!=73
            or {k:v['width'] for k,v in q['named_public_memory'].items()}!=MEMORY_WIDTHS
            or q['execution_sha256']!=r['execution']['sha256'] or q['readback_sha256']!=r['readback']['sha256']):
        raise ValueError('Require the exact admitted cold-C1 source and its original sealed 10 s state')
    tl,thermal,_ = model_checks(c,e)
    refs = (reg,s['source_result'],s['source_operating_point'],r['execution'],r['readback'],r['terminal_decision'],
            r['logfile'],e['boundary'],e['topology'],e['thermal_topology'],*e['packets'].values())
    c.x['protected'].update({a['path']:a['sha256'] for a in refs})
    c.x['protected'][e['model_path']] = e['model_sha256']
    verify_protected(c.x['protected'])
    t,rows,_ = arm_packets(e,root,0,10000,groups=GROUPS|{'workspace':37})
    common_rows(c.x,rows)
    return s,c,dict(e=e,q=q,t=t,data=rows,tl=tl,thermal=thermal,C1_execution=r['execution'],review=g)


def main(a):
    reg = info(a.registration,a.registration_sha256)
    s,c,c1 = registered_source(reg)
    if a.preflight:
        print('FINITE_C1_HANDOFF_READY: sealed model and exact point, 751 raw source traces')
        return 0
    root = Path(s['fresh_output_root']).resolve()
    root.mkdir(exist_ok=False)
    args = (REPO,a.registration,a.registration_sha256,root,ENTRY,'','')
    receipt = launch(a.matlab,root,ENTRY,args)
    result = dict(schema='ecc_sma_hhex_finite_bundle_C1_entry_result_v1',registration=reg,
                  source_result=s['source_result'],source_operating_point=s['source_operating_point'],
                  entry_matlab=receipt,entry_pass=False,production_recovery_allowed=False,Table4_eligible=False)
    if receipt['completed']:
        e = record(receipt['execution'])
        if not e.get('finite_bundle_C1_origin') or e['process_pid']==c1['e']['pid']:
            raise ValueError('The entry did not load this bundle state in a separate MATLAB process')
        r = dict(entry_registration=reg,minimum_entry_stage1_peak_abs_flow_kg_s=s['minimum_entry_stage1_peak_abs_flow_kg_s'])
        rb, passed = review_entry(r,s,a.registration,c.x,c1,receipt)
        result.update(entry_readback=info(rb),entry_pass=passed)
    verify_protected(c.x['protected'])
    f = root/'finite_bundle_entry_result.json'
    write(f,result)
    print('FINAL_JSON='+json.dumps(info(f)|{'entry_pass':result['entry_pass']}))
    return 0 if result['entry_pass'] else 2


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
