import unittest

from Analyze_HeatDriveECC_HHEXDownstreamC3Cause import budget, contrast, zero_stock_budget


class DownstreamC3CauseTest(unittest.TestCase):
    def stage(self,inlet,outlet,rejection,stored):
        return dict(external_liquid_boundaries={'V2':dict(signed_flow_energy_J=inlet,signed_mass_kg=.01),
                                                'V6':dict(signed_flow_energy_J=-outlet,signed_mass_kg=-.01)},
            pipe=dict(wall_heat_into_fluid_J=-rejection,delta_stored_energy_J=0.),
            stock=dict(wall_heat_into_fluid_J=0.,delta_stored_energy_J=stored),
            combined_stock_and_pipe=dict(delta_stored_energy_J=stored,delta_mass_kg=0.,
                balance=dict(energy_closure_pass=True,mass_closure_pass=True,energy_limit_J=1e-8)))

    def test_positive_rejection_and_weaker_accumulation_have_opposite_effects(self):
        a=budget(self.stage(900.,500.,300.,100.));b=budget(self.stage(950.,560.,330.,60.))
        r=contrast(a,b)
        self.assertEqual(r['C3_minus_C2']['signed_return_energy_J'],60.)
        self.assertEqual(r['return_change_explained_J'],dict(inlet=50.,wall=-30.,storage=40.))
        self.assertEqual(r['additive_reconstruction_residual_J'],0.)
        self.assertEqual(zero_stock_budget(a,b)['additional_rejection_or_inlet_reduction_relative_to_actual_C3_J'],120.)

    def test_signed_face_extraction_rejects_wrong_balance(self):
        with self.assertRaisesRegex(ValueError,'original combined ledger'):
            budget(self.stage(900.,500.,299.,100.))


if __name__=='__main__':
    unittest.main()
