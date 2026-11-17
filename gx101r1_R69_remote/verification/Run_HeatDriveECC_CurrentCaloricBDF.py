"""Public SciPy BDF on the SAME current thermal-reference differential equations.

All accepted states retain the original domain and inventory budgets. Only
Newton trial phases may leave [0,1] while evaluating the smooth RHS extension;
no accepted state, rate or energy is projected, clipped or repaired.
"""
import argparse
import json
from pathlib import Path
import platform
import subprocess
import time
import traceback

import numpy as np
import scipy
from scipy.integrate import BDF,Radau
from scipy.io import loadmat
from threadpoolctl import threadpool_limits

from Audit_HeatDriveECC_SegmentedEvidence import sha256
from Reference_HeatDriveECC_CurrentCaloric import CurrentCaloricCycle
from Run_HeatDriveECC_CurrentCaloric import reconstruct


class NewtonTrialModel(CurrentCaloricCycle):
    def unpack(self,y):
        return super().unpack(y,check_phase=False)


def bounded_jacobian(rhs,t,y,model):
    """Fixed dimensional probe size; exact no-feedback columns are not probed."""
    f=rhs(t,y);jac=np.zeros((model.size,model.size))
    independent={model.slices['buffer_H'].start,*range(model.slices['ledgers'].start,model.slices['ledgers'].stop)}
    for k in range(model.size):
        if k in independent:continue
        scale=.01 if model.slices['buffer_mass_change'].start<=k<model.slices['buffer_mass_change'].stop else 1.
        step=np.sqrt(np.finfo(float).eps)*max(abs(y[k]),scale)
        if any(model.slices[n].start<=k<model.slices[n].stop for n in ('phase_a','phase_r')) and y[k]+step>1:step=-step
        trial=y.copy();trial[k]+=step;jac[:,k]=(rhs(t,trial)-f)/step
    return jac


def metrics(model,y,stage,cp):
    s=model.slices;f=model.fluids['SE'];hhot=y[s['hhex_r']][0]/model.masses['hhex_r']
    hcold=y[s['chex']][0]/model.masses['chex'];hbed=y[s['bed_r']][-1]/model.masses['bed_r']
    temperatures=f.temperature(np.array([hhot,hcold,hbed]));flow=model.c['mass_flow_kg_s']['SE'] if stage==4 else 0.
    bus=303.15+y[s['bus_E']]/model.bus_capacity
    sensor=model.c['cold_load_UA_W_K']*(bus[3]-bus[2])
    positive_source=max(0.,model.c['source_UA_W_K']*(model.c['source_K']-bus[0]))
    return np.r_[temperatures[:2],flow*cp*(temperatures[1]-temperatures[2]),flow*(hcold-hbed),sensor,positive_source]


def simulate_bdf(model,cycles,max_step,cp,stage_sink,method='BDF'):
    trial=NewtonTrialModel(model.c,model.fluids);y0=model.initial_state();y=y0.copy();start=0.
    samples=[y.copy()];clocks=[0.];stages=[1];transitions=[];cycle_rows=[];previous=None
    atol=np.full(model.size,1e-10)
    for key in ('phase_a','phase_r'):atol[model.slices[key]]=1e-11
    atol[model.slices['buffer_mass_change']]=1e-13
    maxima={k:0. for k in ('net_energy_residual_J','SE_mass_residual_kg','mechanical_exchange_residual_J','force_residual_N','displacement_residual_m','instantaneous_mechanical_residual_W')}
    nodes3,weights3=np.polynomial.legendre.leggauss(3);nodes5,weights5=np.polynomial.legendre.leggauss(5)
    counts=dict(accepted_steps=0,actual_RHS_calls_including_Jacobian=0,nfev=0,njev=0,nlu=0)
    accepted_phase=[0.,1.];trial_phase=[0.,1.];wall=time.perf_counter()
    for cycle in range(1,cycles+1):
        row=dict(cycle=cycle,stage_ends=[]);integrals=[np.zeros(6),np.zeros(6)]
        for stage,span in enumerate(model.c['stage_durations_s'],1):
            stop=start+span;before=y.copy()
            def rhs(t,value):
                counts['actual_RHS_calls_including_Jacobian']+=1
                phase=np.r_[value[model.slices['phase_a']],value[model.slices['phase_r']]]
                trial_phase[0]=min(trial_phase[0],float(phase.min()));trial_phase[1]=max(trial_phase[1],float(phase.max()))
                return trial.evaluate(value,stage)[0]
            solver_type={'BDF':BDF,'Radau':Radau}[method]
            solver=solver_type(rhs,start,y,stop,max_step=max_step,rtol=1e-8,atol=atol,first_step=1e-6,
                jac=lambda t,value:bounded_jacobian(rhs,t,value,model))
            if not np.array_equal(y,before):raise RuntimeError('Implicit initialization changed accepted physical state')
            if start:transitions.append(dict(time_s=start,to_stage=stage,state_bitwise_unchanged=True))
            next_sample=start+.05
            while solver.status=='running':
                begin=solver.t;message=solver.step()
                if solver.status=='failed':raise RuntimeError(method+' failed: '+str(message))
                y=solver.y.copy();counts['accepted_steps']+=1
                try:_,p,m=model.evaluate(y,stage)
                except ValueError as error:
                    phase=np.r_[y[model.slices['phase_a']],y[model.slices['phase_r']]]
                    raise RuntimeError(f'{method} accepted state rejected at t={solver.t:.17g}; phase min/max={phase.min():.17g}/{phase.max():.17g}: {error}') from error
                for key,value in model.balance(y,y0).items():maxima[key]=max(maxima[key],abs(float(value)))
                for key in ('force_residual_N','displacement_residual_m'):maxima[key]=max(maxima[key],abs(float(m[key])))
                maxima['instantaneous_mechanical_residual_W']=max(maxima['instantaneous_mechanical_residual_W'],abs(float(m['mechanical_a_W'].sum()+m['mechanical_r_W'].sum())))
                accepted_phase[0]=min(accepted_phase[0],float(min(p['xa'].min(),p['xr'].min())))
                accepted_phase[1]=max(accepted_phase[1],float(max(p['xa'].max(),p['xr'].max())))
                if maxima['net_energy_residual_J']>1e-8 or maxima['SE_mass_residual_kg']>1e-15:raise RuntimeError('Original numerical inventory budget failed')
                dense=solver.dense_output();half=(solver.t-begin)/2;middle=(solver.t+begin)/2
                for j,(nodes,weights) in enumerate(((nodes3,weights3),(nodes5,weights5))):
                    values=np.array([metrics(model,dense(middle+half*x),stage,cp) for x in nodes])
                    integrals[j]+=half*(weights@values)
                if cycle>=max(1,cycles-1):
                    while next_sample<stop-1e-12 and next_sample<=solver.t+1e-12:
                        observed=dense(next_sample);model.unpack(observed)
                        samples.append(observed.copy());clocks.append(next_sample);stages.append(stage);next_sample+=.05
            if solver.t!=stop:raise RuntimeError(method+' did not reach the exact stage endpoint')
            for key in ('nfev','njev','nlu'):counts[key]+=getattr(solver,key)
            p=model.unpack(y);samples.append(y.copy());clocks.append(stop);stages.append(stage)
            event=dict(stage=stage,time_s=stop,SMA_T_range_K=[float(p['Ta'].min()),float(p['Ta'].max())],SE_T_range_K=[float(p['Tr'].min()),float(p['Tr'].max())],
                SMA_xM_range=[float(p['xa'].min()),float(p['xa'].max())],SE_xM_range=[float(p['xr'].min()),float(p['xr'].max())],
                buffer_temperature_K=p['buffer_T'].tolist(),bus_temperature_K=p['bus_T'].tolist())
            row['stage_ends'].append(event);stage_sink(dict(cycle=cycle,**event,wall_seconds=time.perf_counter()-wall,maximum_numerical_residuals=maxima))
            start=stop
        row['integrated_metrics_Gauss3']=integrals[0].tolist();row['integrated_metrics_Gauss5']=integrals[1].tolist()
        row['metric_quadrature_difference']=(integrals[0]-integrals[1]).tolist()
        if previous is not None:
            old=model.unpack(previous)
            row['endpoint_temperature_drift_K']=max(float(np.max(abs(p[k]-old[k]))) for k in ('Ta','Tr','bus_T','buffer_T','water_chamber_T'))
            row['endpoint_temperature_drift_K']=max(row['endpoint_temperature_drift_K'],*(float(abs(p['T'][k]-old['T'][k]).max()) for k in model.components))
            row['endpoint_phase_drift']=max(float(abs(p[k]-old[k]).max()) for k in ('xa','xr'))
        previous=y.copy();row['wall_seconds_since_start']=time.perf_counter()-wall;cycle_rows.append(row)
    return dict(time_s=np.array(clocks),completed_stage=np.array(stages),diagnostic_coordinates_NOT_OP=np.array(samples)),dict(
        cycles=cycles,completed_time_s=start,maximum_online_numerical_residuals=maxima,phase_range_all_accepted_steps=accepted_phase,
        trial_phase_range_not_accepted_states=trial_phase,stage_transitions=transitions,cycle_observations=cycle_rows,**counts,
        integration='public scipy.integrate.'+method+', monolithic implicit same physical RHS',
        actual_rtol=1e-8,atol_by_coordinate=atol.tolist(),metric_names=['hhex_outlet_T_integral_K_s','chex_outlet_T_integral_K_s','Eq10_cp_stream_energy_J','native_caloric_advective_energy_J','CHEX_sensor_energy_J','positive_source_heat_J'],
        metric_cp_J_kgK=cp,metrics_are_passive_Gauss3_and_5_on_each_accepted_dense_interval=True,
        no_physical_projection_clipping_or_inventory_correction=True)


def run(contract_path,material_review,output,cycles,max_step,method='BDF'):
    if output.exists():raise FileExistsError('Never overwrite an implicit thermal trial')
    c=json.loads(contract_path.read_text(encoding='utf-8-sig'));proof=json.loads(material_review.read_text(encoding='utf-8-sig'))
    if not proof['parity_pass'] or proof['contract_sha256']!=sha256(contract_path):raise ValueError('Require current material parity')
    for path,digest in c['input_sha256'].items():
        if sha256(Path(path))!=digest:raise ValueError('Changed current cold source')
    if cycles not in (2,20) or max_step not in (.005,.05):raise ValueError('Unregistered numerical trial')
    options_path=next(Path(p) for p in c['input_sha256'] if Path(p).name=='CV_options.mat')
    cp=float(loadmat(options_path,simplify_cells=True)['options']['system']['cp_fluid_J_per_kgK'])
    model=reconstruct(c);output.mkdir(parents=True)
    files=['Run_HeatDriveECC_CurrentCaloricBDF.py','Run_HeatDriveECC_CurrentCaloric.py','Reference_HeatDriveECC_CurrentCaloric.py',
        'Reference_HeatDriveECC_CaloricCoupling.py','Reference_HeatDriveECC_ConservativeTransport.py']
    record=dict(schema='heatdrive_ecc_current_caloric_execution_v1',collection_complete=False,
        execution_commit=subprocess.check_output(['git','-C',str(Path(__file__).resolve().parents[2]),'rev-parse','HEAD'],text=True).strip(),
        source_sha256={p:sha256(Path(__file__).with_name(p)) for p in files},runtime=dict(python=platform.python_version(),scipy=scipy.__version__,numpy=np.__version__),
        network_contract=c,contract_path=str(contract_path),contract_sha256=sha256(contract_path),material_review_path=str(material_review),material_review_sha256=sha256(material_review),
        requested_cycles=cycles,max_step_s=max_step,method=method,actual_rtol=1e-8,coordinate_slices={k:[v.start,v.stop] for k,v in model.slices.items()},
        complete_state_imported=False,checkpoint_saved=False,full_step_history_saved=False,all_mechanism_gates_evaluated=False,
        full_EOS_or_native_Pipe_heat_law_equivalence_claimed=False,production_recovery_allowed=False,outer_solve_eligible=False,Table4_reproduction_claim=False)
    def write(name,value):(output/name).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    write('current_caloric_plan.json',record);wall=time.perf_counter()
    try:
        with (output/'completed_stage_observations.jsonl').open('x',encoding='utf-8') as stream,threadpool_limits(limits=1):
            def stage_sink(row):stream.write(json.dumps(row,allow_nan=False)+'\n');stream.flush()
            profiles,result=simulate_bdf(model,cycles,max_step,cp,stage_sink,method)
        file=output/'selected_current_profiles.npz';np.savez_compressed(file,**profiles)
        record.update(result,collection_complete=True,wall_seconds=time.perf_counter()-wall,raw=dict(file=file.name,sha256=sha256(file),bytes=file.stat().st_size))
        write('current_caloric_execution.json',record)
        print(json.dumps(dict(collection_complete=True,cycles=cycles,wall_seconds=record['wall_seconds'],raw_bytes=file.stat().st_size,
            counts={k:result[k] for k in ('accepted_steps','actual_RHS_calls_including_Jacobian','njev','nlu')},numerical_residuals=result['maximum_online_numerical_residuals'],output=str(output),production_recovery_allowed=False)))
    except Exception:
        record.update(error_traceback=traceback.format_exc(),wall_seconds=time.perf_counter()-wall);write('FAILED_DO_NOT_RESUME.json',record);raise


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('contract','material-review','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--cycles',type=int,choices=(2,20),required=True);p.add_argument('--max-step',type=float,choices=(.005,.05),required=True)
    p.add_argument('--method',choices=('BDF','Radau'),default='BDF')
    a=p.parse_args();run(a.contract.resolve(),a.material_review.resolve(),a.output.resolve(),a.cycles,a.max_step,a.method)
