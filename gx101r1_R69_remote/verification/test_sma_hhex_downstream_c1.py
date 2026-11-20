from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import numpy as np

from Review_HeatDriveECC_HHEXDownstreamColdC1 import expected_liquid_nets, protected_xml
from Review_HeatDriveECC_SMARoutedColdProbe import merged_route_heat


class DownstreamColdC1Tests(unittest.TestCase):
    def test_new_root_wires_keep_both_child_pipe_and_probe_attachments(self):
        a={'m/hex:Conn4','m/stock:A','m/hex/pipe:A','m/hex/probe:A'}
        b={'m/stock:B','m/v2:A'}
        c={'m/hex:Conn3','m/v6:B','m/return:A','m/hex/pipe:B'}
        reg={'previous_root_nets':[['m/hex:Conn4','m/stock:A'],list(b),['m/hex:Conn3','m/v6:B','m/return:A']],
             'target_root_nets':[['m/hex:Conn4','m/v2:A'],['m/hex:Conn3','m/stock:B'],
                                 ['m/stock:A','m/v6:B','m/return:A']]}
        immutable={'m/a:A','m/b:B'}
        actual=expected_liquid_nets(set(map(frozenset,(a,b,c,immutable))),reg)
        self.assertEqual(actual,set(map(frozenset,(immutable,
            {'m/hex:Conn4','m/v2:A','m/hex/pipe:A','m/hex/probe:A'},
            {'m/hex:Conn3','m/stock:B','m/hex/pipe:B'},
            {'m/stock:A','m/v6:B','m/return:A'}))))

    def test_merge_only_cancels_the_verified_B_B_face(self):
        t=np.array([0.,1.])
        mk=lambda a,b,q: {n:np.full(2,v) for n,v in zip(('Phi_A','Phi_B','Q_H'),(a,b,q))}
        h,s=mk(10.,-8.,-1.),mk(-6.,8.,0.)
        r=merged_route_heat(t,'hhex',h,s,shared_face='B')
        self.assertEqual(r['common_face_energy_rate_max_W'],0.)
        self.assertEqual(r['merged_total_port_input_J'],3.)
        self.assertEqual(merged_route_heat(t,'hhex',h,s)['common_face_energy_rate_max_W'],4.)

    def test_signature_allows_only_physical_root_lines_and_layout(self):
        def write(p,link,controller):
            with ZipFile(p,'x') as z:
                z.writestr('simulink/configSet0.xml','<ConfigSet/>')
                z.writestr('simulink/systems/system_root.xml',
                    f'<System><Block Name="C">{controller}</Block><Line LineType="Connection">{link}</Line>'
                    '<Line><P Name="Src">10#out:1</P><P Name="Dst">20#in:1</P></Line></System>')
        with tempfile.TemporaryDirectory() as tmp:
            a,b,c=(Path(tmp)/f'{j}.slx' for j in 'abc')
            write(a,'prior','frozen')
            write(b,'target','frozen')
            write(c,'target','changed')
            self.assertEqual(protected_xml(a),protected_xml(b))
            self.assertNotEqual(protected_xml(a),protected_xml(c))

    def test_registered_save_metadata_does_not_hide_diagnostic_value_change(self):
        def write(p,checksum,ver,fields):
            with ZipFile(p,'x') as z:
                z.writestr('simulink/systems/system_root.xml','<System/>')
                z.writestr('simulink/configSet0.xml','<ConfigSet><Object ClassName="simmechanics.DiagnosticsConfigSet">'+
                    ''.join(f'<P Name="SimMechanics{k}">{v}</P>' for k,v in fields)+'</Object></ConfigSet>')
                z.writestr('simulink/blockdiagram.xml',f'<Model><UserParameters><P Name="PhysicalModelingChecksum">'
                    f'{checksum}</P><P Name="PhysicalModelingParameterChecksum">99</P></UserParameters>'
                    f'<ConfigManagerSettings><P Name="ModelVersionFormat">%&lt;AutoIncrement:{ver}&gt;</P>'
                    '</ConfigManagerSettings></Model>')
        with tempfile.TemporaryDirectory() as tmp:
            a,b,c=(Path(tmp)/f'{j}.slx' for j in 'abc')
            write(a,1,'1.14',[('Frame','warning'),('Rigid','error')])
            write(b,2,'1.15',[('Rigid','error'),('Frame','warning')])
            write(c,2,'1.15',[('Rigid','none'),('Frame','warning')])
            self.assertEqual(protected_xml(a),protected_xml(b))
            self.assertNotEqual(protected_xml(a),protected_xml(c))


if __name__=='__main__':
    unittest.main()
