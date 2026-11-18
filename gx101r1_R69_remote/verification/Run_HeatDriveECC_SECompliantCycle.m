function run=Run_HeatDriveECC_SECompliantCycle(repo,contract_file,digest,folder)
% Continuous cold-cycle diagnostics of the physically checked SE retrofit.
    assert(~isfolder(folder),'Require a new owned destination.');
    spec=read_verified(contract_file,digest);
    assert(strcmp(spec.schema,'ecc_se_compliant_continuous_c1_v1') && ...
        isequal(spec.window_s(:).',[0 10]) && ~spec.restart_eligible && ~spec.Table4_eligible);
    v=fullfile(repo,'verification');addpath(repo,v);
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    old_dir=pwd;old_path=path;cleanup_path=onCleanup(@() restore_environment(old_dir,old_path));
    mkdir(folder);diary(fullfile(folder,'matlab_diary.log'));cleanup_diary=onCleanup(@() diary('off'));
    old=Simulink.fileGenControl('getConfig');
    cleanup_cache=onCleanup(@() Simulink.fileGenControl('set','CacheFolder',old.CacheFolder,'CodeGenFolder',old.CodeGenFolder));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'),'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_sha=file_hash(protected);
    run=struct('schema','ecc_se_compliant_continuous_c1_execution_v1','contract_sha256',digest, ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'execution_commit',strtrim(commit), ...
        'protected_model_sha256',protected_sha,'window_s',[0 10],'start_reset_only',true, ...
        'OP_imported_or_saved',false,'physical_simulation_completed',false,'collection_complete',false, ...
        'restart_eligible',false,'periodic_gate_evaluated',false,'Table4_eligible',false,'failure','');
    two=isfield(spec,'continuous_diagnostic_cycles');result_name='continuous_C1_execution.json';
    if two
        assert(spec.continuous_diagnostic_cycles==2 && isequal(spec.continuous_window_s(:).',[0 20]) && ...
            spec.quarantine_terminal_snapshot);
        run.schema='ecc_se_precharged_continuous_c2_execution_v1';run.window_s=[0 20];
        run.complete_state_imported=false;result_name='continuous_C2_execution.json';
    end
    try
        [plan,review,prior,baseline]=inputs(repo,spec);
        case2=prior.cases(1);model='heatdrive_ecc_coupled_se21';
        file=fullfile(folder,[model '.slx']);copyfile(case2.model_path,file);cd(folder);
        assert(~bdIsLoaded(model));load_system(file);cleanup_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(file).getCanonicalPath())));
        assert(strcmp(get_param(model,'Solver'),'ode3') && str2double(get_param(model,'FixedStep'))==.001 && ...
            strcmp(get_param(model,'SimulationMode'),'normal'));
        rate_limited=isfield(spec,'rate_limit_plan_path');
        assert(rate_limited==isfield(spec,'rate_limit_plan_sha256'));
        if rate_limited
            run.rate_limited=Install_HeatDriveECC_SERateLimitedPiston(repo,model,folder,spec,plan);
        end
        declared=read_verified(fullfile(fileparts(case2.model_path),'public_target_subset.json'),case2.targets_sha256);
        assert(declared.no_private_simscape_state && all([declared.kept.source_time_s]==0) && ...
            declared.explicit_piston_start.x_start_m==0);
        original=read_verified(fullfile(plan.source_root,'cold_public_targets.json'),plan.source_targets_sha256);
        assert(~original.has_private_data && original.source_time_s==0);
        removed=retired_buffers(plan);
        kept=original.targets(~ismember({original.targets.block_path},removed));
        assert(numel(original.targets)-numel(kept)==8 && isequal(kept(:),declared.kept(:)));
        stop=10;changed=isfield(spec,'matched_precharge_path');preflight=false;
        if changed
            assert(rate_limited && spec.cold_preflight_s==.020);
            [kept,ts,run.precharge]=Apply_HeatDriveECC_SEMatchedPrecharge(model,kept,spec,case2);
            if isfield(spec,'passed_preflight_readback_path')
                run.precharge_readiness=precharge_readiness(spec,run.precharge);
            else
                preflight=true;stop=spec.cold_preflight_s;
            end
            if two
                assert(~preflight);
                run.C1_reference=admitted_C1(spec,run.precharge);
                [ts,run.two_cycle_program]=two_cycle_program(model,ts);
                stop=20;
            end
            run.window_s=[0 stop];
        end
        assert(~two || changed,'C2 requires the admitted physical delivery configuration.');
        point=simscape.op.OperatingPoint;
        for t=kept(:).',point=set(point,t.path,simscape.op.Target(t.value,t.unit,t.priority));end
        assert(~hasPrivateData(point));
        opts=fullfile(plan.source_root,'CV_options.mat');verify(opts,plan.source_options_sha256);
        raw=load(opts,'options');options=raw.options;
        options.model_path=file;options.outputs_dir=folder;options.report_path=fullfile(folder,'diagnostic_report.txt');
        assignin('base','EIGHTH_ROUND_OPTIONS',options);
        assignin('base','cold_public_targets',point);
        if ~changed,ts=continuous_command(plan,options);end
        assignin('base','SE_compliant_requested_velocity',ts);
        set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off', ...
            'SaveOperatingPoint','off','StartTime','0','StopTime',sprintf('%.6g',stop),'ReturnWorkspaceOutputs','on', ...
            'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
        if two
            set_param(model,'SaveFinalState','on','SaveOperatingPoint','on','FinalStateName','quarantine_final', ...
                'OperatingPointContentsChecksumMismatchMsg','error','OperatingPointInterfaceChecksumMismatchMsg','error');
        end
        consistency=Configure_HeatDriveECC_NativeConsistencyProbe(model,'local_tight');
        assert(isempty(consistency.changed_parameters),'The accepted r8 integrator settings must remain intact.');
        run.execution_numerics=consistency.after;
        save_system(model,file);run.model_path=file;run.model_sha256=file_hash(file);
        run.r8_execution_sha256=spec.r8_execution_sha256;run.r8_readback_sha256=spec.r8_readback_sha256;
        run.r8_source_model_sha256=case2.model_sha256;
        run.retained_public_targets=kept;
        run.control_volumes=storage_inventory(baseline,plan);
        sinks=find_system(model,'LookUnderMasks','all','FollowLinks','on','BlockType','ToWorkspace');
        signals=cellfun(@(x)get_param(x,'VariableName'),sinks,'UniformOutput',false);
        missing=setdiff(spec.workspace_signals,signals);
        assert(isempty(missing),'Absent required To Workspace outputs: %s',strjoin(missing,', '));
        tl=Export_HeatDriveECC_TLConnectivity(model);
        thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
        run.topologies=write_topologies(folder,tl,thermal);
        reg=struct('model_sha256',run.model_sha256,'contract_sha256',digest,'actual_window_s',run.window_s, ...
            'continuity','one sim() call for both blows and both dwells','commanded_travel_each_blow_m',plan.request_travel_m, ...
            'verified_prior_stages',[review.cases.stage],'topologies',run.topologies);
        if preflight
            reg.continuity='cold preflight before first valve opening, does not complete a cycle';
        elseif two
            reg.continuity='one sim() call from the public cold state across both cycles';
        end
        if changed
            reg.commanded_travel_each_blow_m=run.precharge.commanded_full_program_peak_stroke_m;
        end
        write_json(fullfile(folder,'preintegration_registry.json'),reg);
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point);
        input=input.setVariable('SE_compliant_requested_velocity',ts).setModelParameter('CaptureErrors','on');
        if preflight,fprintf('SCIENTIFIC_SEGMENT_START cold_native_preflight=0..%.6g\n',stop);
        elseif two,fprintf('SCIENTIFIC_SEGMENT_START continuous_native_C2=0..20\n');
        else,fprintf('SCIENTIFIC_SEGMENT_START continuous_native_C1=0..10\n');end
        wall=tic;out=sim(input);run.sim_wall_s=toc(wall);
        run.stop_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        run.physical_simulation_completed=strcmp(run.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage);
        run.capture_errors={};run.packets=struct();
        if ismember('simlog',out.who)
            for name={'drive','workspace','sources','storage'}
                try
                    switch name{1}
                        case 'drive',traces=drive_traces(out.simlog,model,rate_limited);
                        case 'workspace',traces=public_outputs(out,model,spec.workspace_signals);
                        case 'sources'
                            [traces,boundary]=source_traces(out.simlog,tl,thermal);
                            boundary_file=fullfile(folder,'boundary_registry.json');write_json(boundary_file,boundary);
                            run.boundary=struct('path',boundary_file,'sha256',file_hash(boundary_file));
                        case 'storage',traces=storage_traces(out.simlog,model,run.control_volumes,run.retained_public_targets);
                    end
                    run.packets.(name{1})=write_packet(folder,name{1},traces);
                    clear traces
                catch capture
                    run.capture_errors{end+1}=struct('group',name{1},'error',getReport(capture,'extended','hyperlinks','off'));
                end
            end
        end
        assert(run.physical_simulation_completed,'Native solver terminated before the registered stop: %s',out.ErrorMessage);
        assert(isempty(run.capture_errors) && numel(fieldnames(run.packets))==4,'Retained native evidence is incomplete.');
        verify(case2.model_path,case2.model_sha256);verify(protected,protected_sha);
        run.collection_complete=true;
        if two
            run.quarantine_snapshot=quarantine_snapshot(out,folder,run,spec);
            run.OP_imported_or_saved=run.quarantine_snapshot.written;
        end
        clear out observer cleanup_model
    catch failure
        run.failure=getReport(failure,'extended','hyperlinks','off');
    end
    result=fullfile(folder,result_name);write_json(result,run);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('physics_completed',run.physical_simulation_completed, ...
        'collection_complete',run.collection_complete,'file',result,'sha256',file_hash(result),'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SEContinuousCycleIncomplete','%s',run.failure);
end

function record=admitted_C1(s,installation)
    e=read_verified(s.admitted_C1_execution_path,s.admitted_C1_execution_sha256);
    r=read_verified(s.admitted_C1_readback_path,s.admitted_C1_readback_sha256);
    assert(e.collection_complete && isequal(e.window_s(:).',[0 10]) && ~e.OP_imported_or_saved && ...
        r.C1_observed_scope_pass && r.matched_precharge_and_phase_program.C1_diagnostic_capacity_conditions_met && ...
        ~r.restart_eligible && strcmp(e.contract_sha256,s.admitted_C1_contract_sha256) && ...
        strcmp(r.execution_sha256,s.admitted_C1_execution_sha256) && strcmp(e.precharge.recipe_sha256,installation.recipe_sha256));
    record=struct('execution_sha256',s.admitted_C1_execution_sha256,'readback_sha256',s.admitted_C1_readback_sha256, ...
        'state_transfer',false,'identical_registered_recipe',true);
end

function [command,record]=two_cycle_program(model,one)
    grid=(0:10000)'*.001;
    clock=(0:20000)'*.001;
    command=repeat_zero_join(one,grid,clock);
    names=arrayfun(@(k)sprintf('SE_PhaseSynchronousValve_%d',k),1:6,'UniformOutput',false);
    for k=1:numel(names)
        name=names{k};assignin('base',name,repeat_zero_join(evalin('base',name),grid,clock));
    end
    sources=find_system(model,'LookUnderMasks','all','FollowLinks','on','BlockType','FromWorkspace');
    horizons=struct();
    for k=1:numel(sources)
        name=get_param(sources{k},'VariableName');
        assert(isvarname(name),'An input coverage check must identify an exact workspace variable.');
        if strcmp(name,'SE_compliant_requested_velocity')
            signal=command;
        else
            signal=evalin('base',name);
        end
        if isa(signal,'timeseries')
            axis=signal.Time;
        elseif isstruct(signal) && isscalar(signal) && isfield(signal,'time') && isfield(signal,'signals')
            axis=signal.time;
        else
            error('Cannot establish the time horizon of %s.',name);
        end
        assert(isnumeric(axis) && isvector(axis) && all(isfinite(axis)) && all(diff(axis)>0) && ...
            axis(1)<=0 && axis(end)>=20,'Command lacks a continuous 0--20 s input horizon: %s',name);
        horizons.(name)=[axis(1) axis(end)];
    end
    assert(all(isfield(horizons,[names,{'SMA_L_valve_command','SMA_pressure_feedback_reset_command', ...
        'SE_compliant_requested_velocity'}])));
    record=struct('period_s',10,'requested_cycles',2,'existing_input_horizons_s',horizons, ...
        'repeated_only_new_SE_valve_and_shaft_waveform',true,'one_continuous_integration_no_external_reset',true, ...
        'original_SMA_and_constitutive_control_unchanged',true);
end

function repeated=repeat_zero_join(one,grid,t)
    assert(isa(one,'timeseries') && isequal(one.Time(:),grid) && numel(one.Data)==numel(grid) && ...
        one.Data(1)==0 && one.Data(end)==0,'Only tile the registered scalar SE commands with zero join values.');
    repeated=timeseries([one.Data(:);reshape(one.Data(2:end),[],1)],t);
end

function record=quarantine_snapshot(out,folder,run,s)
    record=struct('written',false,'purpose','candidate only for a later identical-model roundtrip test', ...
        'restart_qualified',false,'production_recovery_allowed',false,'modified_dataset',false,'error','');
    try
        operating_point=out.get('quarantine_final'); %#ok<NASGU>
        assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==20);
        assert(isa(operating_point.loggedStates,'Simulink.SimulationData.Dataset'));
        metadata=struct('global_time_s',20,'model_sha256',run.model_sha256,'contract_sha256',run.contract_sha256, ...
            'recipe_sha256',s.matched_precharge_sha256,'public_state_group_count',operating_point.loggedStates.numElements, ...
            'requires_independent_mechanism_and_actual_same_model_restart_checks',true, ...
            'production_recovery_allowed',false,'diagnostic_restart_already_verified',false); %#ok<NASGU>
        file=fullfile(folder,'QUARANTINE_C2_snapshot_not_resume_source.mat');assert(~isfile(file));
        save(file,'operating_point','metadata','-v7.3');
        record.path=file;record.sha256=file_hash(file);record.window_end_s=20;
        record.public_state_group_count=metadata.public_state_group_count;record.written=true;
    catch failure
        record.error=getReport(failure,'extended','hyperlinks','off');
    end
end

function proof=precharge_readiness(s,installation)
    r=read_verified(s.passed_preflight_readback_path,s.passed_preflight_readback_sha256);
    e=read_verified(s.passed_preflight_execution_path,s.passed_preflight_execution_sha256);
    observed=e.precharge;
    for name={'exclusive_SE_valve_input_replacements','before_simulink_sources','after_simulink_sources'}
        installation.(name{1})=installation.(name{1})(:);observed.(name{1})=observed.(name{1})(:);
    end
    assert(r.readiness_for_a_single_separately_registered_native_C1 && ~r.Table4_eligible && ...
        strcmp(r.execution_sha256,s.passed_preflight_execution_sha256) && strcmp(r.recipe_sha256,s.matched_precharge_sha256) && ...
        e.collection_complete && ~e.OP_imported_or_saved && ~e.restart_eligible && isequal(e.window_s(:).',[0 .020]) && ...
        isequaln(installation,observed));
    checks=struct2cell(r.gate_results);assert(all(cellfun(@(x)islogical(x)&&isscalar(x)&&x,checks)));
    proof=struct('execution_sha256',s.passed_preflight_execution_sha256,'readback_sha256',s.passed_preflight_readback_sha256, ...
        'fresh_public_cold_targets_not_a_resume',true,'active_commutation_not_yet_verified',true);
end

function [plan,review,prior,baseline]=inputs(repo,spec)
    plan=read_verified(spec.blow_plan_path,spec.blow_plan_sha256);
    init=read_verified(spec.initialization_path,spec.initialization_sha256);
    review=read_verified(spec.r8_readback_path,spec.r8_readback_sha256);
    prior=read_verified(spec.r8_execution_path,spec.r8_execution_sha256);
    assert(prior.collection_complete && isequal([prior.cases.stage],[2 4]) && ...
        strcmp(prior.plan_sha256,spec.blow_plan_sha256) && strcmp(prior.explicit_initialization_sha256,spec.initialization_sha256) && ...
        ~prior.private_OP_loaded && ~prior.operating_point_saved && ~prior.continuous_cycle_executed);
    assert(review.both_local_stage_probes_admitted && strcmp(review.execution_sha256,spec.r8_execution_sha256) && ...
        strcmp(review.explicit_initialization_sha256,spec.initialization_sha256) && ...
        ~review.restart_eligible && init.no_state_transfer);
    verify(prior.cases(1).model_path,prior.cases(1).model_sha256);
    baseline=read_verified(fullfile(plan.source_root,'CV_contract.json'),spec.original_CV_sha256);
    for r=plan.original_sources(:).',verify(r.path,r.sha256);end
    for r=plan.component_dependencies(:).'
        verify(r.path,r.sha256);verify(r.library_path,r.library_sha256);
        addpath(fileparts(r.library_path));load_system(r.library_path);
    end
    verify(prior.component_library_path,prior.component_library_sha256);
    pkg=fullfile(repo,'verification','simscape_SE_compliant_piston','+ecc_se_compliance');
    verify(fullfile(pkg,'interlocked_drive.ssc'),prior.valve_interlock_sha256);
    verify(fullfile(pkg,'compliant_piston.ssc'),prior.piston_sha256);
    addpath(fileparts(prior.component_library_path));load_system(prior.component_library_path);
    verify(plan.workspace_path,plan.workspace_sha256);raw=load(plan.workspace_path);
    for name=fieldnames(raw).'
        x=raw.(name{1});
        assert(~isa(x,'Simulink.op.ModelOperatingPoint') && ~isa(x,'Simulink.SimulationOutput'));
        if isa(x,'simscape.op.OperatingPoint'),assert(~hasPrivateData(x));end
        assignin('base',name{1},x);
    end
end
function ts=continuous_command(plan,options)
    assert(isequal(options.schedule.stage_start_s(:).',[0 3.5 5 8.5]));
    t=(0:10000)'*plan.step_s;v=zeros(size(t));
    for r=plan.cases(:).'
        a=t-r.start_s-plan.request_window_in_stage_s(1);
        b=r.start_s+plan.request_window_in_stage_s(2)-t;
        response=r.direction*plan.request_speed_m_s*max(0,min(1,min(a,b)/plan.request_ramp_s));
        assert(abs(sum(response)*plan.step_s-r.direction*plan.request_travel_m)<1e-12);
        v=v+response;
    end
    assert(abs(sum(v)*plan.step_s)<1e-12 && v(1)==0 && v(end)==0);
    ts=timeseries(v,t);
end

function c=storage_inventory(old,plan)
    c=old;
    removed=retired_buffers(plan);
    assert(isequal(old.type_counts(:).',[46 3 2 46]) && numel(old.storage_paths)==97 && all(ismember(removed,old.endpoint_buffer_paths)));
    c.storage_paths=setdiff(old.storage_paths,removed);
    c.endpoint_buffer_paths=setdiff(old.endpoint_buffer_paths,removed);
    c.type_names=old.type_names(:).';
    c.type_counts=[46 1 2 46];
    rows=old.storage_blocks;if isstruct(rows),rows=num2cell(rows);end
    c.storage_blocks=rows(~cellfun(@(r)ismember(r.block_path,removed),rows));
    assert(numel(c.storage_paths)==95 && numel(c.storage_blocks)==95);
    c.compliant_stocks={'SE_CompliantSharedPiston:A','SE_CompliantSharedPiston:B'};
end
function paths=retired_buffers(plan)
    paths=arrayfun(@(r)r.old_storage_port(1:end-2),plan.old_wire_plan,'UniformOutput',false);
end
function r=write_topologies(folder,tl,thermal)
    a=fullfile(folder,'CV_tl_topology.json');b=fullfile(folder,'CV_thermal_topology.json');
    write_json(a,tl);write_json(b,thermal);
    r=struct('tl_path',a,'tl_sha256',file_hash(a),'thermal_path',b,'thermal_sha256',file_hash(b));
end
function traces=storage_traces(log,model,c,targets)
    raw=Extract_HeatDriveECC_NativeStorageTraces(log,model,false,c.endpoint_chamber_paths,c.endpoint_buffer_paths,c);
    leaves={'T','Q','T_I','p_I','rho_I','u_I','h_I','stored_mass','stored_energy','volume','mass','Q_H'};
    target_fields=unique({targets.state_name});
    traces=raw(cellfun(@(r)ismember(r.state_name,leaves) || ismember(r.state_name,target_fields) || ...
        startsWith(r.state_name,{'Phi_','mdot_'}),raw));
end
function [traces,registry]=source_traces(log,tl,thermal)
    blocks=[tl.blocks(:);thermal.blocks(:)];seen={};items={};traces={};
    types={'foundation.thermal_liquid.sources.pressure_source', ...
        'foundation.thermal.sources.temperature','foundation.thermal.sources.controlled_heat_flow'};
    for i=1:numel(blocks)
        b=blocks{i};path=b.block_path;
        if ~ismember(b.source_file,types) || ismember(path,seen),continue;end
        seen{end+1}=path; %#ok<AGROW>
        params=struct();names={'Q'};
        if strcmp(b.source_file,types{1})
            params.power_spec=get_param(path,'power_spec');names={'power','q_A','Phi_A','Phi_B','mdot_A','mdot_B'};
        end
        items{end+1}=struct('block_path',path,'source_file',b.source_file,'parameters',params); %#ok<AGROW>
        traces=[traces,node_traces(log,path,names)]; %#ok<AGROW>
    end
    assert(numel(items)==47 && sum(cellfun(@(b)strcmp(b.source_file,types{1}),items))==1);
    registry=struct('source_count',numel(items),'blocks',{items});
end
function traces=drive_traces(log,model,rate_limited)
    piston={'x','v','effort'};
    names={'p_','T_','volume_','cylinder_','elastic_volume_','rho_','u_','stored_mass_', ...
        'mass_offset_','stored_energy_','mdot_','Phi_','Q_','work_','face_rho_','elastic_energy_','fluid_energy_','auxiliary_energy_'};
    if rate_limited,names=[names,{'wall_offset_','spring_pressure_','wall_rate_','damping_power_'}];end
    for side={'A','B'},piston=[piston,cellfun(@(n)[n side{1}],names,'UniformOutput',false)];end %#ok<AGROW>
    openings=arrayfun(@(k)sprintf('opening%d',k),1:6,'UniformOutput',false);
    traces=[node_traces(log,[model '/SE_CompliantSharedPiston'],piston), ...
        node_traces(log,[model '/SE_SharedMechanicalDrive'],[{'f','v','requested_speed'},openings])];
end
function r=node_traces(log,path,names)
    node=simscape.logging.findNode(log,path);assert(~isempty(node),'Missing native node: %s',path);
    r=cell(1,numel(names));
    for k=1:numel(names)
        name=names{k};[t,y,unit]=Read_HeatDriveECC_NativeSeries(node.child(name));
        r{k}=trace(path,name,unit,t,y);
    end
end
function traces=public_outputs(out,model,names)
    traces=cell(1,numel(names));
    for k=1:numel(names)
        name=names{k};x=out.get(name);
        if isa(x,'timeseries'),t=x.Time;y=x.Data;else,t=x.time;y=x.signals.values;end
        y=squeeze(double(y));
        if isvector(y),y=y(:);elseif size(y,1)~=numel(t) && size(y,2)==numel(t),y=y.';end
        traces{k}=trace(model,name,'model-signal',t,y);
    end
end
function r=trace(path,name,unit,t,y)
    assert(~isempty(t) && size(y,1)==numel(t) && all(isfinite(y),'all'),'Missing or malformed %s/%s',path,name);
    r=struct('block_path',path,'state_name',name,'unit',unit,'time_s',t(:),'values',y,'channel_count',size(y,2));
end
function r=write_packet(folder,name,traces)
    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
    path=fullfile(folder,[name '_observations.mat']);assert(~isfile(path));save(path,'packet','-v7');
    r=struct('path',path,'sha256',file_hash(path),'columns',numel(traces));
end
function x=read_verified(path,d),verify(path,d);x=jsondecode(fileread(path));end
function verify(path,d),assert(strcmp(file_hash(path),d),'Changed input: %s',path);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0,'Cannot read %s',path);cl=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(path,value)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);cl=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function restore_environment(directory,old),cd(directory);path(old);end
