"""Register one uninterrupted two-cycle check with no continuation source."""
import argparse
from pathlib import Path

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


C2_FIELDS = {'continuous_diagnostic_cycles', 'continuous_window_s', 'admitted_C1_contract_path',
             'admitted_C1_contract_sha256', 'admitted_C1_execution_path', 'admitted_C1_execution_sha256',
             'admitted_C1_readback_path', 'admitted_C1_readback_sha256', 'quarantine_terminal_snapshot'}


def register(prior_spec,execution,execution_sha,readback,readback_sha,out):
    e=verified(execution,execution_sha)
    r=verified(readback,readback_sha)
    s=verified(prior_spec,e['contract_sha256'])
    if (e['window_s']!=[0,10] or e['stop_event']!='ReachedStopTime' or not e['collection_complete'] or e['OP_imported_or_saved']
            or r['execution_sha256']!=execution_sha or not r['C1_observed_scope_pass']
            or not r['matched_precharge_and_phase_program']['C1_diagnostic_capacity_conditions_met']
            or r['restart_eligible'] or not s.get('passed_preflight_readback_path')
            or C2_FIELDS.intersection(s)):
        raise ValueError('Require the accepted cold native C1 and unchanged phase program, not its state')
    s.update(continuous_diagnostic_cycles=2,continuous_window_s=[0,20],
             admitted_C1_contract_path=str(prior_spec.resolve()),admitted_C1_contract_sha256=e['contract_sha256'],
             admitted_C1_execution_path=str(execution.resolve()),
             admitted_C1_execution_sha256=execution_sha,admitted_C1_readback_path=str(readback.resolve()),
             admitted_C1_readback_sha256=readback_sha,quarantine_terminal_snapshot=True)
    write(out,s)
    return dict(contract_sha256=sha256(out),window_s=[0.,20.],library_checkpoint_used=False,
                one_quarantined_endpoint_snapshot_if_available=True)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    for k in ('prior-spec','execution','readback','out'):a.add_argument('--'+k,type=Path,required=True)
    a.add_argument('--execution-sha256',required=True);a.add_argument('--readback-sha256',required=True)
    p=a.parse_args();print(register(p.prior_spec,p.execution,p.execution_sha256,p.readback,p.readback_sha256,p.out))
