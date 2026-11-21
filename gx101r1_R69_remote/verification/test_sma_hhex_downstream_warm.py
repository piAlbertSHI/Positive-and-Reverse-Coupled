import argparse
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import Run_HeatDriveECC_HHEXDownstreamWarm as m


class DownstreamWarmTests(unittest.TestCase):
    def test_entry_needs_every_trial_channel_and_six_physical_witnesses(self):
        p=dict(trace_keys=751,bitwise_matching_trace_keys=751,window_samples=1)
        c={n:True for n in 'flow pressure1 pressure2 phase ledger pump'.split()}
        self.assertTrue(m.exact_entry(p,501,c))
        self.assertFalse(m.exact_entry(dict(p,bitwise_matching_trace_keys=750),501,c))
        self.assertFalse(m.exact_entry(p,500,c))
        self.assertFalse(m.exact_entry(p,501,dict(c,ledger=False)))
        self.assertFalse(m.exact_entry(p,501,{n:v for n,v in c.items() if n!='ledger'}))

    def test_rejected_entry_does_not_allocate_or_start_C2(self):
        with tempfile.TemporaryDirectory() as f:
            base=Path(f)
            r=dict(fresh_output_root=str(base/'full'),entry_registration=dict(sha256='entry'))
            s=dict(fresh_output_root=str(base/'entry'))
            reg=base/'sealed.json'
            reg.write_text('{}',encoding='utf-8')
            a=argparse.Namespace(registration=reg,registration_sha256=m.sha256(reg),matlab='fake')
            with (patch.object(m,'launch',return_value=dict(completed=True)) as runner,
                  patch.object(m,'review_entry',side_effect=ValueError('wrong actual entry')),
                  patch('builtins.print')):
                self.assertEqual(m.schedule(a,r,s,reg,dict(protected={}),{},{}),2)
            self.assertEqual(runner.call_count,1)
            self.assertFalse(Path(r['fresh_output_root']).exists())
            output=Path(s['fresh_output_root'])/'warm_C2_result.json'
            self.assertEqual(m.record(m.info(output))['entry_readback_error'],'ValueError: wrong actual entry')

    def test_diagnostic_report_failure_cannot_change_terminal_admission(self):
        decision=dict(C2_scope_pass=True,candidate_written=True)
        with patch.object(m,'write_diagnostics',side_effect=KeyError('cycle_review')) as report:
            m.attach_diagnostics(decision,Path('.'),dict(full_cycle_mechanism_evaluated=True),{},{},{})
        report.assert_called_once()
        self.assertTrue(decision['C2_scope_pass'])
        self.assertTrue(decision['candidate_written'])
        self.assertEqual(decision['cycle_diagnostics_error'],"KeyError: 'cycle_review'")

    def test_terminal_reacquisition_requires_the_entire_old_trace(self):
        p=dict(trace_keys=751,bitwise_matching_trace_keys=751,window_samples=10001)
        self.assertTrue(m.entire_replay_is_exact(p))
        self.assertFalse(m.entire_replay_is_exact(dict(p,window_samples=501)))
        self.assertFalse(m.entire_replay_is_exact(dict(p,bitwise_matching_trace_keys=750)))

    def test_reacquisition_launches_only_one_cycle_and_reuses_entry(self):
        with tempfile.TemporaryDirectory() as f:
            base=Path(f);entry=base/'entry';entry.mkdir()
            root=base/'warm';reg=base/'reg.json';reg.write_text('{}',encoding='utf-8')
            r=dict(fresh_output_root=str(root),terminal_reacquisition={})
            s=dict(fresh_output_root=str(entry));b=dict(path=str(entry/'original.json'),sha256='entry')
            arrival=dict(path=str(base/'previous.json'),sha256='previous')
            a=argparse.Namespace(registration=reg,registration_sha256=m.sha256(reg),matlab='fake')
            with (patch.object(m,'reacquisition_reference',return_value=(arrival,{},b,{})),
                  patch.object(m,'reference_entry') as validate,
                  patch.object(m,'launch',return_value=dict(completed=False)) as runner,
                  patch('builtins.print')):
                self.assertEqual(m.schedule(a,r,s,reg,dict(protected={}),{},{}),2)
            validate.assert_called_once()
            runner.assert_called_once()
            _,launched,arm,args=runner.call_args.args
            self.assertEqual((launched,arm),(root,m.CYCLE))
            self.assertEqual(args[5:7],(b['path'],b['sha256']))
            self.assertEqual(list(entry.iterdir()),[])
            result=m.record(m.info(root/'warm_C2_result.json'))
            self.assertTrue(result['reused_existing_entry'])
            self.assertFalse(result['candidate_written'])


if __name__=='__main__':
    unittest.main()
