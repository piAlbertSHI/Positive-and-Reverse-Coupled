from pathlib import Path
import unittest

from Review_HeatDriveECC_SECompliantCycle import routed_initial_budget
from Run_HeatDriveECC_SMAPlacementNative import (
    FLOW_ORDER, MODEL, REPO, build_layout, connection_nets, document, info, net_set,
    record, root_ports, root_wire_nets, saved_liquid_nets,
)


class ConnectorPlacement(unittest.TestCase):
    def test_readback_output_must_be_a_fresh_sibling(self):
        source = (Path(__file__).with_name('Run_HeatDriveECC_SMAPlacementNative.py')
                  ).read_text(encoding='utf-8')
        self.assertIn("expected_prefix=root.name+'_readback'", source)
        self.assertIn("output.parent!=root.parent", source)

    def test_registered_graph_and_absolute_pressure_taps(self):
        p = record(info(REPO/'outputs_storage_audit/SMA_routed_inventory_20261119'
                        /'registered_SMA_connector_native_placement_plan_20261121.json'))
        if not all(Path(p[k]['path']).is_file() for k in ('original_topology','original_model')):
            self.skipTest('Frozen native C1 binaries not present in this checkout')
        top = record(p['original_topology'])
        old = root_wire_nets(top)
        self.assertGreater(len(old),len(root_ports(net_set(top,'liquid'))))
        chambers,taps,new = build_layout(p,old)
        self.assertEqual(len(chambers),6)
        self.assertEqual(len(taps),8)
        for key in FLOW_ORDER:
            self.assertEqual(sum(c['volume_m3'] for c in chambers if c['parent']==key),
                             p['connector_volume_per_pump_side_m3'])
        for tap in taps:
            self.assertEqual(sum({tap['valve_face'],tap['sensor_path']+':A'}.issubset(n) for n in new),1)
        root = document(p['original_model']['path'])
        mapping = {x.get('Name'):x for x in root.findall('Block')}
        cuts = saved_liquid_nets(top,mapping,old-new)
        self.assertEqual(len(cuts),7)
        self.assertTrue(cuts.issubset(connection_nets(root)))
        self.assertFalse(any(MODEL+'/SMA Pressure Source (TL):'+side in n for side in 'AB'
                             for n in old-new))

    def test_every_extra_temperature_must_be_observed(self):
        budget = dict(authorizes_long_chain_seed=False,temperature_budget_K=.001,
                      common_mass_budget_kg=1e-9,common_expanded_energy_budget_J=1e-6)
        old = [dict(path=f'stock{i}/T',unit='K',abs_error=0.) for i in range(98)]
        routed = dict(schema='ecc_sma_routed_inventory_cold_prefix_v1',
                      routes=[{'block_path':p} for p in ('heat','cold')],
                      actual_common_mass0_kg=2.,actual_common_E0_J=6.)
        stocks = {p:dict(M=[1.],U=[3.]) for p in ('heat','cold')}
        design = {'initialization_admission': budget}
        self.assertTrue(routed_initial_budget(old,design,routed,stocks)['pass_'])
        with self.assertRaises(ValueError):
            routed_initial_budget(old,design,routed,stocks,('private',))
        new=[*old,dict(path='private/T',unit='K',abs_error=.002)]
        added=(MODEL+'/private',)
        self.assertFalse(routed_initial_budget(new,design,routed,stocks,added)['pass_'])
        new[-1]['abs_error']=0.
        self.assertTrue(routed_initial_budget(new,design,routed,stocks,added)['pass_'])
