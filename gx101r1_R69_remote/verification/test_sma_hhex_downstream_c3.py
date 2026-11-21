from argparse import Namespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import Run_HeatDriveECC_HHEXDownstreamC3 as m


class DownstreamC3Tests(unittest.TestCase):
    def test_full_gate_requires_both_parities_all_mechanisms_and_capacity(self):
        prefix=dict(trace_keys=751,bitwise_matching_trace_keys=751,window_samples=501)
        entry=dict(prefix,window_samples=1)
        self.assertTrue(m.full_gate(prefix,entry,True,True))
        self.assertFalse(m.full_gate(dict(prefix,window_samples=500),entry,True,True))
        self.assertFalse(m.full_gate(prefix,dict(entry,bitwise_matching_trace_keys=750),True,True))
        self.assertFalse(m.full_gate(prefix,entry,False,True))
        self.assertFalse(m.full_gate(prefix,entry,True,False))

    def setup_case(self, folder):
        p=Path(folder);reg=p/'r.json';reg.write_text('{}',encoding='utf-8');root=p/'output'
        a=Namespace(registration=reg,registration_sha256=m.sha256(reg),matlab='mock')
        return a,dict(fresh_output_root=str(root),C2_operating_point={'path':'isolated','sha256':'terminal'}),root

    def test_failed_moving_entry_never_starts_full_C3(self):
        with tempfile.TemporaryDirectory() as f:
            a,c,root=self.setup_case(f)
            with (patch.object(m,'launch',return_value={'completed':True}) as launch,
                  patch.object(m,'review_entry',return_value=({'path':'checked','sha256':'witness'},False)),
                  patch('builtins.print')):
                self.assertEqual(m.schedule(a,c,{'protected':{}},{},{},{}),2)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[2],m.ENTRY)
            self.assertFalse((root/m.ARM).exists())
            self.assertFalse(m.record(m.info(root/'warm_C3_result.json'))['candidate_written'])

    def test_rejected_full_cycle_preserves_report_without_qualifying_restart(self):
        with tempfile.TemporaryDirectory() as f:
            a,c,root=self.setup_case(f)

            def launch(_, __, arm, args):
                if arm==m.ENTRY:
                    return {'completed':True}
                self.assertEqual(args[5:7],('checked','witness'))
                scope=root/arm;scope.mkdir()
                m.write(scope/m.CYCLE_REVIEW,{'C3_scope_pass':False,'full_cycle_mechanism_evaluated':False})
                m.write(scope/'terminal_state_decision.json',{'written':False})
                return {'completed':False,'process_exit':1}

            with (patch.object(m,'launch',side_effect=launch) as runner,
                  patch.object(m,'review_entry',return_value=({'path':'checked','sha256':'witness'},True)),
                  patch('builtins.print')):
                self.assertEqual(m.schedule(a,c,{'protected':{}},{},{},{}),2)
            self.assertEqual([i.args[2] for i in runner.call_args_list],[m.ENTRY,m.ARM])
            proof=m.record(m.info(root/'warm_C3_result.json'))
            self.assertTrue(proof['entry_pass'])
            self.assertFalse(proof['C3_scope_pass'])
            self.assertFalse(proof['candidate_written'])
            self.assertIn('cycle_readback',proof)


if __name__=='__main__':
    unittest.main()
