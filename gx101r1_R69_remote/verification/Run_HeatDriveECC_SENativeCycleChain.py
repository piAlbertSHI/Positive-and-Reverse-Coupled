"""Run a foreground, independently audited chain of native continuation cycles."""
import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from Analyze_HeatDriveECC_CoupledCVBalance import signal
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Review_HeatDriveECC_SECompliantCycle import evaluate_cycle
from Review_HeatDriveECC_SEEndpointCost import checked_logging, checked_packets, compare, restrict, right_window
from Review_HeatDriveECC_SEPrechargedC2 import observed_drift, split_cycles, temperatures
from Review_HeatDriveECC_SEPrechargedRestoreProbe import DT, REPO, _candidate, check_execution
from Review_HeatDriveECC_SEWarmBridge import all_bitwise, checked_source, scalar
from Review_HeatDriveECC_SEWarmC3 import command_evidence, control_volumes, observations, read_inputs
from Run_HeatDriveECC_MechanicalMatrix import read, write
from Run_HeatDriveECC_ReservoirBracket import verified


CYCLE_SCHEMA = 'ecc_se_native_chain_cycle_readback_v1'
SEAM_SCHEMA = 'ecc_se_native_chain_seam_readback_v1'
EXEC_SCHEMA = 'ecc_se_native_chain_execution_v1'
PROGRESS_SCHEMA = 'ecc_se_native_chain_progress_v1'
CANDIDATE = 'QUARANTINE_native_chain_operating_point.mat'
TICKS = 10000
SEAM = 200


def local_cycle(template,packets):
    out = dict(template,time=np.arange(TICKS+1)*DT)
    for g,data in packets.items():
        out['native' if g == 'storage' else g] = {k:dict(r,time_s=out['time']) for k,r in data.items()}
    return out


def thermal_features(data):
    _,_,t,_ = temperatures(data)
    x = signal(data,'ECC_constitutive21_output')[:,42:84]
    means = np.column_stack([q.mean(axis=1) for q in np.split(x,2,axis=1)])
    return dict(T=t[::25].copy(),x=x[::25].copy(),
                ends=np.column_stack((t[-2:,:21].mean(1),t[-2:,21:42].mean(1),t[-2:,42:])),
                phase_extrema=np.stack([np.r_[a.min(0),a.max(0)] for a in (means[:-1],means)]))


def rolling_thermal(history,limits):
    if len(history)<2:
        raise ValueError('Require successive native cycles')
    window = history[-10:]
    # The original last-cycle index includes its terminal row only in the latest cycle.
    ends = np.stack([r['ends'][int(i==len(window)-1)] for i,r in enumerate(window)])
    extrema = np.stack([r['phase_extrema'][int(i==len(window)-1)] for i,r in enumerate(window)])
    t,x = (np.abs(np.diff(np.stack([r[key] for r in window]),axis=0)).ravel() for key in ('T','x'))
    stats = {}
    for prefix,data in (('temperature',t),('phase',x)):
        index = int(np.ceil(.99*data.size))-1
        stats[prefix+'_p99'] = float(np.partition(data,index)[index])
        stats[prefix+'_rms'] = float(np.sqrt(np.mean(data**2)))
    stats.update(temperature_endpoint=float(abs(np.diff(ends,axis=0)).max()),
                 phase_mean_extrema=float(abs(np.diff(extrema,axis=0)).max()))
    gates = {k:dict(value=v,limit=limits[k],within_limit=v<=limits[k]) for k,v in stats.items()}
    # Near is the inherited reporting threshold, not an alternative qualification.
    near = stats['temperature_endpoint']<=.10 and float(t.max())<=.10 and float(x.max())<=2.e-4
    return dict(window_cycles=len(window),same_phase_native_samples=401,current_rolling_limits=gates,
                temperature_same_phase_maximum_K=float(t.max()),phase_same_phase_maximum=float(x.max()),
                near_screen_only=bool(near),
                original_public_periodic_limits_met=all(v['within_limit'] for v in gates.values()),
                public_periodic_pass=len(window)==10 and all(v['within_limit'] for v in gates.values()),
                complete_native_internal_periodicity_verified=False)


def require_passed_review(r,n,chain_sha):
    expected = 'ecc_se_native_c4_readback_v1' if n==4 else CYCLE_SCHEMA
    if (r['schema'] != expected or r['absolute_cycle_ticks'] != [(n-1)*TICKS,n*TICKS] or
            r['production_recovery_allowed'] or r['rejected_diagnostic'] or
            not r['candidate_may_only_enter_bounded_native_restore_audit'] or len(r['diagnostic_gates'])!=15 or
            not all(v is True for v in r['diagnostic_gates'].values()) or
            (n>4 and (r['completed_cycle']!=n or r['chain_registration_sha256']!=chain_sha))):
        raise ValueError(f'C{n} is not a passed same-chain continuation source')


def extension_range(ext,digest,previous):
    """A new bounded range must not change the base chain registration."""
    pair = ext['cycle_range']
    if (ext['schema']!='ecc_se_native_guarded_chain_extension_v1' or ext['base_registration_sha256']!=digest or
            ext['production_recovery_allowed'] or len(pair)!=2 or pair[0]!=previous+1 or
            type(pair[1]) is not int or not pair[0]<=pair[1]<=32):
        raise ValueError('Invalid bounded extension of this native chain')
    return pair


def protected_inputs(ref):
    f = read(REPO/'verification/c200_mainline_freeze_contract.json')
    return {str(REPO/f['result_relative_path']):f['result_sha256'],
            str(REPO/f['checkpoint_relative_path']):f['checkpoint_sha256'],
            str(REPO/'heatdrive_ecc_coupled_se21.slx'):ref['protected_model_sha256'],
            ref['model_path']:ref['model_sha256']}


def verify_protected(paths):
    for p,digest in paths.items():
        if sha256(Path(p))!=digest:
            raise ValueError('Protected model or frozen evidence changed: '+p)


def info(path,digest=None):
    return dict(path=str(path.resolve()),sha256=digest or sha256(path))


def load_commands(e):
    w = e['command_extension']
    if sha256(Path(w['path'])) != w['sha256']:
        raise ValueError('Edited native command witness')
    return loadmat(w['path'],simplify_cells=True,variable_names=['extended_time_s','extended_values'])


def require_command_prefix(previous,advanced):
    for k in ('extended_time_s','extended_values'):
        a,b = previous[k],advanced[k]
        if not np.array_equal(a.view(np.uint64),b[:len(a)].view(np.uint64)):
            raise ValueError('An earlier command tick or value was changed')


class Chain:
    def __init__(self,registration,digest):
        self.registration,self.digest = registration.resolve(),digest
        spec = self.spec = verified(registration,digest)
        if (spec['schema']!='ecc_se_native_guarded_cycle_chain_v1' or spec['bootstrap_cycle']!=4 or
                spec['period_ticks']!=TICKS or spec['seam_ticks']!=SEAM or spec['production_recovery_allowed'] or
                not 5<=spec['max_registered_cycle']<=20):
            raise ValueError('Require the fixed physics native chain proposal')
        p = verified(REPO/spec['endpoint_registration_relative_path'],spec['endpoint_registration_sha256'])
        _,self.base,self.reference,_,_,prior = read_inputs(
            REPO/p['c3_registration_relative_path'],p['c3_registration_sha256'])
        ref,d,*_ = self.reference
        self.routes = prior['transient_EQ9_EQ10']['channels']
        self.protected = protected_inputs(ref)
        verify_protected(self.protected)
        self.max_cycle = spec['max_registered_cycle']
        self.extension = None
        self.extension_anchor = None
        self.reviews = [info(REPO/spec['bootstrap_review_relative_path'],spec['bootstrap_review_sha256'])]
        start = self.read_passed(self.reviews[0],4)
        self.logging = checked_logging(start[1],True)
        c3 = verified(REPO/p['scoped_review_relative_path'],p['scoped_review_sha256'])
        old_file = Path(c3['execution_path'])
        old = verified(old_file,c3['execution_sha256'])
        checks,c3_data,_ = observations(old,d,old_file)
        if not all_bitwise(checks) or c3['rejected_diagnostic']:
            raise ValueError('Invalid C3 precursor evidence')
        self.previous = start
        self.history = [thermal_features(q) for q in (*split_cycles(d),c3_data,start[3])]
        self.limits = {k:v['limit'] for k,v in
                       start[0]['same_phase_C3_to_C4_drift']['legacy_formula_on_observed_beds_and_sink_stocks'].items()}

    def read_passed(self,link,n):
        review_path = Path(link['path'])
        r = verified(review_path,link['sha256'])
        require_passed_review(r,n,self.digest)
        ref,d,*_ = self.reference
        efile = Path(r['execution_path'])
        e = verified(efile,r['execution_sha256'])
        if n>self.spec['max_registered_cycle'] and (not self.extension or
                r.get('chain_extension_sha256')!=self.extension['sha256'] or
                e.get('chain_extension_sha256')!=self.extension['sha256']):
            raise ValueError('Earlier continuation used a different extension')
        if n==4:
            reg = self.spec['bootstrap_registration_sha256']
            verified(REPO/self.spec['bootstrap_registration_relative_path'],reg)
            schema,name,arm = 'ecc_se_native_c4_execution_v1','QUARANTINE_native_C4_operating_point.mat','cycle4'
        else:
            reg = r['registration_sha256'];schema,name,arm = EXEC_SCHEMA,CANDIDATE,'chain_cycle'
        w = ((n-1)*TICKS,n*TICKS)
        horizons,_ = command_evidence(e,efile,ref,d,last_tick=w[1])
        check_execution(e,self.base,ref,d,reg,*w,schema,True,command_horizons=horizons)
        if e['arm']!=arm or r['registration_sha256']!=reg or e['snapshot_error'] or _candidate(
                e,efile,w[1]*DT,name,require_nonzero_pi=False)!=r['candidate_sha256']:
            raise ValueError('Actual endpoint is not the reviewed operating point')
        packets = checked_packets(e,efile,w)
        return r,e,packets,local_cycle(d,packets)

    def allow_extension(self,path,digest):
        e = verified(path,digest)
        first,last = extension_range(e,self.digest,self.max_cycle)
        saved = verified(Path(e['sealed_source_progress_path']),e['sealed_source_progress_sha256'])
        observed = verified(REPO/e['original_thermal_check_relative_path'],e['original_thermal_check_sha256'])
        if (saved['schema']!=PROGRESS_SCHEMA or saved['chain_registration_sha256']!=self.digest or
                saved['latest_mechanism_passed_cycle']!=first-1 or saved['production_recovery_allowed'] or
                observed['schema']!='ecc_se_native_original_thermal_recheck_v1' or
                observed['absolute_ticks']!=[(first-11)*TICKS,(first-1)*TICKS] or
                observed['simulation_executed'] or observed['original_statistics']['periodic_steady_state']):
            raise ValueError('Extension lacks the measured nonperiodic C20 evidence')
        self.extension = info(path,digest)
        self.extension_anchor = saved['completed_reviews']
        self.max_cycle = last

    def resume(self,link):
        p = verified(Path(link['path']),link['sha256'])
        saved = p['completed_reviews']
        if (p['schema']!=PROGRESS_SCHEMA or p['chain_registration_sha256']!=self.digest or
                p['latest_mechanism_passed_cycle']!=len(saved)+3 or len(saved)<=1 or saved[0]!=self.reviews[0] or
                p['production_recovery_allowed'] or p['latest_mechanism_passed_cycle']>self.max_cycle or
                (self.extension_anchor and saved[:len(self.extension_anchor)]!=self.extension_anchor)):
            raise ValueError('Not a verified prior prefix of this chain')
        for n,link in enumerate(saved[1:],5):
            current = self.read_passed(link,n)
            old,e_old,*_ = self.previous
            r,e,*_ = current
            prev = self.reviews[-1]
            checked_source(e,e['source'],Path(prev['path']),prev['sha256'],old,e_old,old['candidate_sha256'],(n-1)*TICKS)
            if r['parent_review_sha256']!=prev['sha256'] or checked_logging(e,True)!=self.logging:
                raise ValueError('An earlier cycle is not in the declared sequence')
            self.history.append(thermal_features(current[3]))
            self.previous = current
            self.reviews.append(link)
        if p['last_candidate']!=self.progress()['last_candidate']:
            raise ValueError('Resume receipt does not name the last passing OP')

    def execution(self,case,arm,job,job_sha,w,terminal):
        r0,e0,*_ = self.previous
        efile = case/arm/(arm+'_execution.json')
        if Path(terminal['file']).resolve()!=efile.resolve() or terminal['arm']!=arm or not terminal['collection_complete']:
            raise ValueError('Wrong actual worker completion receipt')
        e = verified(efile,terminal['sha256'])
        if (e['arm']!=arm or e['chain_registration_sha256']!=self.digest or e['target_cycle']!=job['target_cycle'] or
                e['snapshot_error'] or checked_logging(e,True)!=self.logging):
            raise ValueError('Worker changed part of the physical or observation contract')
        if 'extension' in job and e.get('chain_extension_sha256')!=job['extension']['sha256']:
            raise ValueError('Worker did not accept the same registered extension')
        ref,d,*_ = self.reference
        horizons,_ = command_evidence(e,efile,ref,d,last_tick=w[1])
        check_execution(e,self.base,ref,d,job_sha,*w,EXEC_SCHEMA,True,command_horizons=horizons)
        checked_source(e,e['source'],Path(job['parent_review_path']),job['parent_review_sha256'],
                       r0,e0,r0['candidate_sha256'],w[0])
        require_command_prefix(load_commands(e0),load_commands(e))
        packets = checked_packets(e,efile,w)
        return e,packets,info(efile,terminal['sha256'])

    def run_case(self,matlab,case,n,reused_entry=None,entry_only=False):
        case.mkdir()
        first = (n-1)*TICKS
        short,whole = (first,first+SEAM),(first,first+TICKS)
        parent = self.reviews[-1]
        job = dict(schema='ecc_se_native_chain_cycle_job_v1',chain_registration_path=str(self.registration),
            chain_registration_sha256=self.digest,target_cycle=n,cycle_ticks=list(whole),entry_ticks=list(short),
            parent_review_path=parent['path'],parent_review_sha256=parent['sha256'],production_recovery_allowed=False)
        if n>self.spec['max_registered_cycle']:
            job['extension']=self.extension
        job_file = case/'job.json';write(job_file,job);jsha = sha256(job_file)
        entry_case = case
        prior_link = None
        if reused_entry:
            old_seam_path = Path(reused_entry['path'])
            prior_link = verified(old_seam_path,reused_entry['sha256'])
            entry_case = old_seam_path.parent
            if (old_seam_path.name!='seam_review.json' or not prior_link['bounded_full_cycle_may_start'] or
                    sha256(entry_case/'job.json')!=jsha or prior_link['registration_sha256']!=jsha):
                raise ValueError('Saved seam was not checked for this exact continuation job')
            raw = read_worker_receipt(entry_case,'chain_seam')
        else:
            raw = run_worker(matlab,case,'chain_seam',job_file,jsha)
        small,short_packets,small_link = self.execution(entry_case,'chain_seam',job,jsha,short,raw)
        old,previous,previous_packets,previous_cycle = self.previous
        if small.get('candidate'):
            raise ValueError('Do not save a scratch seam checkpoint')
        compares = compare(previous_packets,restrict(short_packets,first,first,short),first,first,origin=first-TICKS)
        checks = right_window(small,short_packets,self.reference[2],short)
        passed = all_bitwise(compares) and checks['passed']
        seam = dict(schema=SEAM_SCHEMA,registration_sha256=jsha,chain_registration_sha256=self.digest,
                    parent_review_sha256=parent['sha256'],parent_execution_sha256=old['execution_sha256'],
                    execution_path=small_link['path'],execution_sha256=small_link['sha256'],
                    source_operating_point_sha256=old['candidate_sha256'],absolute_ticks=list(short),
                    endpoint_packet_match=compares,right_window_checks=checks,bounded_full_cycle_may_start=passed,
                    production_recovery_allowed=False)
        seam_file = case/'seam_review.json';write(seam_file,seam)
        if not passed:
            return 'seam_rejected'
        if prior_link is not None:
            if seam!=prior_link:
                raise ValueError('Independent readback of saved seam disagrees with the original receipt')
            seam_link = reused_entry
            write(case/'reused_seam.json',seam_link)
        else:
            seam_link = info(seam_file)
        if entry_only:
            return 'bounded_entry_verified'
        raw = run_worker(matlab,case,'chain_cycle',job_file,jsha,seam_link)
        e,packets,execution = self.execution(case,'chain_cycle',job,jsha,whole,raw)
        if (e['process_pid']==small['process_pid'] or e['SMA_reset_command']!=small['SMA_reset_command'] or
                e['entry_proof']!=dict(review_sha256=seam_link['sha256'],entry_sha256=small_link['sha256'],
                                      source_operating_point_sha256=old['candidate_sha256'])):
            raise ValueError('Full cycle did not follow its independently checked seam')
        require_command_prefix(load_commands(small),load_commands(e))
        entry = compare(short_packets,restrict(packets,*short,whole),*short,origin=first,
                        events=(checks['absolute_reset_release_tick'],))
        ref,d,plan,init,design,liquid = self.reference
        cycle = local_cycle(d,packets)
        record,_ = evaluate_cycle(ref,cycle,plan,init,design,liquid,cold_start=False,expected_hex_routes=self.routes)
        t = ((n-1)*10,n*10)
        record['transient_EQ9_EQ10'].update(start_s=t[0],stop_s=t[1])
        candidate = _candidate(e,Path(execution['path']),t[1],CANDIDATE,require_nonzero_pi=False)
        drift = observed_drift(previous_cycle,cycle,endpoint_seconds=t)
        features = thermal_features(cycle)
        rolling = rolling_thermal(self.history+[features],self.limits)
        gates = {**record['check_results'],
                 'diagnostic_pressure_dose_peak':record['matched_precharge_and_phase_program']['diagnostic_capacity_conditions_met'],
                 'verified_independent_entry_exact':all_bitwise(entry)}
        failed = [k for k,v in gates.items() if not v]
        r = dict(schema=CYCLE_SCHEMA,registration_sha256=jsha,chain_registration_sha256=self.digest,
            parent_review_sha256=parent['sha256'],execution_path=execution['path'],execution_sha256=execution['sha256'],
            process_pid=e['process_pid'],completed_cycle=n,absolute_cycle_ticks=list(whole),candidate_sha256=candidate,
            source_operating_point_sha256=old['candidate_sha256'],entry_review=seam_link,entry_comparisons=entry,
            diagnostic_gates=gates,failed_diagnostic_gates=failed,observed_mechanism_and_design=record,
            control_volume_ledger=control_volumes(record,t),consecutive_pair_drift=drift,rolling_thermal_screen=rolling,
            vendor_wall_s=e['vendor_wall_s'],terminal_standard_PI=float(scalar(packets['workspace'],'cv_PI_sma_state','model-signal')[-1]),
            terminal_saved_PI=e['candidate']['named_memory']['SMAPressurePI_Integrator']['max'],
            rejected_diagnostic=bool(failed),candidate_may_only_enter_bounded_native_restore_audit=not failed,
            production_recovery_allowed=False,periodic_steady_state=False,table4_eligible=False)
        if 'extension' in job:
            r['chain_extension_sha256']=job['extension']['sha256']
        path = case/'cycle_review.json';write(path,r)
        if failed:
            return 'cycle_rejected'
        self.reviews.append(info(path))
        self.history.append(features)
        self.previous = r,e,packets,cycle
        write(case/'sealed_progress.json',self.progress())
        return 'rolling_public_thermal_pass' if rolling['public_periodic_pass'] else 'accepted_transient'

    def progress(self):
        r,e,*_ = self.previous
        return dict(schema=PROGRESS_SCHEMA,chain_registration_sha256=self.digest,
                    latest_mechanism_passed_cycle=len(self.reviews)+3,completed_reviews=self.reviews,
                    last_candidate=info(Path(e['candidate']['path']),r['candidate_sha256']),
                    production_recovery_allowed=False)


def run_worker(matlab,case,arm,job_file,digest,entry=None):
    logs = case/(arm+'_process');logs.mkdir()
    args = [str(REPO),str(job_file),digest,str(case/arm),arm]
    if entry is not None: args += [entry['path'],entry['sha256']]
    q = lambda s: "'"+s.replace("'","''")+"'"
    code = 'addpath('+q(str(REPO/'verification'))+'); Run_HeatDriveECC_SEPrechargedRestoreProbe('+','.join(map(q,args))+');'
    out,err = logs/'matlab_stdout.log',logs/'matlab_stderr.log'
    with out.open('xb') as stdout,err.open('xb') as stderr:
        result = subprocess.run([str(matlab),'-wait','-batch',code],cwd=case,stdout=stdout,stderr=stderr,check=False)
    write(logs/'terminal.json',dict(arm=arm,natural_exit_code=result.returncode,stdout=info(out),stderr=info(err)))
    return read_worker_receipt(case,arm)


def read_worker_receipt(case,arm):
    logs = case/(arm+'_process')
    out,err = logs/'matlab_stdout.log',logs/'matlab_stderr.log'
    record = read(logs/'terminal.json')
    if record['arm']!=arm or record['stdout']!=info(out) or record['stderr']!=info(err):
        raise ValueError('Changed or substituted worker logs')
    if record['natural_exit_code'] != 0:
        raise RuntimeError(f"{arm} exited {record['natural_exit_code']}; kept stderr, stdout and any execution receipt")
    lines = [row for row in out.read_bytes().splitlines() if row.startswith(b'FINAL_JSON=')]
    if len(lines)!=1:
        raise ValueError('Expected one final JSON from the actual worker')
    return json.loads(lines[0].split(b'=',1)[1])


def run_chain(chain,matlab,root,stop,reused_entry=None,entry_only=False):
    start = chain.progress()['latest_mechanism_passed_cycle']+1
    if (not start<=stop<=chain.max_cycle or (chain.extension and start<=chain.spec['max_registered_cycle']) or
            (entry_only and (stop!=start or reused_entry is not None))):
        raise ValueError('Requested cycles out of the registered next interval')
    root.mkdir()
    result = 'registered_bound_reached'
    error = None;case = root
    try:
        for n in range(start,stop+1):
            case = root/f'C{n:03d}'
            print(f'NATIVE_CHAIN_BEGIN C{n} from C{n-1}',flush=True)
            code = chain.run_case(matlab,case,n,reused_entry if n==start else None,entry_only)
            print(f'NATIVE_CHAIN_CASE C{n} {code}',flush=True)
            if code!='accepted_transient':
                result=code
                break
    except Exception as exc:
        result='execution_or_audit_error'
        error=str(exc)
    try:
        verify_protected(chain.protected)
    except Exception as exc:
        result='protected_evidence_changed'
        error=str(exc)
    if result.endswith('_rejected') or result.endswith('_error') or result=='protected_evidence_changed':
        write(case/'REJECTED_DO_NOT_RESUME.json',dict(status=result,error=error,last_good=chain.progress(),
                                                    use_failed_candidate=False))
    final = dict(schema='ecc_se_native_chain_exit_v1',status=result,error=error,first_cycle=start,target_cycle=stop,
        final_verified_progress=chain.progress(),production_recovery_allowed=False,
        table4_eligible=False,protected_input_hashes=chain.protected)
    path = root/'chain_final.json';write(path,final)
    print('FINAL_JSON='+json.dumps(dict(path=str(path),sha256=sha256(path),status=result,
                                      latest=final['final_verified_progress']['latest_mechanism_passed_cycle'])))
    return 0 if result in ('registered_bound_reached','rolling_public_thermal_pass','bounded_entry_verified') else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('registration','root','matlab'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--registration-sha256',required=True)
    parser.add_argument('--stop-after',type=int,required=True)
    parser.add_argument('--resume-progress',type=Path)
    parser.add_argument('--resume-progress-sha256')
    parser.add_argument('--reuse-seam',type=Path)
    parser.add_argument('--reuse-seam-sha256')
    parser.add_argument('--extension',type=Path)
    parser.add_argument('--extension-sha256')
    parser.add_argument('--entry-only',action='store_true')
    a = parser.parse_args()
    if bool(a.resume_progress)!=bool(a.resume_progress_sha256):
        parser.error('A resume needs an exact, previously sealed progress file and hash')
    if bool(a.reuse_seam)!=bool(a.reuse_seam_sha256):
        parser.error('Pass both the prior seam receipt and its hash')
    if bool(a.extension)!=bool(a.extension_sha256):
        parser.error('Pass both the extension registration and its hash')
    chain = Chain(a.registration,a.registration_sha256)
    if a.extension:
        chain.allow_extension(a.extension,a.extension_sha256)
    if a.resume_progress:
        chain.resume(info(a.resume_progress,a.resume_progress_sha256))
    reuse = info(a.reuse_seam,a.reuse_seam_sha256) if a.reuse_seam else None
    raise SystemExit(run_chain(chain,a.matlab.resolve(strict=True),a.root.resolve(),a.stop_after,reuse,a.entry_only))
