import json
from pathlib import Path
import unittest

import numpy as np

from Run_HeatDriveECC_SMAPlacementNative import find_net, root_wire_nets
from Run_HeatDriveECC_SMAResistiveCoupled import (
    HEAD_LIMIT, MODEL, REPO, hydraulic_cycle, insert_losses, placement, record,
)


class ResistiveCoupled(unittest.TestCase):
    def test_candidate_cuts_preserve_valve_probes_and_wet_charge(self):
        reg = json.loads((REPO/'outputs_storage_audit/SMA_routed_inventory_20261119'
                          /'preregistered_SMA_resistive_coupled_cold_C1_20261121.json').read_text())
        if not Path(reg['transparent_C1']['path']).is_file():
            self.skipTest('Local native evidence not present')
        admission = record(reg['transparent_C1'])
        src = record(admission['execution'])
        inputs = record(record(admission['failed_readback_result'])['inputs'])
        plan = record(inputs['plan'])
        origin = root_wire_nets(record(src['topology']))
        fits,probes,changed,drop,add = insert_losses(origin,plan,inputs['chambers'])
        sets = lambda rows:{frozenset(x['ports']) for x in rows}
        self.assertEqual(origin-sets(drop)|sets(add),changed)
        self.assertEqual((len(fits),len(probes)),(4,10))
        self.assertEqual({i for i in (1,3) if sum(q['stage']==i for q in fits)==2},{1,3})
        for original_tap in inputs['taps']:
            self.assertIn(original_tap['sensor_path']+':A',find_net(changed,original_tap['valve_face']))
        for fit in fits:
            self.assertIn(fit['path']+':A',find_net(changed,fit['branch']+':B'))
            self.assertIn(fit['path']+':B',find_net(changed,fit['valve_face']))
        for model,face in zip(placement.FLOW_ORDER,'AB'):
            self.assertTrue(any(model+':'+face in r['ports'] for r in drop))
            self.assertEqual(sum(r['volume_m3'] for r in inputs['chambers'] if r['parent']==model),
                             plan['connector_volume_per_pump_side_m3'])

    def test_hydraulic_work_uses_signed_actual_faces_and_exact_windows(self):
        t=np.arange(10001)*.001
        def trace(y, unit='model-signal'):
            return dict(values=np.broadcast_to(y,t.shape)[:,None],unit=unit,time_s=t)
        flow=np.full(10001,-.0508);flow[6000]=-.04825
        ws=dict(pump_pressure_sma_port_a_MPa=trace(.85),pump_pressure_sma_port_b_MPa=trace(.6),
                pressure_command_sma_MPa=trace(-.25),cv_PI_sma_state=trace(-.1),
                mass_flow_sma_stage13_kgps=trace(flow))
        sources={('q_A'):trace(-5e-5,'m^3/s'),('power'):trace(0.,'W')}
        p=hydraulic_cycle(dict(time=t,model=MODEL,workspace={(MODEL,k):v for k,v in ws.items()},
                              sources={(placement.PUMP,k):v for k,v in sources.items()}))
        self.assertAlmostEqual(p['signed_hydraulic_work_J'],125.)
        self.assertAlmostEqual(p['partition_residual_J'],0.)
        self.assertAlmostEqual(p['software_remaining_Pa'],HEAD_LIMIT-250000)
        self.assertAlmostEqual(p['command_tracking_max_abs_Pa'],0.)
        self.assertEqual(p['source_heat_J'],0.)
        self.assertEqual([r['out_of_band_count'] for r in p['flow_windows']],[0,1])
        self.assertEqual([r['samples'] for r in p['flow_windows']],[2351,2351])
