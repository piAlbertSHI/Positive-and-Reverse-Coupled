function run=Run_HeatDriveECC_SMARoutedWarmProbe(repo,registration,digest,root,arm,cut_review,cut_digest)
% One process, one simulation, and exactly one registered full-state import.
    assert(strcmp(version('-release'),'2025b'));
    s=read_verified(registration,digest);
    assert(strcmp(s.schema,'ecc_sma_routed_warm_handoff_v1') && ~s.production_recovery_allowed);
    win=s.arms.(arm)(:).';stop=win(2)*.001;start=win(1)*.001;
    folder=fullfile(root,arm);
    assert(isfolder(root) && ~isfolder(folder),'Require a fresh arm directory.');
    v=fullfile(repo,'verification');old=pwd;oldpath=path;
    cleanup_path=onCleanup(@() restore(old,oldpath));addpath(repo,v);
    [rc,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(rc==0);
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));
    cleanup_diary=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');
    cleanup_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    run=struct('schema','ecc_sma_routed_warm_handoff_execution_v1','arm',arm, ...
        'registration_sha256',digest,'execution_commit',strtrim(commit), ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'runtime_sha256',file_hash(fullfile(v,'Load_HeatDriveECC_SMARoutedRuntime.m')), ...
        'command_reader_sha256',file_hash(fullfile(v,'Read_HeatDriveECC_SMARoutedCommands.m')), ...
        'collector_sha256',file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m')), ...
        'process_pid',feature('getpid'),'MATLAB_release',version('-release'),'window_s',[start stop], ...
        'C2_execution_sha256',s.C2_execution.sha256,'collection_complete',false,'physics_completed',false, ...
        'used_complete_operating_point',false,'source_state_modified',false, ...
        'production_recovery_allowed',false,'Table4_eligible',false,'simulation_calls',0,'failure','');
    try
        e=record(s.C2_execution);
        r=record(s.C2_readback);
        q=record(s.C2_terminal_decision);
        assert(e.collection_complete && e.physics_completed && ~e.complete_state_imported && ...
            isequal(e.window_s(:).',[0 20]) && r.C2_scope_pass && ...
            r.both_original_and_routed_mechanism_pass && ~r.restart_eligible && ...
            strcmp(r.source.sha256,s.C2_execution.sha256) && q.written && ...
            ~q.restart_eligible && q.snapshot_s==20 && strcmp(q.sha256,s.C2_operating_point.sha256) && ...
            strcmp(q.execution_sha256,s.C2_execution.sha256) && strcmp(q.readback_sha256,s.C2_readback.sha256));
        d=record(s.design);
        ref=read_verified(fullfile(repo,d.reference.path),d.reference.sha256);
        spec=read_verified(fullfile(repo,d.native_program.path),d.native_program.sha256);
        protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');
        verify(protected,ref.protected_model_sha256);verify(ref.model_path,ref.model_sha256);
        target=e.model_path;lib=e.sealed_component_library;
        verify(target,e.model_sha256);verify(lib.path,lib.sha256);
        verify(fullfile(fileparts(lib.path),'+ecc_sma_routed','routed_inventory.ssc'),e.component_source_sha256);
        tl=record(e.topology);thermal=record(e.thermal_topology);
        addpath(fileparts(lib.path));load_system(lib.path);
        names=Load_HeatDriveECC_SMARoutedRuntime(v,spec,ref,target,folder);
        addpath(fileparts(target),'-begin');
        [~,model]=fileparts(target);assert(~bdIsLoaded(model));load_system(target);
        cleanup_model=onCleanup(@() close_system(model,0));
        run.model_path=get_param(model,'FileName');run.model_sha256=e.model_sha256;
        assert(same_file(target,run.model_path) && ...
            strcmp(get_param(model,'OperatingPointContentsChecksumMismatchMsg'),'error') && ...
            strcmp(get_param(model,'OperatingPointInterfaceChecksumMismatchMsg'),'error') && ...
            strcmp(get_param(model,'LoadInitialState'),'off') && str2double(get_param(model,'StartTime'))==0 && ...
            strcmp(get_param(model,'SimulationMode'),'normal') && ...
            strcmp(get_param(model,'SaveFinalState'),'off') && strcmp(get_param(model,'SaveOperatingPoint'),'off') && ...
            strcmp(get_param(model,'SimscapeUseOperatingPoints'),'on') && ...
            strcmp(get_param(model,'SimscapeOperatingPoint'),'cold_public_targets'));
        run.checksum_policy='error/error';
        run.model_start_reference_s=0;
        run.numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        assert(isequaln(run.numerics.after,e.numerics.after) && isequaln(run.numerics.after,ref.execution_numerics));
        run.pump_power_spec=get_param([model '/SMA Pressure Source (TL)'],'power_spec');
        assert(strcmp(run.pump_power_spec,e.pump_power_spec));
        horizons=ref.two_cycle_program.existing_input_horizons_s;
        run.original_command_hashes=Read_HeatDriveECC_SMARoutedCommands(model,horizons);
        assert(isequaln(run.original_command_hashes,e.commands),'The sealed original command prefix changed.');
        [horizons,witness]=extend_commands(names,horizons,s.command_end_tick);
        run.command_hashes=Read_HeatDriveECC_SMARoutedCommands(model,horizons);
        run.unchanged_command_count=numel(setdiff(fieldnames(horizons),names));
        for k=setdiff(fieldnames(horizons),names).'
            assert(strcmp(run.command_hashes.(k{1}),e.commands.(k{1})));
        end
        if strcmp(arm,'anchor')
            file=fullfile(folder,'extended_command_witness.mat');
            save(file,'witness','-v7');
            run.command_witness=struct('path',file,'sha256',file_hash(file));
        end

        if strcmp(arm,'resume')
            b=read_verified(cut_review,cut_digest);
            assert(strcmp(b.arm,'cut') && b.scope_pass && b.may_test_candidate_in_next_arm && ...
                ~b.production_recovery_allowed && strcmp(b.registration_sha256,digest));
            assert(same_file(fullfile(root,'cut','independent_review.json'),cut_review));
            proof=record(b.execution);
            assert(strcmp(proof.candidate.sha256,b.candidate.sha256) && strcmp(proof.model_sha256,e.model_sha256) && ...
                proof.process_pid~=run.process_pid && b.candidate.snapshot_s==start && ...
                same_file(b.candidate.path,fullfile(root,'cut','QUARANTINE_moving_cut.mat')));
            src=b.candidate;expected=b.candidate.named_memory;
            run.source_review_sha256=cut_digest;
        else
            assert(isempty(cut_review) && isempty(cut_digest) && start==20);
            src=s.C2_operating_point;expected=q.named_public_memory;
            assert(same_file(src.path,q.path));
        end
        verify(src.path,src.sha256);
        data=load(src.path,'operating_point','metadata');
        op=data.operating_point;m=data.metadata;
        assert(isa(op,'Simulink.op.ModelOperatingPoint') && op.snapshotTime==start && ...
            m.global_time_s==start && strcmp(m.model_sha256,e.model_sha256) && ~m.production_recovery_allowed);
        if strcmp(arm,'resume')
            assert(strcmp(m.registration_sha256,digest) && m.process_pid==proof.process_pid);
        else
            assert(m.candidate_not_restore_authority && ...
                strcmp(m.cycle_registration_sha256,e.cycle_registration_sha256) && ...
                strcmp(m.source_execution_sha256,s.C2_execution.sha256) && ...
                strcmp(m.independent_readback_sha256,s.C2_readback.sha256));
        end
        run.imported_memory=checked_memory(op,model);
        assert(isequaln(run.imported_memory,expected));
        run.source=struct('path',src.path,'sha256',src.sha256,'snapshot_s',op.snapshotTime);
        % Keep the sealed public setup available; the complete OP owns initial state and time.
        point=simscape.op.OperatingPoint;
        for k=e.retained_public_targets(:).'
            point=set(point,k.path,simscape.op.Target(k.value,k.unit,k.priority));
        end
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
            .setModelParameter('CaptureErrors','on','StopTime',num2str(stop,'%.17g')).setInitialState(op);
        run.used_complete_operating_point=true;
        if strcmp(arm,'cut')
            input=input.setModelParameter('SaveFinalState','on','SaveOperatingPoint','on', ...
                'FinalStateName','routed_pending_cut');
        end
        write_json(fullfile(folder,'preintegration_registry.json'),run);
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        fprintf('SCIENTIFIC_SEGMENT_START routed_warm_%s=%.3f..%.3f\n',arm,start,stop);
        run.simulation_calls=1;
        started=tic;out=sim(input);run.sim_wall_s=toc(started);
        timing=out.SimulationMetadata.TimingInfo;
        run.vendor_wall_s=struct('initialize',timing.InitializationElapsedWallTime, ...
            'execute',timing.ExecutionElapsedWallTime,'terminate',timing.TerminationElapsedWallTime);
        run.solver_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        run.sim_error=out.ErrorMessage;
        run.physics_completed=strcmp(run.solver_event,'ReachedStopTime') && isempty(run.sim_error);
        assert(run.physics_completed,'Incomplete native simulation: %s',run.sim_error);
        [run.packets,run.boundary,run.capture_issues]=Capture_HeatDriveECC_SECyclePackets(out,model,spec,e,tl,thermal,folder);
        assert(isempty(run.capture_issues) && numel(fieldnames(run.packets))==4,'Incomplete observation capture.');
        verify(protected,ref.protected_model_sha256);verify(ref.model_path,ref.model_sha256);
        verify(target,e.model_sha256);verify(lib.path,lib.sha256);verify(src.path,src.sha256);
        if strcmp(arm,'cut')
            operating_point=out.get('routed_pending_cut'); %#ok<NASGU>
            assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==stop);
            memory=checked_memory(operating_point,model);
            file=fullfile(folder,'QUARANTINE_moving_cut.mat');
            assert(~isfile(file));
            metadata=struct('global_time_s',stop,'model_sha256',run.model_sha256, ...
                'registration_sha256',digest,'process_pid',run.process_pid,'production_recovery_allowed',false);
            save(file,'operating_point','metadata','-v7.3');
            run.candidate=struct('path',file,'sha256',file_hash(file),'snapshot_s',stop, ...
                'named_memory',memory,'production_recovery_allowed',false);
        end
        run.collection_complete=true;
        clear observer out cleanup_model
    catch err
        run.failure=getReport(err,'extended','hyperlinks','off');
    end
    p=fullfile(folder,'execution.json');write_json(p,run);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',p,'sha256',file_hash(p), ...
        'collection_complete',run.collection_complete,'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SMARoutedWarmArmIncomplete','%s',run.failure);
end

function [h,w]=extend_commands(names,h,last)
    t=(0:last)'*.001;y=zeros(numel(t),numel(names));
    assert(last==30000 && numel(names)==7);
    for i=1:numel(names)
        n=names{i};x=evalin('base',n);a=double(x.Data(:));tt=double(x.Time(:));
        assert(isequal(tt,t(1:20001)) && numel(a)==20001 && a(1)==a(10001) && a(1)==a(end));
        assert(isequal(typecast(a(2:10001),'uint64'),typecast(a(10002:end),'uint64')));
        assert(isequal(h.(n)(:).',[0 20]));
        y(:,i)=[a;a(2:10001)];h.(n)=[0 t(end)];
        x=timeseries(y(:,i),t);
        assert(isequal(typecast(double(x.Data(1:20001)),'uint64'),typecast(a,'uint64')));
        assignin('base',n,x);
    end
    w=struct('names',{names},'time_s',t,'values',y);
end

function w=checked_memory(op,model)
    assert(isa(op.loggedStates,'Simulink.SimulationData.Dataset'));
    o=Extract_HeatDriveECC_ObservedStates(op.loggedStates,10,1);
    assert(o.logged_state_group_count==73);
    keys={'ECC_Constitutive21_StateDelay','ECC_Constitutive21_SE_TempDelay', ...
        'ECC_Constitutive21_SMA_TempDelay','SMAPressurePI_Integrator'};
    widths=[210 21 21 1];w=struct();
    for i=1:numel(keys)
        name=keys{i};row=o.states(cellfun(@(x)strcmp(x.block_path,[model '/' name]),o.states));
        assert(isscalar(row) && row{1}.channel_count==widths(i),'Missing recorded memory: %s',name);
        x=row{1}.values(end,:);assert(all(isfinite(x)));
        w.(name)=struct('width',numel(x),'min',min(x),'max',max(x));
    end
end

function x=record(r),x=read_verified(r.path,r.sha256);end
function r=read_verified(p,d),verify(p,d);r=jsondecode(fileread(p));end
function verify(p,d),assert(strcmp(file_hash(p),d),'Changed input: %s',p);end
function b=same_file(p,q)
    b=strcmpi(char(java.io.File(p).getCanonicalPath()),char(java.io.File(q).getCanonicalPath()));
end
function restore(p,n),cd(p);path(n);end
function h=file_hash(p)
    f=fopen(p,'rb');assert(f>=0,'Cannot open: %s',p);cl=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);cl=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));
end
