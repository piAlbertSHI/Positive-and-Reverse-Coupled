"""Localize pressure head on the actual two-way liquid route, independent of its surrogate."""
import argparse
from collections import defaultdict, deque
from itertools import combinations
from pathlib import Path

import numpy as np

from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Audit_HeatDriveECC_ThermalConnectivity import wire_nets
from Audit_HeatDriveECC_TLDomainInventory import as_list
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import LIQUID_WIRE
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Screen_HeatDriveECC_SEFullStroke import AUDIT, EXEC_SHA, PISTON, STAGES, actual_openings, packet, pair


MODEL='heatdrive_ecc_coupled_se21'
VALVES=('V1_cold_inlet','V2_hot_return','V3_sma_to_hot','V4_hot_inlet','V5_cold_return','V6_sma_to_chip_cold')


def liquid_walk(topology,side):
    wires=wire_nets(topology,**LIQUID_WIRE)
    nets={port:i for i,group in enumerate(wires) for port in group}
    edges=defaultdict(list)
    expected=set(VALVES[:3] if side=='A' else VALVES[3:])
    for block in topology['blocks']:
        p=block['block_path'];leaf=p.rsplit('/',1)[-1];src=block['source_file']
        if leaf in VALVES and leaf not in expected:
            continue
        tee=src=='fluids.thermal_liquid.pipes_fittings.t_junction'
        if not (src.startswith('foundation.thermal_liquid.') and src.endswith(('.pipe','.flow_sensor'))
                or src=='fluids.thermal_liquid.valves.flow_coefficient_valve' or tee):
            continue
        ports=[topology['vertices'][i-1]['key'] for i in as_list(block['vertex_indices'])]
        if set(ports)!={p+':'+f for f in ('ABC' if tee else 'AB')}:
            raise ValueError('Unexpected multiport through-component')
        for a,b in combinations([nets[k] for k in ports],2):
            edges[a].append((b,p));edges[b].append((a,p))
    beg=nets[PISTON+':'+side];end=nets[PISTON+':'+('B' if side=='A' else 'A')]
    q=deque([(beg,[])]);found={beg};trail=None
    while q:
        x,path=q.popleft()
        if x==end:
            trail=path;break
        for y,p in edges[x]:
            if y not in found:
                found.add(y);q.append((y,path+[p]))
    if trail is None or {p.rsplit('/',1)[-1] for p in trail if p.rsplit('/',1)[-1] in VALVES}!=expected:
        raise ValueError('Cannot witness the expected native through-flow route')
    bed=[p for p in trail if p.startswith(MODEL+'/SE/HoldPipe_')]
    if len(bed)!=21:
        raise ValueError('Expected all 21 actual serial SE bed segments')
    return trail,bed


def analyze(out):
    case=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    d=packet(case);t=d['time'];piston=pair(d,'p','Pa');q0=pair(d,'mdot','kg/s')[:,1];face=pair(d,'face_rho','kg/m^3')
    valve=actual_openings(d);links=case['topologies'];graph=verified(Path(links['tl_path']),links['tl_sha256'])
    p=case['packets']['storage'];f=Path(p['path'])
    if sha256(f)!=p['sha256']:
        raise ValueError('Changed storage packet')
    stock=load(f);rows=[]
    for stage,start,sign in STAGES:
        j=0 if sign>0 else 1;i=round((start+.301)*1000);z=round((start+1.35)*1000)+1;k=slice(i,z)
        if np.any(valve[k,slice(0,3) if sign>0 else slice(3,6)]<.999) or np.any(q0[k]*sign<=0.):
            raise ValueError('Use only the native fully open and positive-flow settled window')
        path,bed=liquid_walk(graph,'A' if sign>0 else 'B')
        ps=[]
        for s in (bed[0],bed[-1]):
            r=stock[s,'p_I']
            if r['values'].shape!=(len(t),1) or not np.array_equal(r['time_s'],t):
                raise ValueError('Pressure moved off the native observation time')
            ps.append(convert(r['values'][k,0],r['unit'],'Pa'))
        a,b=piston[k,j],piston[k,1-j]
        parts=np.column_stack((a-ps[0],ps[0]-ps[1],ps[1]-b));w=(sign*q0[k])/face[k,j]
        if parts.min()<0. or abs(parts.sum(axis=1)-(a-b)).max()>1e-8:
            raise ValueError('Pressure-center partition is not the declared positive in-route head')
        weighted=w@parts/w.sum();fraction=weighted/weighted.sum()
        rows.append(dict(stage=stage,through_path=path,SE_interior_port_pressure_center_pair=[bed[0],bed[-1]],
            samples=z-i,head_weighted_mean_Pa=weighted.tolist(),relative_share=fraction.tolist(),
            pressure_center_interval_range_Pa=np.column_stack((parts.min(axis=0),parts.max(axis=0))).tolist(),
            max_hypothetical_recovery_outside_bed_centers_percent=float(100*(fraction[0]+fraction[2]))))
    report=dict(schema='ecc_se_conservative_native_head_partition_v1',source_sha256=sha256(Path(__file__)),
        C1_execution_sha256=EXEC_SHA,typed_TL_sha256=links['tl_sha256'],drive_sha256=case['packets']['drive']['sha256'],storage_sha256=p['sha256'],
        pieces=['supply chamber to first bed pressure center','first to last SE bed pressure center','last bed pressure center to receiver'],
        pressure_head_weighted_by_actual_supply_volume_rate=True,separate_accessory_or_viscous_heat_identified=False,stages=rows)
    write(out,report)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();r=analyze(a.output);print([(s['stage'],s['relative_share']) for s in r['stages']])
