"""Separate the new SMA cooling conversion from the inherited C2 inlet phase."""
import argparse
from pathlib import Path

from Analyze_HeatDriveECC_SMARoutedC3PhaseMargin import phase_margin
from Review_HeatDriveECC_SECompliantCycle import check_producer
from Run_HeatDriveECC_HHEXDownstreamWarm import common_rows, cycle_view, exact_entry, verified_sources
from Run_HeatDriveECC_MechanicalMatrix import commit, write
from Run_HeatDriveECC_SMARoutedWarmC3 import local_cycle, mechanism_context
from Run_HeatDriveECC_SMARoutedWarmHandoff import exact, info, record, same_record, sha256, verify_protected


def observed_cases(a):
    r,_,_,x,old,c1=verified_sources(a)
    result_at=info(a.post_exit,a.post_exit_sha256)
    result=record(result_at)
    proof_at=result['cycle_readback']
    proof,report,terminal=map(record,(proof_at,result['cycle_diagnostics'],result['terminal_decision']))
    e=record(proof['source'])
    if (result['schema']!='ecc_sma_hhex_warm_C2_post_exit_result_v1' or result['new_simulation_calls']!=0
            or not result['C2_scope_pass'] or result['candidate_written'] or result['restart_eligible']
            or terminal['written'] or not proof['post_exit_evidence_only'] or not proof['C2_scope_pass']
            or not proof['C2_original_and_routed_mechanism_pass'] or not proof['C2_capacity_pass']
            or proof['candidate_may_be_quarantined_for_separate_next_seam_audit']
            or not same_record(proof['registration'],info(a.registration,a.registration_sha256))
            or not same_record(report['source'],proof['source']) or not same_record(report['cycle_review'],proof['cycle_review'])
            or not exact(proof['exact_warm_prefix'],751) or proof['exact_warm_prefix']['window_samples']!=501
            or not exact_entry(proof['exact_C1_terminal_entry'],501,
                               record(e['entry_readback'])['physical_window']['checks'])):
        raise ValueError('Require the intended independently read-back C2, without exported state')
    former,template,plan,_,_,_,_,_=mechanism_context(old,x)
    upstream_clock=next(iter(x['groups']['native'].values()))['time_s'][10000:20001]
    t,_,_,shifted,now=cycle_view(x,c1,template,e,Path(proof['source']['path']))
    before=local_cycle(x,common_rows(x,c1['data']),0,0,shifted)
    keep=(result_at,proof_at,result['terminal_decision'],result['cycle_diagnostics'],proof['source'],e['entry_readback'],
          *e['packets'].values())
    protected=x['protected']|{k['path']:k['sha256'] for k in keep}
    cases={'upstream_C2':(former,upstream_clock), 'downstream_C1':(before,c1['t']), 'downstream_C2':(now,t)}
    return result_at,report,protected,x['design'],plan,cases


def main(a):
    result_at,report,protected,_,_,cases=observed_cases(a)
    head=commit()
    producer=info(Path(__file__))
    check_producer(Path(__file__).name,head,producer['sha256'])
    source=info(Path(phase_margin.__code__.co_filename))
    check_producer(Path(source['path']).name,head,source['sha256'])
    rows={}
    for name,(d,clock) in cases.items():
        numbers=phase_margin(d,clock)
        cooling=report['C2_cooling_comparisons'][name]
        if numbers['observed_SMA_new_cooling_maximum_xM']!=cooling['SMA_new_cooling_max_mean_xM']:
            raise ValueError('New-cooling window does not match the independently read-back observations')
        rows[name]=dict(phase=numbers,measured_HHEX_return=cooling)
    verify_protected(protected)
    write(a.output,dict(schema='ecc_sma_hhex_downstream_warm_phase_margin_v1',post_exit_source=result_at,
        analyzer_commit=head,analyzer=producer,phase_inversion_source=source,cycles=rows,simulation_calls=0,
        interpretation='Frozen measured temperature and SE phase can bound further forward conversion; this is not '
                       'a prediction for stage retiming, an alternate HHEX, or steady-periodic phase.',
        existing_scientific_limits_changed=False,periodic_gate_evaluated=False,
        production_recovery_allowed=False,Table4_eligible=False))
    print('PHASE_MARGIN_SHA256='+sha256(a.output))
    return 0


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--registration',type=Path,required=True)
    cli.add_argument('--registration-sha256',required=True)
    cli.add_argument('--post-exit',type=Path,required=True)
    cli.add_argument('--post-exit-sha256',required=True)
    cli.add_argument('--output',type=Path,required=True)
    raise SystemExit(main(cli.parse_args()))
