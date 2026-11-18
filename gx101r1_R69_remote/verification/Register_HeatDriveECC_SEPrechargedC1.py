"""Issue one fresh cold native C1 contract after the independent 20 ms checks."""
import argparse
from pathlib import Path

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


def register(execution,execution_sha,readback,readback_sha,prior_spec,out):
    e=verified(execution,execution_sha);r=verified(readback,readback_sha);s=verified(prior_spec,e['contract_sha256'])
    if (e['window_s']!=[0,.02] or e['OP_imported_or_saved'] or not e['collection_complete'] or not r['gate_results']
            or not all(r['gate_results'].values()) or not r['readiness_for_a_single_separately_registered_native_C1']
            or r['execution_sha256']!=execution_sha or r['recipe_sha256']!=s['matched_precharge_sha256']
            or 'passed_preflight_readback_path' in s):
        raise ValueError('Cannot promote a rejected, unrelated or restarted initialization')
    recipe=verified(Path(s['matched_precharge_path']),s['matched_precharge_sha256'])
    if recipe['native_C1_admission'] or recipe['private_Operating_Point_loaded']:
        raise ValueError('The recipe itself is not authority')
    s.update(passed_preflight_execution_path=str(execution.resolve()),passed_preflight_execution_sha256=execution_sha,
             passed_preflight_readback_path=str(readback.resolve()),passed_preflight_readback_sha256=readback_sha)
    write(out,s)
    print(dict(contract_sha256=sha256(out),required_window_s=[0.,10.],use_preflight_state_as_checkpoint=False))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    for k in ('execution','readback','prior-spec','out'):a.add_argument('--'+k,type=Path,required=True)
    a.add_argument('--execution-sha256',required=True);a.add_argument('--readback-sha256',required=True)
    p=a.parse_args();register(p.execution,p.execution_sha256,p.readback,p.readback_sha256,p.prior_spec,p.out)
