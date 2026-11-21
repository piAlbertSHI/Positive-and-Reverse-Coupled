from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from Review_HeatDriveECC_HHEXFiniteColdC1 import model_documents


class FiniteC1PersistedEdit(unittest.TestCase):
    def test_accepts_only_the_registered_mask_values_on_the_original_block(self):
        values = {'Dh':.001358732440973515,'Nu_lam':3.66}

        def model(path,dh,nu,*,unit='m',mass='native_capacity', extra='original'):
            body = (f'<System><Block Name="SMAHotPipe"><InstanceData><P Name="Dh">{dh}</P>'
                    f'<P Name="Dh_unit">{unit}</P><P Name="Nu_lam">{nu}</P><P Name="Nu_lam_unit">1</P>'
                    f'<P Name="length">tube_l</P></InstanceData></Block>'
                    f'<Block Name="HotSinkMass"><P Name="mass">{mass}</P></Block></System>')
            with ZipFile(path,'w') as f:
                f.writestr('simulink/systems/system_root.xml','<System/>')
                f.writestr('simulink/systems/system_927.xml',body)
                f.writestr('simulink/configSet0.xml',f'<Configuration>{extra}</Configuration>')

        with TemporaryDirectory() as temp:
            old,new = (Path(temp)/k for k in ('old.slx','new.slx'))
            model(old,'D_e','nuh')
            model(new,values['Dh'],values['Nu_lam'])
            self.assertTrue(model_documents(old,new,values)['other_scientific_XML_equal'])
            for kwargs in ({'unit':'mm'}, {'mass':'other_capacity'}, {'extra':'modified'}):
                model(new,values['Dh'],values['Nu_lam'],**kwargs)
                with self.assertRaises(ValueError):
                    model_documents(old,new,values)
            model(new,values['Dh'],3.7)
            with self.assertRaisesRegex(ValueError,'Wrong stored numeric value'):
                model_documents(old,new,values)


if __name__=='__main__':
    unittest.main()
