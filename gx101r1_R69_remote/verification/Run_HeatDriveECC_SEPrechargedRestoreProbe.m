function run=Run_HeatDriveECC_SEPrechargedRestoreProbe(repo,registration,digest,folder,arm,prefix_review,review_sha)
% Short same-model disk handoff against existing C2 samples. Not a warmup chain.
    assert(ismember(arm,{'prefix','restore'}) && ~isfolder(folder));
    restore=strcmp(arm,'restore');
    assert((restore && nargin==7) || (~restore && nargin==5));
    s=read_verified(registration,digest);
    assert(strcmp(s.schema,'ecc_se_moving_restore_probe_v1') && s.observation_step_s==.001 && ...
        s.snapshot_tick==3560 && s.stop_tick==3700 && ~s.production_recovery_allowed);
    v=fullfile(repo,'verification');addpath(repo,v);
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    directory=pwd;old_path=path;cleanup_path=onCleanup(@() restore_environment(directory,old_path));
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));cleanup_diary=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');
    cleanup_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'),'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    snapshot=s.snapshot_tick*s.observation_step_s;stop=snapshot;
    if restore,stop=s.stop_tick*s.observation_step_s;end
    run=struct('schema','ecc_se_moving_restore_execution_v1','arm',arm,'registration_sha256',digest, ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'execution_commit',strtrim(commit), ...
        'collector_sha256',file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m')), ...
        'process_pid',feature('getpid'),'MATLAB_release',version('-release'),'window_s',[0 stop], ...
        'reference_execution_sha256',s.reference_execution_sha256,'collection_complete',false, ...
        'physical_simulation_completed',false,'source_state_modified',false,'used_complete_operating_point',false, ...
        'used_C200_or_C2_terminal_state',false,'production_recovery_allowed',false,'failure','');
    try
        reference=read_verified(fullfile(repo,s.reference_execution_relative_path),s.reference_execution_sha256);
        r=read_verified(fullfile(repo,s.reference_review_relative_path),s.reference_review_sha256);
        spec=read_verified(fullfile(repo,s.reference_contract_relative_path),reference.contract_sha256);
        assert(strcmp(reference.schema,'ecc_se_precharged_continuous_c2_execution_v1') && ...
            reference.collection_complete && reference.physical_simulation_completed && ~reference.complete_state_imported && ...
            isequal(reference.window_s(:).',[0 20]) && strcmp(r.execution_sha256,s.reference_execution_sha256) && ...
            r.both_observed_scope_pass && r.both_registered_design_envelopes_pass && ~r.restart_eligible);
        run.model_path=reference.model_path;run.model_sha256=reference.model_sha256;
        run.protected_model_sha256=reference.protected_model_sha256;
        protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');
        verify(protected,reference.protected_model_sha256);verify(run.model_path,run.model_sha256);
        tl=read_verified(reference.topologies.tl_path,reference.topologies.tl_sha256);
        thermal=read_verified(reference.topologies.thermal_path,reference.topologies.thermal_sha256);
        point=load_inputs(repo,spec,reference);
        addpath(fileparts(run.model_path),'-begin');
        [~,model]=fileparts(run.model_path);assert(~bdIsLoaded(model));load_system(run.model_path);
        cleanup_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(run.model_path).getCanonicalPath())) && ...
            strcmp(get_param(model,'OperatingPointContentsChecksumMismatchMsg'),'error') && ...
            strcmp(get_param(model,'OperatingPointInterfaceChecksumMismatchMsg'),'error') && ...
            strcmp(get_param(model,'LoadInitialState'),'off') && str2double(get_param(model,'StartTime'))==0 && ...
            strcmp(get_param(model,'SaveOperatingPoint'),'on') && strcmp(get_param(model,'SaveFinalState'),'on') && ...
            strcmp(get_param(model,'FinalStateName'),'quarantine_final') && strcmp(get_param(model,'SimulationMode'),'normal'));
        numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        assert(isequaln(numerics.after,reference.execution_numerics),'Frozen C2 numerics changed.');
        run.checksum_policy='error/error';
        run.absolute_command_horizons_s=command_witness(model,reference.two_cycle_program.existing_input_horizons_s);
        input=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on','StopTime',sprintf('%.17g',stop));
        input=input.setVariable('cold_public_targets',point).setVariable('SE_compliant_requested_velocity', ...
            evalin('base','SE_compliant_requested_velocity'));
        if restore
            [op,src]=admitted_prefix(prefix_review,review_sha,run,s,snapshot);
            before=op.loggedStates;input=input.setInitialState(op);
            run.prefix=src;run.used_complete_operating_point=true;run.window_s=[snapshot stop];
        end
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        fprintf('SCIENTIFIC_SEGMENT_START native_SE_%s=%.3f..%.3f\n',arm,run.window_s);
        timer=tic;out=sim(input);run.sim_wall_s=toc(timer);
        run.stop_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        run.physical_simulation_completed=strcmp(run.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage);
        run.snapshot_error='';
        if ~restore && run.physical_simulation_completed
            [run.candidate,run.snapshot_error]=save_candidate(out,folder,model,snapshot,run);
        end
        [run.packets,run.boundary,run.capture_errors]=Capture_HeatDriveECC_SECyclePackets(out,model,spec,reference,tl,thermal,folder);
        assert(run.physical_simulation_completed,'Probe stopped early: %s',out.ErrorMessage);
        assert(isempty(run.snapshot_error),'Incomplete candidate state evidence: %s',run.snapshot_error);
        assert(isempty(run.capture_errors) && numel(fieldnames(run.packets))==4,'Incomplete native probe capture.');
        if restore
            assert(isequaln(op.loggedStates,before),'Public view of incoming OP changed.');
            verify(src.operating_point_path,src.operating_point_sha256);
        end
        verify(run.model_path,run.model_sha256);verify(protected,reference.protected_model_sha256);
        run.collection_complete=true;
        clear out observer cleanup_model
    catch failure
        run.failure=getReport(failure,'extended','hyperlinks','off');
    end
    result=fullfile(folder,[arm '_execution.json']);write_json(result,run);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('arm',arm,'collection_complete',run.collection_complete, ...
        'file',result,'sha256',file_hash(result),'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SEPrechargedRestoreProbeIncomplete','%s',run.failure);
end

function point=load_inputs(repo,s,e)
    plan=read_verified(s.blow_plan_path,s.blow_plan_sha256);
    prior=read_verified(s.r8_execution_path,s.r8_execution_sha256);
    for r=plan.original_sources(:).',verify(r.path,r.sha256);end
    for r=plan.component_dependencies(:).'
        verify(r.path,r.sha256);load_library(r.library_path,r.library_sha256);
    end
    pkg=fullfile(repo,'verification','simscape_SE_compliant_piston','+ecc_se_compliance');
    verify(fullfile(pkg,'interlocked_drive.ssc'),prior.valve_interlock_sha256);
    verify(fullfile(pkg,'compliant_piston.ssc'),prior.piston_sha256);
    load_library(prior.component_library_path,prior.component_library_sha256);
    library=e.rate_limited.library_path;
    verify(fullfile(fileparts(library),'+ecc_se_rate','damped_piston.ssc'),e.rate_limited.source_sha256);
    load_library(library,e.rate_limited.library_sha256);
    verify(plan.workspace_path,plan.workspace_sha256);raw=load(plan.workspace_path);
    for name=fieldnames(raw).'
        x=raw.(name{1});
        assert(~isa(x,'Simulink.op.ModelOperatingPoint') && ~isa(x,'Simulink.SimulationOutput'));
        if isa(x,'simscape.op.OperatingPoint'),assert(~hasPrivateData(x));end
        assignin('base',name{1},x);
    end
    opts=fullfile(plan.source_root,'CV_options.mat');verify(opts,plan.source_options_sha256);
    raw=load(opts,'options');options=raw.options;
    options.model_path=e.model_path;options.outputs_dir=fileparts(e.model_path);
    options.report_path=fullfile(options.outputs_dir,'diagnostic_report.txt');
    assignin('base','EIGHTH_ROUND_OPTIONS',options);
    point=simscape.op.OperatingPoint;
    for t=e.retained_public_targets(:).',point=set(point,t.path,simscape.op.Target(t.value,t.unit,t.priority));end
    assert(~hasPrivateData(point));assignin('base','cold_public_targets',point);
    replay_new_commands(read_verified(s.matched_precharge_path,s.matched_precharge_sha256));
end

function replay_new_commands(r)
    % Recreate only the recipe-defined command arrays, not any observed state.
    t=(0:10000)'*.001;v=zeros(size(t));q=zeros(numel(t),6);
    assert(isequal([r.velocity_programs.start_s],[3.5 8.5]));
    for k=1:2
        p=r.velocity_programs(k);local=t-p.start_s;
        v=v+interp1(p.knot_local_time_s(:),p.requested_signed_velocity_m_s(:),local,'linear',0.);
        f=max(0.,min(1.,min(local/r.two_openings_s(1),(1.5-local)/r.two_openings_s(2))));
        q(:,3*k-2:3*k)=repmat(f,1,3);
    end
    u=[v q];assert(all(u(1,:)==0) && all(u(end,:)==0));
    names=[{'SE_compliant_requested_velocity'},arrayfun(@(k)sprintf('SE_PhaseSynchronousValve_%d',k),1:6,'UniformOutput',false)];
    for k=1:numel(names),assignin('base',names{k},timeseries([u(:,k);u(2:end,k)],(0:20000)'*.001));end
end

function horizons=command_witness(model,frozen)
    sources=find_system(model,'LookUnderMasks','all','FollowLinks','on','BlockType','FromWorkspace');
    horizons=struct();
    for b=sources(:).'
        name=get_param(b{1},'VariableName');assert(isvarname(name));signal=evalin('base',name);
        if isa(signal,'timeseries'),t=signal.Time;else,t=signal.time;end
        assert(isvector(t) && all(isfinite(t)) && all(diff(t)>0));
        horizons.(name)=[t(1) t(end)];
    end
    for name=fieldnames(frozen).',frozen.(name{1})=frozen.(name{1})(:).';end
    assert(isequaln(orderfields(horizons),orderfields(frozen)),'A command started late, ended early, or changed identity.');
end

function [record,err]=save_candidate(out,folder,model,snapshot,run)
    record=struct();err='';
    try
        operating_point=out.get('quarantine_final'); %#ok<NASGU>
        assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==snapshot);
        metadata=struct('global_time_s',snapshot,'model_sha256',run.model_sha256, ...
            'registration_sha256',run.registration_sha256,'process_pid',run.process_pid,'production_recovery_allowed',false); %#ok<NASGU>
        file=fullfile(folder,'QUARANTINE_native_prefix_operating_point.mat');
        assert(~isfile(file));save(file,'operating_point','metadata','-v7.3');
        record=struct('path',file,'sha256',file_hash(file),'snapshot_s',snapshot,'production_recovery_allowed',false);
        o=Extract_HeatDriveECC_ObservedStates(operating_point.loggedStates,10,1);
        keys={'ECC_Constitutive21_StateDelay','ECC_Constitutive21_SE_TempDelay','ECC_Constitutive21_SMA_TempDelay','SMAPressurePI_Integrator'};
        expected=[210 21 21 1];memory=struct();
        for k=1:numel(keys)
            name=keys{k};row=o.states(cellfun(@(x)strcmp(x.block_path,[model '/' name]),o.states));
            assert(isscalar(row) && row{1}.channel_count==expected(k),'OP is missing named memory %s',name);
            data=row{1}.values(end,:);
            memory.(name)=struct('width',numel(data),'min',min(data),'max',max(data));
        end
        assert(o.logged_state_group_count==73 && abs(memory.SMAPressurePI_Integrator.max)>0);
        record.public_state_group_count=o.logged_state_group_count;record.named_memory=memory;
    catch problem
        err=getReport(problem,'extended','hyperlinks','off');
    end
end

function [op,src]=admitted_prefix(path,digest,run,s,snapshot)
    r=read_verified(path,digest);
    assert(strcmp(r.schema,'ecc_se_moving_restore_readback_v1') && strcmp(r.arm,'prefix') && ...
        r.all_named_values_exact && r.short_probe_input_only && ~r.production_recovery_allowed && ...
        strcmp(r.registration_sha256,run.registration_sha256));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(strcmp(e.schema,run.schema) && strcmp(e.arm,'prefix') && e.collection_complete && ...
        ~e.used_complete_operating_point && strcmp(e.model_sha256,run.model_sha256) && ...
        strcmp(e.registration_sha256,run.registration_sha256) && ...
        strcmp(e.reference_execution_sha256,s.reference_execution_sha256) && e.process_pid~=run.process_pid);
    c=e.candidate;verify(c.path,c.sha256);
    assert(strcmp(c.sha256,r.candidate_sha256) && c.snapshot_s==snapshot && ~c.production_recovery_allowed);
    x=load(c.path,'operating_point','metadata');op=x.operating_point;m=x.metadata;
    assert(isa(op,'Simulink.op.ModelOperatingPoint') && op.snapshotTime==snapshot && ...
        op.loggedStates.numElements==73 && m.global_time_s==snapshot && m.process_pid==e.process_pid && ...
        strcmp(m.model_sha256,run.model_sha256) && strcmp(m.registration_sha256,run.registration_sha256) && ~m.production_recovery_allowed);
    src=struct('prefix_review_path',path,'prefix_review_sha256',digest,'prefix_execution_sha256',r.execution_sha256, ...
        'prefix_process_pid',e.process_pid,'operating_point_path',c.path,'operating_point_sha256',c.sha256,'snapshot_s',snapshot);
end

function load_library(path,digest)
    verify(path,digest);addpath(fileparts(path));load_system(path);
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
