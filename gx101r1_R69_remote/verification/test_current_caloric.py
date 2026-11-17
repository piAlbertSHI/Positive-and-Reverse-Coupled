"""Current inventory and side-compensator semantics, without native-EOS claims."""
import copy
import json
from pathlib import Path
import unittest

import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CurrentCaloric import mixed_energy,mixed_temperature
from Run_HeatDriveECC_CurrentCaloric import reconstruct
from Run_HeatDriveECC_CurrentCaloricBDF import NewtonTrialModel,bounded_jacobian
from Review_HeatDriveECC_CurrentCaloric import default_helper_compatible
from Run_HeatDriveECC_CaloricCycle import simulate
from HeatDriveECC_CurrentCaloricMetrics import metrics


class CurrentCaloricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(__file__).resolve().parents[1]/'outputs_storage_audit/current_caloric_alignment_20261117/current_caloric_contract.json'
        if sha256(path)!='79E749B0F845D6205A241B51F431FE2A222D75B2B140651024E99A1FEF8D4B58':raise ValueError('Changed physical test fixture')
        cls.contract=json.loads(path.read_text(encoding='utf-8-sig'));cls.model=reconstruct(cls.contract)

    def test_all_97_temperatures_have_unique_explicit_native_mapping(self):
        m=self.model;p=m.unpack(m.initial_state());rows=self.contract['native_storage_mapping']
        self.assertEqual(len(rows),97);self.assertEqual(len({r['native_path'] for r in rows}),97)
        for r in rows:
            group=r['reference_group'];j=r['reference_cell']
            if group in m.components:value=p['T'][group][j]
            else:value=p[{'solid_a':'Ta','solid_r':'Tr','water_chambers':'water_chamber_T','buffer_H':'buffer_T','bus_E':'bus_T'}[group]][j]
            self.assertAlmostEqual(float(value),r['temperature_target_K'],places=10)
        self.assertNotEqual(p['buffer_mass'][1],p['buffer_mass'][2])

    def varied_state(self):
        m=self.model;y=m.initial_state()
        y[m.slices['phase_a']]=np.linspace(.2,.8,21);y[m.slices['phase_r']]=np.linspace(.1,.9,21)
        y[m.slices['solid_a']]=m.capacities['SMA']*np.linspace(5,70,21)
        y[m.slices['solid_r']]=m.capacities['SE']*np.linspace(-10,15,21)
        return y

    def test_side_compensator_is_not_an_unintended_series_mixer(self):
        m=self.model;y=self.varied_state();other=y.copy();j=m.slices['buffer_H'].start
        other[j]=mixed_energy(m.fluids['SMA'],340,m.c['buffer_initial_masses_kg'][0],m.c['buffer_auxiliary_capacity_J_K'][0])
        for stage in (1,2,3,4):
            a=m.evaluate(y,stage)[0];b=m.evaluate(other,stage)[0]
            np.testing.assert_allclose(a,b,rtol=0,atol=2e-9)
            self.assertEqual(a[j],0);self.assertEqual(b[j],0)

    def test_global_energy_includes_both_connecting_chambers(self):
        m=self.model;y=self.varied_state();weights=np.zeros(m.size)
        for name in (*m.components,'solid_a','solid_r','buffer_H','bus_E','water_chambers'):weights[m.slices[name]]=1
        for material,key in (('SMA','phase_a'),('SE','phase_r')):
            weights[m.slices[key]]=-m.c['solid_mass_kg'][material]*m.c['materials'][material]['Delta_h_J_per_kg']/21
        for stage in (1,2,3,4):
            d,p,mechanics=m.evaluate(y,stage)
            self.assertLess(abs(weights@d-d[m.slices['ledgers']][:3].sum()),1e-8)
            self.assertEqual(d[m.slices['buffer_mass_change']].sum(),0)
            self.assertLess(abs(mechanics['force_residual_N']),1e-8)
        changed=y.copy();changed[m.slices['water_chambers'].start]+=.01
        self.assertAlmostEqual(m.inventory_energy(changed)-m.inventory_energy(y),.01,places=10)

    def test_pressure_side_chamber_receives_return_not_compensator_temperature(self):
        m=self.model;y=self.varied_state();p=m.unpack(y);flow=m.c['mass_flow_kg_s']['SMA']
        d=m.transport_rhs(p,1,False)
        self.assertEqual(d[m.slices['water_chambers']][0],flow*(p['water_chamber_h'][1]-p['water_chamber_h'][0]))
        self.assertEqual(d[m.slices['buffer_H']][0],0)

    def test_mixed_auxiliary_capacity_has_dimensional_inverse_and_domain_rejection(self):
        f=self.model.fluids['SE']
        for mass in (.095,.1,.105):
            for t in (276.95,303.15,330):
                self.assertAlmostEqual(mixed_temperature(f,mixed_energy(f,t,mass,4),mass,4),t,places=11)
        for mass,capacity in ((0,4),(-.1,4),(.1,-1)):
            with self.assertRaises(ValueError):mixed_temperature(f,0,mass,capacity)

    def test_old_reference_and_frozen_material_sources_remain_unchanged(self):
        for path,expected in self.contract['input_sha256'].items():
            if Path(path).name in ('HeatDriveECC_StableKernelCandidate.m','HeatDriveECC_ConstitutiveStateVectorStep21_KernelCandidate.m'):
                self.assertEqual(sha256(Path(path)),expected)
        text=Path(__file__).with_name('Run_HeatDriveECC_CurrentCaloric.py').read_text(encoding='utf-8')
        self.assertIn('from Run_HeatDriveECC_CaloricCycle import simulate',text)
        self.assertNotIn('setInitialState',text)

    def test_newton_trial_extension_never_changes_accepted_state_checks(self):
        m=self.model;trial=NewtonTrialModel(m.c,m.fluids);y=self.varied_state()
        for stage in (1,2,3,4):
            np.testing.assert_array_equal(m.evaluate(y,stage)[0],trial.evaluate(y,stage)[0])
        y[m.slices['phase_a'].start]=1.01;before=y.copy()
        with self.assertRaises(ValueError):m.evaluate(y,1)
        trial.evaluate(y,1);np.testing.assert_array_equal(y,before)

    def test_only_default_preserving_phase_check_keyword_is_historically_compatible(self):
        old='def unpack(self,y):\n if min(y)<0 or max(y)>1:raise ValueError()\n return y\n'
        new='def unpack(self,y,*,check_phase=True):\n if check_phase and (min(y)<0 or max(y)>1):raise ValueError()\n return y\n'
        self.assertTrue(default_helper_compatible(old,new))
        self.assertFalse(default_helper_compatible(old,new.replace('return y','return y*2')))

    def test_jacobian_never_perturbs_the_exact_no_feedback_coordinates(self):
        m=self.model;trial=NewtonTrialModel(m.c,m.fluids);y=self.varied_state();before=y.copy()
        independent=[m.slices['buffer_H'].start,*range(m.slices['ledgers'].start,m.slices['ledgers'].stop)]
        def rhs(t,value):
            np.testing.assert_array_equal(value[independent],y[independent])
            return trial.evaluate(value,1)[0]
        jac=bounded_jacobian(rhs,1.,y,m)
        np.testing.assert_array_equal(jac[:,independent],0)
        np.testing.assert_array_equal(y,before)

    def test_accepted_step_metric_observer_is_bitwise_passive(self):
        contract=copy.deepcopy(self.contract);contract['stage_durations_s']=[.01]*4
        m=reconstruct(contract);a,ra=simulate(m,2,.001);observed=[]
        def observe(cycle,stage,begin,end,dense):
            observed.append(metrics(m,dense((begin+end)/2),stage,3638.))
        b,rb=simulate(m,2,.001,step_sink=observe)
        for name in a:np.testing.assert_array_equal(a[name],b[name])
        self.assertEqual(ra['accepted_steps'],rb['accepted_steps'])
        self.assertEqual(ra['RHS_evaluations'],rb['RHS_evaluations']);self.assertTrue(observed)


if __name__=='__main__':unittest.main()
