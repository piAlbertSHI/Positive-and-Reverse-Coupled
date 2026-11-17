"""An imposed temperature has a reaction heat, not fictitious zero capacity."""
import copy
import json
from pathlib import Path
import unittest
import numpy as np

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CaloricCoupling import CaloricFluid
from Reference_HeatDriveECC_FixedColdCaloric import FixedColdCaloricCycle
from Run_HeatDriveECC_CurrentCaloric import reconstruct,material_scope_matches


class FixedColdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(__file__).resolve().parents[1]/'outputs_storage_audit/current_caloric_alignment_20261117/fixed_cold_caloric_contract.json'
        if sha256(path)!='CCB7D27D973702500FEAE63A74D920512711493BB125C992DD7DE2FBB5205BF3':raise ValueError('Changed fixed-boundary fixture')
        cls.c=json.loads(path.read_text(encoding='utf-8-sig'))
        cls.f={m:CaloricFluid(r['temperature_K'],r['cp_J_kgK'],r['conductivity_W_mK'],r['fixed_density_kg_m3'],r['reference_temperature_K']) for m,r in cls.c['fluid_caloric_contracts'].items()}
        cls.m=FixedColdCaloricCycle(cls.c,cls.f)

    def test_initial_constraint_is_not_a_warm_state_reset(self):
        m=self.m;y=m.initial_state();before=y.copy()
        for stage in (1,2,3,4):
            d,p,_=m.evaluate(y,stage);np.testing.assert_array_equal(y,before)
            self.assertEqual(d[m.slices['bus_E'].start+2],0)
            self.assertEqual(p['bus_T'][2],m.c['cold_reservoir_K'])
        c=copy.deepcopy(self.c);c['initial']['bus_T_K'][2]+=.1
        with self.assertRaises(ValueError):FixedColdCaloricCycle(c,self.f)

    def test_reaction_heat_closes_external_energy_in_all_stages(self):
        m=self.m;y=m.initial_state();y[m.slices['phase_a']]=.3;y[m.slices['phase_r']]=.7
        y[m.slices['solid_a']]=m.capacities['SMA']*50;y[m.slices['solid_r']]=m.capacities['SE']*-10
        weights=np.zeros(m.size)
        for key in (*m.components,'solid_a','solid_r','buffer_H','bus_E','water_chambers'):weights[m.slices[key]]=1
        for material,key in (('SMA','phase_a'),('SE','phase_r')):
            weights[m.slices[key]]=-m.c['solid_mass_kg'][material]*m.c['materials'][material]['Delta_h_J_per_kg']/m.n
        for stage in (1,2,3,4):
            d,p,_=m.evaluate(y,stage)
            external=d[m.slices['ledgers']][:3].sum()+d[m.slices['cold_reservoir_heat']].sum()
            self.assertLess(abs(weights@d-external),1e-8)
        initial=m.initial_state();other=initial.copy();other[m.slices['cold_reservoir_heat']]=.01
        self.assertAlmostEqual(m.balance(other,initial)['net_energy_residual_J'],-.01)
        self.assertEqual(m.inventory_energy(other),m.inventory_energy(initial))

    def test_all_three_actual_temperature_sources_remain_explicit(self):
        self.assertEqual(len(self.c['temperature_source_mapping']),3)
        hit=self.c['boundary_correction']['actual_temperature_source']
        row=next(r for r in self.c['temperature_source_mapping'] if r['source_path']==hit)
        self.assertIn(self.c['boundary_correction']['actual_clamped_stock']+':M',row['same_net_keys'])

    def test_factory_selects_fixed_source_without_changing_free_historical_contract(self):
        self.assertIsInstance(reconstruct(self.c),FixedColdCaloricCycle)
        free=copy.deepcopy(self.c);free.pop('cold_boundary_mode')
        self.assertNotIsInstance(reconstruct(free),FixedColdCaloricCycle)

    def test_material_parity_scope_cannot_transfer_across_material_parameter_changes(self):
        root=Path(__file__).resolve().parents[1]/'outputs_storage_audit/current_caloric_alignment_20261117'
        proof=json.loads((root/'material_parity_review_r1.json').read_text(encoding='utf-8-sig'))
        self.assertTrue(material_scope_matches(self.c,root/'fixed_cold_caloric_contract.json',proof))
        changed=copy.deepcopy(self.c);changed['kinetics']['drive_width_a_Pa']*=2
        self.assertFalse(material_scope_matches(changed,root/'fixed_cold_caloric_contract.json',proof))


if __name__=='__main__':unittest.main()
