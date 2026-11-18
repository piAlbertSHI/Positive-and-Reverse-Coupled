import os
from pathlib import Path
import unittest

import numpy as np

from HeatDriveECC_ConvectiveWall import CompiledWall, ReferenceWall, heat_at_wall, source_transport_tables
from Review_HeatDriveECC_NativeRouteLoss import friction_work_rate
from Run_HeatDriveECC_CaloricSpatialStudy import manufactured_state, rhs_errors, require_budgets
from Run_HeatDriveECC_CaloricWallStudy import PLAN, build_cases, factors
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_MechanicalMatrix import read


class BedWallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=read(PLAN); path=Path(cls.plan['baseline_root'])/'cold_contract.json'
        cls.base=verified(path,cls.plan['baseline_cold_contract_sha256'])
        cls.control=reconstruct(cls.base)
        cls.props=source_transport_tables(cls.plan['native_settings_model'],cls.control)

    def test_wall_balance_zero_flow_and_equal_temperature(self):
        f=self.control.fluids['SMA']; gp=self.props['SMA']
        old=np.asarray([303.15,310.15]); hot=old+7.; gate=170.
        for m in (0.,.0508,-.0508,1e-7,-1e-7):
            w,tw=heat_at_wall(f,gp,.002,.00075,1.884955592e-5,4.3,gate,m,old,old,old,hot)
            self.assertTrue(np.all(abs((hot-w/gate)-tw) <= 2*np.spacing(tw)))
            self.assertTrue(np.all((old<tw)&(tw<hot)))
            if not m:
                gd=f.conductivity(old)*.002/.00075
                np.testing.assert_allclose(w,7.*gate*gd/(gate+gd),atol=1e-11,rtol=0)
            q,_=heat_at_wall(f,gp,.002,.00075,1.884955592e-5,4.3,gate,m,old,old,old,old)
            np.testing.assert_allclose(q,0.,atol=1e-11,rtol=0)

    def test_two_bed_contrasts_include_interaction(self):
        keys=('Eq9_outlet_lift_K','Eq10_SCP_W_g','caloric_advective_W','cold_source_boundary_W','source_net_heat_W')
        results={name:{'metric_window':dict.fromkeys(keys,v)} for name,v in
            (('local_MC42',10.),('SMA_wall',12.),('SE_wall',11.),('both_walls',14.))}
        e=factors(results)[keys[0]]
        self.assertEqual([e['SMA_main_effect'],e['SE_main_effect'],e['interaction_difference_in_differences']],[2.5,1.5,1.])

    def test_pipe_hydraulic_work_uses_both_inward_signs(self):
        self.assertEqual(friction_work_rate(200.,-300.,1e-3,-1e-3),.5)
        self.assertEqual(friction_work_rate(-200.,300.,-1e-3,1e-3),.5)

    @unittest.skipUnless('SE21_CALORIC_TEST_DLL' in os.environ, 'requires compiled wall ABI')
    def test_independent_wall_reference_and_actual_compiled_pair_terms(self):
        for name, model in build_cases(self.base,self.props,self.plan).items():
            k=CompiledWall(model,Path(os.environ['SE21_CALORIC_TEST_DLL'])); r=ReferenceWall(model)
            y=manufactured_state(model)
            for stage in (1,2,3,4):
                with self.subTest(name=name,stage=stage):
                    got=k.evaluate(y,stage,0.); wanted=r.evaluate(y,stage,0.)
                    require_budgets(rhs_errors(model,got,wanted),self.plan['qualification'])
                    diff=got-self.control.evaluate(y,stage)[0]
                    for j,g in enumerate(('a','r')):
                        a,b=model.slices['bed_'+g],model.slices['solid_'+g]
                        np.testing.assert_allclose(diff[a],-diff[b],atol=1e-8,rtol=0)
                        if not (model.c['wall_intervention']['active_mask'] & (1<<j)) or (j and stage in (1,3)):
                            np.testing.assert_allclose(diff[a],0.,atol=1e-8,rtol=0)


if __name__=='__main__': unittest.main()
