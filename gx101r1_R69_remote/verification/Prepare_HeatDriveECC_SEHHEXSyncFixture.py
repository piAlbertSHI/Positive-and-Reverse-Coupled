"""Bind the HHEX synchronous fixture to actual C27 heat and frozen parameters."""
import argparse
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import h5py
import numpy as np
from scipy.io import savemat

from Audit_HeatDriveECC_NativeInventoryCatalog import convert
from Review_HeatDriveECC_SEEndpointCost import checked_packets
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified
from Run_HeatDriveECC_SENativeCycleChain import REPO, info, sha256


LINKS = ('HotSinkSMAFluidLink','HotSinkFluidLink','HotSinkAmbientLink')
EXPECTED_EXPRESSIONS = ('hot_sink_sma_fluid_G_W_per_K','hot_sink_fluid_G_W_per_K','hot_sink_ambient_G_W_per_K')


def backward_euler(T0, boundaries, G, capacity, dt):
    if (not np.isfinite(T0) or np.asarray(boundaries).ndim!=2 or not len(boundaries) or
            np.shape(G)!=(boundaries.shape[1],) or not np.isfinite(boundaries).all() or
            not np.isfinite(G).all() or np.any(G<=0) or not np.isfinite([capacity,dt]).all() or min(capacity,dt)<=0):
        raise ValueError('Require finite traces, positive step, conductance and storage')
    T=np.empty(len(boundaries)); T[0]=T0
    factor=dt/(capacity+dt*G.sum())
    for i in range(1,len(T)):
        T[i]=T[i-1]+factor*np.dot(G,boundaries[i]-T[i-1])
    return T,G*(T[:,None]-boundaries)


def native_parameters(model, subsystem):
    with ZipFile(model) as slx:
        root=ElementTree.fromstring(slx.read('simulink/systems/system_root.xml'))
        parent,=(b for b in root.findall('Block') if b.attrib['Name']==subsystem)
        system=parent.find('System').attrib['Ref']
        return {b.attrib['Name']:{p.attrib['Name']:p.text for p in b.iter('P')} for b in ElementTree.fromstring(
            slx.read(f'simulink/systems/{system}.xml')).findall('Block')}


def prepare(a):
    proof=verified(a.interface,a.interface_sha256)
    if (proof['schema']!='ecc_se_native_hhex_split_interface_v1' or
            not proof['observed_conserving_cut']['sides_separate'] or proof['operating_point_transport_allowed']):
        raise ValueError('Require the original conservative interface readback')
    source=proof['source_cycle']; r=verified(Path(source['path']),source['sha256'])
    e_path=Path(r['execution_path']); e=verified(e_path,r['execution_sha256'])
    if (r['completed_cycle']!=27 or r['absolute_cycle_ticks']!=[260000,270000] or r['rejected_diagnostic'] or
            not all(r['diagnostic_gates'].values())):
        raise ValueError('Wrong native cycle scope')
    p=checked_packets(e,e_path,(260000,270000)); bus=proof['compiled_stock']; bus_path=bus['block_path']
    hhex=bus_path.rsplit('/',1)[0]; model=Path(e['model_path'])
    if sha256(model)!=e['model_sha256']:raise ValueError('Frozen model changed')
    source_opts=REPO/'outputs_storage_audit/SE_continuous_C2_20261118/preregistered_native_C2.json'
    c2=verified(source_opts,'742CE3FA78C2E7C63EDE40C8D8D4108AC8283E8125F3FD343058F72EFB2A118A')
    plan=verified(Path(c2['blow_plan_path']),c2['blow_plan_sha256'])
    work=Path(plan['workspace_path']); sh=plan['workspace_sha256']
    if sha256(work)!=sh:raise ValueError('Frozen model workspace changed')
    b=native_parameters(model,hhex.rsplit('/',1)[-1]); expressions=[]
    for name in LINKS:
        q=b[name]
        if (q['SourceFile']!='foundation.thermal.elements.conduction' or
                q['wall_geometry']!='foundation.enum.ConductionWallGeometry.Planar' or
                q['thermal_type']!='foundation.enum.ConstantVariableTabulated.Constant' or q['area']!='1' or
                q['area_unit']!='m^2' or q['thickness']!='1' or q['thickness_unit']!='m' or q['th_cond_unit']!='W/(K*m)'):
            raise ValueError('Require original constant planar links with unit area and thickness')
        expressions.append(q['th_cond'])
    if tuple(expressions)!=EXPECTED_EXPRESSIONS or b['AmbientTempSource']['temperature']!='ambient_T_init':
        raise ValueError('Changed native HHEX geometry or ambient definition')
    with h5py.File(work,'r') as f:
        get=lambda k:float(f[k][()].item())
        G=np.array([get(k) for k in expressions]); room=get('ambient_T_init')
        mass=get('hot_sink_mass_kg'); cp=get('thermal_mass_cp_ref'); cold=get('hot_sink_T_init')
    C=proof['C27_shared_bus']['shared_capacity_J_K']
    if (mass!=bus['mask_parameters']['mass']['value'] or cp!=bus['mask_parameters']['sp_heat']['value'] or mass*cp!=C):
        raise ValueError('Do not construct a second or retuned HHEX heat capacity')
    def get(g,component,signal,unit):
        trace=p[g][component,signal]
        return convert(trace['values'][:,0],trace['unit'],unit)
    T=get('storage',bus_path,'T','K')
    Q=np.column_stack((get('storage',hhex+'/SMAHotPipe','Q_H','W'),get('storage',hhex+'/HotPipe','Q_H','W'),
                       get('sources',hhex+'/AmbientTempSource','Q','W')))
    sides=np.column_stack((T[:,None]-Q[:,:2]/G[:2],np.full_like(T,room)))
    if np.max(abs((T-room)*G[2]-Q[:,2]))>1e-8:
        raise ValueError('Original signed ambient sensor and installed link disagree')
    t=np.arange(10001)*.001
    ideal,heat=backward_euler(T[0],sides,G,C,.001)
    if np.max(abs(ideal-T))>1e-8 or np.max(abs(heat-Q))>1e-6:
        raise ValueError('The source-driven linear HHEX equation does not replay C27')
    a.output.mkdir(); inputs=a.output/'fixtures.mat'
    savemat(inputs,dict(local_time_s=t,side_temperature_K=sides,observed_bus_K=T,observed_outward_W=Q,
        algebraic_bus_K=ideal,algebraic_outward_W=heat,conductance_W_K=G,thermal_mass_kg=mass,
        specific_heat_J_kgK=cp,native_cold_target_K=cold,phase_end_s=np.array([3.5,5.,8.5,10.])),
        do_compression=True,oned_as='column')
    output=a.output/'fixture_contract.json'
    write(output,dict(schema='ecc_se_native_hhex_sync_fixture_v1',producer=info(Path(__file__)),
        source_interface=info(a.interface,a.interface_sha256),source_review=source,source_execution=info(e_path,r['execution_sha256']),
        source_model=info(model,e['model_sha256']),source_workspace=info(work,sh),input=info(inputs),
        forcing='Two effective wall temperatures reconstructed from original G and native heat; ambient is the actual constant source.',
        sample_step_s=.001,absolute_window_s=[260,270],stage_end_s=[3.5,5.,8.5,10.],
        capacity_J_K=C,temperature_initial_K=float(T[0]),conductance_W_K=G.tolist(),
        software_fidelity=dict(temperature_K=1e-8,power_W=1e-6,phase_transfer_J=1e-7,closure_J=1e-8),
        algebraic_native_max_T_error_K=float(np.max(abs(ideal-T))),
        algebraic_native_max_Q_error_W=float(np.max(abs(heat-Q))),
        standalone_thermal_fixture_only=True,operating_point_transport_allowed=False))
    print(f'FINAL_JSON={output.resolve()} SHA256={sha256(output)}')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--interface',type=Path,required=True); p.add_argument('--interface-sha256',required=True)
    p.add_argument('--output',type=Path,required=True)
    prepare(p.parse_args())
