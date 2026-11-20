function run=Run_HeatDriveECC_SEPrechargedRestoreProbe(repo,registration,digest,folder,arm,source_review,review_sha)
% Bounded same-model disk handoffs and one registered native successor cycle.
    successor=strcmp(arm,'cycle4');
    replay=strcmp(arm,'chain_replay');
    advance_disk=strcmp(arm,'chain_advance_disk');
    chain=replay || advance_disk || ismember(arm,{'chain_seam','chain_cycle'});chain_cycle=strcmp(arm,'chain_cycle');
    partition_probe=ismember(arm,{'partition_reference','partition_robust'});
    hhex_full=strcmp(arm,'hhex_wave_c1');
    hhex_wave=hhex_full || strcmp(arm,'hhex_wave_cold');
    endpoint=chain || successor || ismember(arm,{'c3_endpoint_on','c3_endpoint_off'});
    experiment=endpoint || strcmp(arm,'stats_replay');
    assert((experiment || partition_probe || hhex_wave || ismember(arm,{'prefix','restore','bridge','warm_restore','cycle3'})) && ~isfolder(folder));
    third=strcmp(arm,'cycle3');warm=third || experiment || ismember(arm,{'bridge','warm_restore'});
    restore=~strcmp(arm,'prefix') && ~partition_probe && ~hhex_wave;
    external=chain_cycle || ismember(arm,{'restore','warm_restore'});
    assert((external && nargin==7) || (~external && nargin==5));
    s=read_verified(registration,digest);
    if replay
        piece=s;
        assert(strcmp(piece.schema,'ecc_se_native_disk_replay_piece_v1') && ~piece.production_recovery_allowed);
        replay_plan=read_verified(piece.replay_registration_path,piece.replay_registration_sha256);
        assert(strcmp(replay_plan.schema,'ecc_se_native_disk_replay_registration_v1') && ~replay_plan.production_recovery_allowed);
        split=replay_plan.segment_ticks(:).';stage=piece.segment_index;
        assert(numel(split)==4 && all(split==round(split)) && all(diff(split)>=2500 & diff(split)<=4000) && ...
            isscalar(stage) && ismember(stage,1:3));
        s=read_verified(replay_plan.source_job_path,replay_plan.source_job_sha256);
    elseif advance_disk
        piece=s;
        assert(strcmp(piece.schema,'ecc_se_native_disk_advance_piece_v1') && ~piece.production_recovery_allowed);
        advance_plan=read_verified(piece.advance_registration_path,piece.advance_registration_sha256);
        s=read_disk_advance_plan(repo,advance_plan);
        split=advance_plan.segment_ticks(:).';stage=piece.segment_index;
        assert(isscalar(stage) && ismember(stage,0:3));
    end
    if partition_probe
        assert(strcmp(s.schema,'ecc_se_native_partition_registration_v2') && ...
            isequal(s.cold_window_ticks(:).',[0 200]) && s.step_s==.001 && ...
            strcmp(s.only_changed_shared_solver_setting,'LocalSolverChoice') && ...
            strcmp(s.inactive_reference_partition_method,'FAST') && strcmp(s.candidate_partition_method,'ROBUST') && ...
            ~s.production_recovery_allowed && ~s.checkpoint_allowed);
        s=read_verified(fullfile(repo,s.cold_reference_relative_path),s.cold_reference_sha256);
    end
    if hhex_wave
        wave=s;
        ordinary=strcmp(wave.schema,'ecc_se_hhex_wave_cold_registration_v1') && wave.max_trials==3;
        corrective=strcmp(wave.schema,'ecc_se_hhex_wave_cold_ambient_corrector_v1') && wave.max_trials==1;
        if hhex_full
            assert(strcmp(wave.schema,'ecc_se_hhex_wave_c1_registration_v1') && ...
                wave.max_trials==3 && isequal(wave.cold_window_ticks(:).',[0 10000]) && ...
                isequal(wave.phase_end_ticks(:).',[3500 5000 8500 10000]));
        else
            assert((ordinary || corrective) && isequal(wave.cold_window_ticks(:).',[0 200]));
        end
        assert(wave.step_s==.001 && ~wave.production_recovery_allowed && ~wave.checkpoint_allowed);
        s=read_verified(fullfile(repo,wave.cold_reference_relative_path),wave.cold_reference_sha256);
    end
    warm_digest=digest;
    if chain
        job=s;
        chain_plan=read_verified(job.chain_registration_path,job.chain_registration_sha256);
        assert(strcmp(job.schema,'ecc_se_native_chain_cycle_job_v1') && ~job.production_recovery_allowed && ...
            strcmp(chain_plan.schema,'ecc_se_native_guarded_cycle_chain_v1') && ~chain_plan.production_recovery_allowed && ...
            chain_plan.bootstrap_cycle==4 && chain_plan.period_ticks==10000 && chain_plan.seam_ticks==200);
        n=job.target_cycle;first=(n-1)*chain_plan.period_ticks;
        assert(n==round(n) && n>chain_plan.bootstrap_cycle && ...
            isequal(job.cycle_ticks(:).',[first first+10000]) && isequal(job.entry_ticks(:).',[first first+200]));
        if replay || advance_disk,assert(isequal(split([1 end]),job.cycle_ticks(:).'));end
        if n>chain_plan.max_registered_cycle,check_chain_extension(job,chain_plan);end
        s=read_verified(fullfile(repo,chain_plan.endpoint_registration_relative_path),chain_plan.endpoint_registration_sha256);
    end
    if successor
        advance=s;
        assert(strcmp(advance.schema,'ecc_se_native_successor_probe_v1') && ~advance.production_recovery_allowed && ...
            isequal(advance.native_ticks(:).',[30000 40000]) && isequal(advance.entry_compare_ticks(:).',[30000 31100]));
        s=read_verified(fullfile(repo,advance.endpoint_registration_relative_path),advance.endpoint_registration_sha256);
    end
    if experiment
        test=s;
        assert(strcmp(test.schema,'ecc_se_native_endpoint_cost_probe_v1') && ~test.production_recovery_allowed && ...
            isequal(test.endpoint_probe_ticks(:).',[30000 31100]) && isequal(test.known_replay_ticks(:).',[10400 13600]) && ...
            strcmp(test.only_altered_setting,'SimscapeLogSimulationStatistics'));
        s=read_verified(fullfile(repo,test.c3_registration_relative_path),test.c3_registration_sha256);
    end
    if third || experiment
        c3=s;
        assert(strcmp(c3.schema,'ecc_se_native_c3_probe_v1') && ~c3.production_recovery_allowed && ...
            isequal(c3.overlap_ticks(:).',[10400 20000]) && isequal(c3.new_cycle_ticks(:).',[20000 30000]));
        warm_digest=c3.warm_registration_sha256;
        s=read_verified(fullfile(repo,c3.warm_registration_relative_path),warm_digest);
    end
    base=s;schema='ecc_se_moving_restore_execution_v1';capture_file='';
    source=struct('readback_schema','ecc_se_moving_restore_readback_v1','arm','prefix', ...
        'execution_schema',schema,'registration_sha256',digest,'gate','short_probe_input_only', ...
        'candidate_name','QUARANTINE_native_prefix_operating_point.mat');
    if warm
        assert(strcmp(s.schema,'ecc_se_warm_bridge_probe_v1') && ~s.production_recovery_allowed && ...
            isequal(s.bridge_window_ticks(:).',[3560 10400]) && isequal(s.warm_restore_window_ticks(:).',[10400 10600]) && ...
            isequal(s.bridge_event_ticks(:).',[5000 8500 10000]));
        base=read_verified(fullfile(repo,s.moving_registration_relative_path),s.moving_registration_sha256);
        schema='ecc_se_warm_bridge_execution_v1';
        if strcmp(arm,'bridge')
            ticks=s.bridge_window_ticks(:).';capture_file='QUARANTINE_native_warm_operating_point.mat';
            source_review=fullfile(repo,s.moving_prefix_review_relative_path);review_sha=s.moving_prefix_review_sha256;
            source.registration_sha256=s.moving_registration_sha256;
        else
            ticks=s.warm_restore_window_ticks(:).';
            source=struct('readback_schema','ecc_se_warm_bridge_readback_v1','arm','bridge', ...
                'execution_schema',schema,'registration_sha256',warm_digest,'gate','warm_candidate_admitted_to_probe', ...
                'candidate_name','QUARANTINE_native_warm_operating_point.mat');
            if third || experiment
                assert(ticks(1)==c3.overlap_ticks(1));
                ticks=[c3.overlap_ticks(1) c3.new_cycle_ticks(2)];
                schema='ecc_se_native_c3_execution_v1';capture_file='QUARANTINE_native_C3_operating_point.mat';
                if ~chain
                    source_review=fullfile(repo,c3.bridge_review_relative_path);review_sha=c3.bridge_review_sha256;
                end
                if experiment
                    schema='ecc_se_native_endpoint_cost_execution_v1';capture_file='';
                    if endpoint,ticks=test.endpoint_probe_ticks(:).';else,ticks=test.known_replay_ticks(:).';end
                    if successor
                        ticks=advance.native_ticks(:).';schema='ecc_se_native_c4_execution_v1';
                        capture_file='QUARANTINE_native_C4_operating_point.mat';
                    end
                    if chain
                        schema='ecc_se_native_chain_execution_v1';
                        if replay
                            ticks=split(stage:stage+1);schema='ecc_se_native_disk_replay_execution_v1';
                            capture_file='QUARANTINE_native_replay_operating_point.mat';
                        elseif advance_disk
                            schema='ecc_se_native_disk_advance_execution_v1';
                            if stage==0
                                ticks=job.entry_ticks(:).';
                            else
                                ticks=split(stage:stage+1);
                                capture_file='QUARANTINE_native_disk_advance_operating_point.mat';
                            end
                        elseif chain_cycle
                            ticks=job.cycle_ticks(:).';capture_file='QUARANTINE_native_chain_operating_point.mat';
                        else
                            ticks=job.entry_ticks(:).';
                        end
                    end
                end
            end
        end
    elseif hhex_wave
        ticks=wave.cold_window_ticks(:).';schema='ecc_se_hhex_wave_cold_execution_v1';
        if hhex_full,schema='ecc_se_hhex_wave_c1_execution_v1';end
    elseif partition_probe
        ticks=[0 200];schema='ecc_se_native_partition_capability_v1';
    elseif restore
        ticks=[base.snapshot_tick base.stop_tick];
    else
        ticks=[0 base.snapshot_tick];capture_file='QUARANTINE_native_prefix_operating_point.mat';
    end
    assert(strcmp(base.schema,'ecc_se_moving_restore_probe_v1') && base.observation_step_s==.001 && ...
        base.snapshot_tick==3560 && base.stop_tick==3700 && ~base.production_recovery_allowed);
    v=fullfile(repo,'verification');
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    directory=pwd;old_path=path;cleanup_path=onCleanup(@() restore_environment(directory,old_path));
    addpath(repo,v);
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));cleanup_diary=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');
    cleanup_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'),'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    window=ticks*base.observation_step_s;stop=window(2);
    run=struct('schema',schema,'arm',arm,'registration_sha256',digest, ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'execution_commit',strtrim(commit), ...
        'collector_sha256',file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m')), ...
        'process_pid',feature('getpid'),'MATLAB_release',version('-release'),'window_s',window, ...
        'reference_execution_sha256',base.reference_execution_sha256,'collection_complete',false, ...
        'physical_simulation_completed',false,'source_state_modified',false,'used_complete_operating_point',false, ...
        'used_C200_or_C2_terminal_state',false,'production_recovery_allowed',false,'failure','');
    try
        reference=read_verified(fullfile(repo,base.reference_execution_relative_path),base.reference_execution_sha256);
        r=read_verified(fullfile(repo,base.reference_review_relative_path),base.reference_review_sha256);
        spec=read_verified(fullfile(repo,base.reference_contract_relative_path),reference.contract_sha256);
        assert(strcmp(reference.schema,'ecc_se_precharged_continuous_c2_execution_v1') && ...
            reference.collection_complete && reference.physical_simulation_completed && ~reference.complete_state_imported && ...
            isequal(reference.window_s(:).',[0 20]) && strcmp(r.execution_sha256,base.reference_execution_sha256) && ...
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
        if partition_probe
            run=partition_settings(run,model,numerics,arm);
            verify_partition_settings(run.partition_settings,model,arm);
        end
        horizons=command_witness(model,reference.two_cycle_program.existing_input_horizons_s);
        if third || endpoint
            run.prior_absolute_command_horizons_s=horizons;
            last_tick=30000;prior_command=[];reuse_command=[];
            if endpoint
                if chain
                    parent_review=job.parent_review_path;parent_sha=job.parent_review_sha256;
                    if replay
                        parent_review=piece.parent_review_path;parent_sha=piece.parent_review_sha256;
                        if stage==1
                            assert(strcmp(parent_review,job.parent_review_path) && strcmp(parent_sha,job.parent_review_sha256));
                            [parent,prior,parent_file,candidate_name]=checked_chain_parent(repo,job,chain_plan,run,ticks(1));
                            assert(strcmp(parent.candidate.sha256,replay_plan.source_operating_point_sha256));
                        else
                            [parent,prior,parent_file,candidate_name]=checked_replay_handoff(piece,run,split);
                        end
                        target=checked_replay_reference(replay_plan,job,run);
                        prior_command=read_command_witness(target);
                        reuse_command=target.command_extension;
                        last_tick=split(end);
                        run.replay_registration_sha256=piece.replay_registration_sha256;
                        run.replay_piece_index=stage;
                        run.replay_reference_execution_sha256=replay_plan.reference_execution_sha256;
                    elseif advance_disk
                        parent_review=piece.parent_review_path;parent_sha=piece.parent_review_sha256;
                        if stage<=1
                            assert(strcmpi(canonical_file(parent_review),canonical_file(job.parent_review_path)) && ...
                                strcmp(parent_sha,job.parent_review_sha256));
                            [parent,prior,parent_file,candidate_name]=checked_chain_parent(repo,job,chain_plan,run,ticks(1));
                            assert(strcmp(parent.candidate.sha256,advance_plan.source_operating_point_sha256));
                        else
                            [parent,prior,parent_file,candidate_name]=checked_advance_handoff(piece,run,split);
                        end
                        if stage==0
                            prior_command=read_command_witness(parent);
                        else
                            [entry,run.advance_entry_proof]=checked_advance_entry(piece,advance_plan,job,run);
                            prior_command=read_command_witness(entry);
                            reuse_command=entry.command_extension;
                        end
                        last_tick=split(end);
                        run.advance_registration_sha256=piece.advance_registration_sha256;
                        run.advance_piece_index=stage;
                    else
                        [parent,prior,parent_file,candidate_name]=checked_chain_parent(repo,job,chain_plan,run,ticks(1));
                    end
                    run.chain_registration_sha256=job.chain_registration_sha256;
                    run.target_cycle=job.target_cycle;
                    if job.target_cycle>chain_plan.max_registered_cycle
                        run.chain_extension_sha256=job.extension.sha256;
                    end
                    if chain_cycle
                        run.entry_proof=checked_chain_entry(job,run,parent,prior,source_review,review_sha);
                    end
                else
                    [parent,prior,parent_file]=checked_c3_source(repo,test,c3,run);
                    if successor,run.entry_proof=checked_successor_entry(repo,advance,test,prior,parent);end
                end
                if ~replay && ~advance_disk
                    prior_command=read_command_witness(parent);
                    last_tick=ticks(2);
                end
            end
            [horizons,run.command_extension]=extend_third_cycle(horizons,folder,last_tick,prior_command,reuse_command);
        end
        run.absolute_command_horizons_s=command_witness(model,horizons);
        if hhex_wave
            run.hhex_helper_sha256=file_hash(fullfile(v,'Run_HeatDriveECC_SEHHEXColdWave.m'));
            run.hhex_wave=Run_HeatDriveECC_SEHHEXColdWave(model,repo,wave,folder,spec,reference,tl,thermal,numerics);
            verify(run.model_path,run.model_sha256);verify(protected,reference.protected_model_sha256);
            run.physical_simulation_completed=run.hhex_wave.last_trial_completed;
            run.collection_complete=run.hhex_wave.converged_and_retained;
            run.failure=run.hhex_wave.failure;
        else
        if experiment
            settings={'SimscapeLogType','SimscapeLogSimulationStatistics','SimscapeLogLimitData', ...
                'SimscapeLogDataHistory','SimscapeLogDecimation','SimscapeLogToSDI','SaveState'};
            logging_before=logging_settings(model,settings);
            assert(strcmp(logging_before.SimscapeLogType,'all') && strcmp(logging_before.SimscapeLogSimulationStatistics,'on') && ...
                Resolve_HeatDriveECC_ObservationCount(logging_before.SimscapeLogDecimation)==1);
            if ~chain && ~successor && ~strcmp(arm,'c3_endpoint_on'),set_param(model,test.only_altered_setting,'off');end
            run.observation_settings_before=logging_before;
            run.observation_settings_effective=logging_settings(model,settings);
            later=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
            assert(isequaln(later.after,numerics.after),'Logging change affected numerics.');
            if chain
                run.SMA_reset_command=read_reset_window(job.entry_ticks(:).',reference);
            elseif endpoint
                run.SMA_reset_command=read_reset_window(test.endpoint_probe_ticks(:).',reference);
            end
        end
        input=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on','StopTime',sprintf('%.17g',stop));
        input=input.setVariable('cold_public_targets',point).setVariable('SE_compliant_requested_velocity', ...
            evalin('base','SE_compliant_requested_velocity'));
        if restore
            if chain
                [op,src]=load_candidate(parent,parent_file,parent_review,parent_sha,prior,run, ...
                    prior.registration_sha256,candidate_name,window(1));
            elseif endpoint
                [op,src]=load_candidate(parent,parent_file,fullfile(repo,test.scoped_review_relative_path), ...
                    test.scoped_review_sha256,prior,run,test.c3_registration_sha256,'QUARANTINE_native_C3_operating_point.mat',window(1));
            else
                [op,src]=admitted_candidate(source_review,review_sha,run,source,window(1));
                if strcmp(arm,'bridge'),run.moving_gate=verified_moving_gate(repo,s,base,src);end
                if third || experiment,run.warm_gate=verified_warm_gate(repo,c3,s,base,src);end
            end
            before=op.loggedStates;input=input.setInitialState(op);
            if warm,run.source=src;else,run.prefix=src;end
            run.used_complete_operating_point=true;
        end
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        fprintf('SCIENTIFIC_SEGMENT_START native_SE_%s=%.3f..%.3f\n',arm,run.window_s);
        timer=tic;out=sim(input);run.sim_wall_s=toc(timer);
        if experiment || partition_probe
            timing=out.SimulationMetadata.TimingInfo;
            run.vendor_wall_s=struct('initialize',timing.InitializationElapsedWallTime, ...
                'execute',timing.ExecutionElapsedWallTime,'terminate',timing.TerminationElapsedWallTime, ...
                'total',timing.TotalElapsedWallTime);
        end
        run.stop_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        run.physical_simulation_completed=strcmp(run.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage);
        if partition_probe
            run.sim_error_message=out.ErrorMessage;
            assert(run.physical_simulation_completed,'HeatDriveECC:NativePartitionSimulationError','%s',out.ErrorMessage);
        end
        run.snapshot_error='';
        if ~isempty(capture_file) && run.physical_simulation_completed
            [run.candidate,run.snapshot_error]=save_candidate(out,folder,model,stop,run,capture_file,~(third || successor || chain));
        end
        if replay && stage==3 && run.physical_simulation_completed && isempty(run.snapshot_error)
            run.public_terminal_state_comparison=compare_replay_public_state(out,target,stop);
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
        end
    catch failure
        run.failure=getReport(failure,'extended','hyperlinks','off');
        if partition_probe
            run.failure_identifier=failure.identifier;
            if exist('timer','var') && ~isfield(run,'sim_wall_s'),run.sim_wall_s=toc(timer);end
        end
    end
    result=fullfile(folder,[arm '_execution.json']);write_json(result,run);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('arm',arm,'collection_complete',run.collection_complete, ...
        'file',result,'sha256',file_hash(result),'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SEPrechargedRestoreProbeIncomplete','%s',run.failure);
end

function run=partition_settings(run,model,numerics,arm)
    % Compare only engine feasibility; neither arm can write a final state.
    solver=numerics.solver_path;
    assert(strcmp(version('-release'),'2025b'));
    set_param(model,'SaveFinalState','off','SaveOperatingPoint','off');
    run.checkpoint_requested=false;run.full_cycle_or_periodic_evidence=false;
    run.reference_numerics=numerics.after;
    if strcmp(arm,'partition_robust')
        set_param(solver,'LocalSolverChoice','NE_PARTITIONING_ADVANCER','PartitionMethod','ROBUST');
    end
    run.partition_settings=struct('LocalSolverChoice',get_param(solver,'LocalSolverChoice'), ...
        'PartitionMethod',get_param(solver,'PartitionMethod'), ...
        'PartitionStorageMethod',get_param(solver,'PartitionStorageMethod'), ...
        'LocalSolverSampleTime',get_param(solver,'LocalSolverSampleTime'), ...
        'DoFixedCost',get_param(solver,'DoFixedCost'),'global_Solver',get_param(model,'Solver'), ...
        'global_FixedStep',get_param(model,'FixedStep'));
end

function verify_partition_settings(p,model,arm)
    expected='NE_BACKWARD_EULER_ADVANCER';method='FAST';
    if strcmp(arm,'partition_robust'),expected='NE_PARTITIONING_ADVANCER';method='ROBUST';end
    assert(strcmp(p.LocalSolverChoice,expected) && strcmp(p.PartitionMethod,method) && ...
        strcmp(p.PartitionStorageMethod,'AS_NEEDED'),'Unexpected engine or partition submode readback.');
    assert(strcmp(p.DoFixedCost,'off') && strcmp(p.LocalSolverSampleTime,'0.001') && ...
        strcmp(p.global_FixedStep,'0.001') && strcmp(p.global_Solver,'ode3') && ...
        strcmp(get_param(model,'LoadInitialState'),'off') && strcmp(get_param(model,'SaveFinalState'),'off'));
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
    names=se_command_names();
    for k=1:numel(names),assignin('base',names{k},timeseries([u(:,k);u(2:end,k)],(0:20000)'*.001));end
end

function names=se_command_names()
    names=[{'SE_compliant_requested_velocity'},arrayfun(@(k)sprintf('SE_PhaseSynchronousValve_%d',k),1:6,'UniformOutput',false)];
end

function [horizons,evidence]=extend_third_cycle(horizons,folder,last_tick,prior,reuse)
    names=se_command_names();
    prefix_time_s=(0:20000)'*.001;extended_time_s=(0:last_tick)'*.001;
    period_index=mod((0:last_tick-20001)',10000)+2;
    prefix_values=zeros(numel(prefix_time_s),numel(names));extended_values=zeros(numel(extended_time_s),numel(names));
    for k=1:numel(names)
        name=names{k};old=evalin('base',name);v=old.Data(:);
        assert(isa(old,'timeseries') && isequal(old.Time(:),prefix_time_s) && numel(v)==numel(prefix_time_s) && all(isfinite(v)));
        assert(v(1)==0 && v(10001)==0 && v(end)==0 && isequal(typecast(v(10002:end),'uint64'),typecast(v(2:10001),'uint64')));
        extended=timeseries([v;v(period_index)],extended_time_s);
        assert(isequal(typecast(extended.Time(1:20001),'uint64'),typecast(old.Time(:),'uint64')) && ...
            isequal(typecast(extended.Data(1:20001),'uint64'),typecast(v,'uint64')) && ...
            strcmp(extended.DataInfo.Interpolation.Name,old.DataInfo.Interpolation.Name) && ...
            strcmp(extended.TimeInfo.Units,old.TimeInfo.Units));
        prefix_values(:,k)=v;extended_values(:,k)=extended.Data(:);
        if ~isempty(prior)
            n=numel(prior.extended_time_s);
            assert(n>=30001 && n<=numel(extended_time_s) && isequal(prior.names,names) && ...
                isequal(prior.extended_time_s,extended_time_s(1:n)) && ...
                isequal(typecast(prior.extended_values(:,k),'uint64'),typecast(extended.Data(1:n),'uint64')));
        end
        horizons.(name)=[0 extended_time_s(end)];assignin('base',name,extended);
    end
    assert(all(cellfun(@(h)h(1)<=0 && h(2)>=extended_time_s(end),struct2cell(horizons))), 'Uncovered forcing after C2');
    if ~isempty(reuse)
        assert(~isempty(prior) && reuse.extended_tick_count==last_tick+1 && ...
            numel(prior.extended_time_s)==numel(extended_time_s) && reuse.unchanged_prefix_and_periodic_tail_checked);
        verify(reuse.path,reuse.sha256);
        evidence=reuse;
        return
    end
    file=fullfile(folder,'SE_command_extension_witness.mat');
    save(file,'names','prefix_time_s','prefix_values','extended_time_s','extended_values','-v7');
    evidence=struct('path',file,'sha256',file_hash(file),'prefix_tick_count',20001,'extended_tick_count',last_tick+1, ...
        'unchanged_prefix_and_periodic_tail_checked',true,'modified_commands',{names});
end

function p=read_command_witness(parent)
    c=parent.command_extension;
    verify(c.path,c.sha256);
    p=load(c.path,'names','extended_time_s','extended_values');
end

function p=canonical_file(path)
    p=char(java.io.File(path).getCanonicalPath());
end

function job=read_disk_advance_plan(repo,plan)
    assert(strcmp(plan.schema,'ecc_se_native_disk_advance_registration_v1') && ...
        ~plan.production_recovery_allowed && ~plan.physical_change_allowed);
    job=plan.native_job;
    job.chain_registration_path=fullfile(repo,job.chain_registration_relative_path);
    job.extension.path=fullfile(repo,job.extension.relative_path);
    split=plan.segment_ticks(:).';
    assert(job.target_cycle==28 && isequal(split,[270000 273560 276800 280000]));
    ready=read_verified(fullfile(repo,plan.source_steady_review_relative_path),plan.source_steady_review_sha256);
    proof=read_verified(fullfile(repo,plan.replay_readback_relative_path),plan.replay_readback_sha256);
    assert(strcmp(ready.schema,'ecc_se_native_steady_admission_v1') && ready.public_thermal_pass && ...
        ready.native_mechanism_scope_pass && ~ready.complete_native_internal_periodicity_verified && ...
        ~ready.qualified_fixed_Tc_outer && ~ready.production_recovery_allowed && ...
        strcmp(ready.current_bounded_candidate.sha256,plan.source_operating_point_sha256));
    assert(strcmp(proof.schema,'ecc_se_native_disk_replay_closeout_v1') && strcmp(proof.status,'fidelity_confirmed') && ...
        proof.target_cycle==27 && ~proof.replay_advanced_physical_cycle && proof.demonstrated_lower_total_wall && ...
        ~proof.production_recovery_allowed && strcmp(proof.original_cycle.sha256,plan.source_execution_sha256));
end

function [e,link]=checked_advance_entry(piece,plan,job,run)
    r=read_verified(piece.entry_review_path,piece.entry_review_sha256);
    assert(strcmp(r.schema,'ecc_se_native_disk_advance_entry_readback_v1') && r.bounded_segments_may_start && ...
        ~r.production_recovery_allowed && strcmp(r.advance_registration_sha256,piece.advance_registration_sha256) && ...
        strcmp(r.parent_review_sha256,job.parent_review_sha256) && ...
        strcmp(r.source_operating_point_sha256,plan.source_operating_point_sha256) && ...
        isequal(r.absolute_ticks(:).',job.entry_ticks(:).'));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(strcmp(e.schema,'ecc_se_native_disk_advance_execution_v1') && strcmp(e.arm,'chain_advance_disk') && ...
        e.advance_piece_index==0 && strcmp(e.advance_registration_sha256,piece.advance_registration_sha256) && ...
        strcmp(e.registration_sha256,r.registration_sha256) && strcmp(e.model_sha256,run.model_sha256) && ...
        strcmp(e.source.operating_point_sha256,plan.source_operating_point_sha256) && ...
        isequal(e.window_s(:).',job.entry_ticks(:).'* .001) && e.process_pid~=run.process_pid && ...
        e.collection_complete && e.physical_simulation_completed && ~e.source_state_modified && ...
        e.used_complete_operating_point && ~isfield(e,'candidate') && ~e.production_recovery_allowed);
    link=struct('review_sha256',piece.entry_review_sha256,'execution_sha256',r.execution_sha256, ...
        'source_operating_point_sha256',r.source_operating_point_sha256);
end

function [e,r,file,name]=checked_advance_handoff(piece,run,split)
    k=piece.segment_index;
    r=read_verified(piece.parent_review_path,piece.parent_review_sha256);
    g=struct2cell(r.prefix_checks);
    assert(strcmp(r.schema,'ecc_se_native_disk_advance_piece_readback_v1') && ...
        strcmp(r.advance_registration_sha256,piece.advance_registration_sha256) && r.segment_index==k-1 && ...
        isequal(r.absolute_ticks(:).',split(k-1:k)) && r.admitted_inside_this_cycle && ...
        strcmp(r.entry_review_sha256,piece.entry_review_sha256) && ~r.production_recovery_allowed && ...
        ~isempty(g) && all(cellfun(@(x)islogical(x) && isscalar(x) && x,g)));
    file=r.execution_path;e=read_verified(file,r.execution_sha256);
    assert(strcmp(e.arm,'chain_advance_disk') && strcmp(e.schema,'ecc_se_native_disk_advance_execution_v1') && ...
        strcmp(e.registration_sha256,r.registration_sha256) && ...
        strcmp(e.advance_registration_sha256,piece.advance_registration_sha256) && e.advance_piece_index==k-1 && ...
        e.process_pid~=run.process_pid && strcmp(e.model_sha256,run.model_sha256) && ...
        isequal(e.window_s(:).',split(k-1:k)*.001) && e.collection_complete && e.physical_simulation_completed && ...
        strcmp(e.stop_event,'ReachedStopTime') && e.used_complete_operating_point && ...
        ~e.source_state_modified && ~e.production_recovery_allowed);
    name='QUARANTINE_native_disk_advance_operating_point.mat';
end

function e=checked_replay_reference(plan,job,run)
    r=read_verified(plan.reference_review_path,plan.reference_review_sha256);
    assert(strcmp(r.schema,'ecc_se_native_chain_cycle_readback_v1') && ...
        strcmp(r.registration_sha256,plan.source_job_sha256) && strcmp(r.execution_sha256,plan.reference_execution_sha256) && ...
        strcmp(r.parent_review_sha256,job.parent_review_sha256) && ...
        strcmp(r.source_operating_point_sha256,plan.source_operating_point_sha256) && ...
        isequal(r.absolute_cycle_ticks(:).',job.cycle_ticks(:).') && ~r.rejected_diagnostic && ...
        r.candidate_may_only_enter_bounded_native_restore_audit && ~r.production_recovery_allowed);
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(strcmp(e.arm,'chain_cycle') && strcmp(e.model_sha256,run.model_sha256) && ...
        e.collection_complete && e.used_complete_operating_point && ~e.source_state_modified && ...
        strcmp(e.candidate.sha256,r.candidate_sha256) && e.physical_simulation_completed && ...
        strcmp(e.stop_event,'ReachedStopTime') && ~e.production_recovery_allowed);
end

function [e,r,file,name]=checked_replay_handoff(piece,run,split)
    k=piece.segment_index;
    r=read_verified(piece.parent_review_path,piece.parent_review_sha256);
    assert(strcmp(r.schema,'ecc_se_native_disk_replay_piece_readback_v1') && ...
        strcmp(r.replay_registration_sha256,piece.replay_registration_sha256) && r.segment_index==k-1 && ...
        isequal(r.absolute_ticks(:).',split(k-1:k)) && r.matches_archived_reference_bitwise && ...
        r.may_enter_next_replay_piece && ~r.production_recovery_allowed);
    file=r.execution_path;e=read_verified(file,r.execution_sha256);
    assert(strcmp(e.arm,'chain_replay') && strcmp(e.schema,'ecc_se_native_disk_replay_execution_v1') && ...
        strcmp(e.registration_sha256,r.registration_sha256) && ...
        strcmp(e.replay_registration_sha256,piece.replay_registration_sha256) && e.replay_piece_index==k-1 && ...
        e.process_pid~=run.process_pid && strcmp(e.model_sha256,run.model_sha256) && ...
        isequal(e.window_s(:).',split(k-1:k)*.001) && e.collection_complete && e.physical_simulation_completed && ...
        strcmp(e.stop_event,'ReachedStopTime') && e.used_complete_operating_point && ...
        ~e.source_state_modified && ~e.production_recovery_allowed);
    name='QUARANTINE_native_replay_operating_point.mat';
end

function evidence=compare_replay_public_state(out,reference,t)
    % Compare the terminal public rows; the opaque state is carried by the native OP, not reconstructed.
    c=reference.candidate;verify(c.path,c.sha256);
    x=load(c.path,'operating_point','metadata');new=out.get('quarantine_final');
    assert(isa(new,'Simulink.op.ModelOperatingPoint') && new.snapshotTime==t && ...
        isa(x.operating_point,'Simulink.op.ModelOperatingPoint') && x.operating_point.snapshotTime==t && ...
        x.metadata.global_time_s==t && strcmp(x.metadata.model_sha256,reference.model_sha256));
    a=Extract_HeatDriveECC_ObservedStates(x.operating_point.loggedStates,10,1);
    b=Extract_HeatDriveECC_ObservedStates(new.loggedStates,10,1);
    assert(a.logged_state_group_count==73 && b.logged_state_group_count==73);
    exact=0;values=0;different={};
    for k=1:numel(a.states)
        old=a.states{k};now=b.states{k};
        assert(strcmp(old.block_path,now.block_path) && strcmp(old.state_name,now.state_name) && ...
            strcmp(old.unit,now.unit) && old.channel_count==now.channel_count && old.time_s(end)==now.time_s(end));
        values=values+old.channel_count;
        if isequal(typecast(old.values(end,:),'uint64'),typecast(now.values(end,:),'uint64'))
            exact=exact+1;
        else
            different{end+1}=old.block_path; %#ok<AGROW>
        end
    end
    evidence=struct('reference_candidate_sha256',c.sha256,'groups',73,'bitwise_groups',exact, ...
        'scalar_values',values,'different_groups',{different},'private_state_bytes_compared',false);
end

function values=logging_settings(model,keys)
    values=struct();
    for k=1:numel(keys),values.(keys{k})=get_param(model,keys{k});end
end

function values=read_reset_window(ticks,reference)
    s=evalin('base','SMA_pressure_feedback_reset_command');
    assert(isa(s,'timeseries') && reference.two_cycle_program.existing_input_horizons_s.SMA_pressure_feedback_reset_command(end)>=ticks(2)*.001);
    t=s.Time(:);u=s.Data(:);sample=(ticks(1):ticks(2))'*.001;
    values=interp1(t,u,sample+4*eps(sample),'previous');
    assert(values(1)==1 && values(end)==0 && all(ismember(values,[0 1])));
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

function [record,err]=save_candidate(out,folder,model,snapshot,run,basename,require_nonzero_pi)
    record=struct();err='';
    try
        operating_point=out.get('quarantine_final'); %#ok<NASGU>
        assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==snapshot);
        metadata=struct('global_time_s',snapshot,'model_sha256',run.model_sha256, ...
            'registration_sha256',run.registration_sha256,'process_pid',run.process_pid,'production_recovery_allowed',false); %#ok<NASGU>
        file=fullfile(folder,basename);
        assert(~isfile(file));save(file,'operating_point','metadata','-v7.3');
        record=struct('path',file,'sha256',file_hash(file),'snapshot_s',snapshot,'production_recovery_allowed',false);
        o=Extract_HeatDriveECC_ObservedStates(operating_point.loggedStates,10,1);
        keys={'ECC_Constitutive21_StateDelay','ECC_Constitutive21_SE_TempDelay','ECC_Constitutive21_SMA_TempDelay','SMAPressurePI_Integrator'};
        expected=[210 21 21 1];memory=struct();
        for k=1:numel(keys)
            name=keys{k};row=o.states(cellfun(@(x)strcmp(x.block_path,[model '/' name]),o.states));
            assert(isscalar(row) && row{1}.channel_count==expected(k),'OP is missing named memory %s',name);
            data=row{1}.values(end,:);
            assert(all(isfinite(data)),'Nonfinite named state at %s',name);
            memory.(name)=struct('width',numel(data),'min',min(data),'max',max(data));
        end
        assert(o.logged_state_group_count==73 && (~require_nonzero_pi || abs(memory.SMAPressurePI_Integrator.max)>0));
        record.public_state_group_count=o.logged_state_group_count;record.named_memory=memory;
    catch problem
        err=getReport(problem,'extended','hyperlinks','off');
    end
end

function proof=verified_warm_gate(repo,c3,s,base,src)
    r=read_verified(fullfile(repo,c3.warm_restore_review_relative_path),c3.warm_restore_review_sha256);
    assert(strcmp(r.schema,'ecc_se_warm_bridge_readback_v1') && strcmp(r.arm,'warm_restore') && ...
        r.bounded_warm_restart_verified && r.separate_MATLAB_process && r.all_named_values_exact && ...
        ~r.production_recovery_allowed && isequal(r.absolute_ticks(:).',s.warm_restore_window_ticks(:).') && ...
        strcmp(r.registration_sha256,c3.warm_registration_sha256) && ...
        strcmp(r.reference_execution_sha256,base.reference_execution_sha256) && ...
        strcmp(r.source_operating_point_sha256,src.operating_point_sha256));
    counts=struct2cell(r.packet_comparisons);
    assert(numel(counts)==4 && sum(cellfun(@(x)x.trace_keys,counts))==729 && ...
        all(cellfun(@(x)x.trace_keys==x.bitwise_matching_trace_keys,counts)));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(e.collection_complete && e.used_complete_operating_point && ~e.production_recovery_allowed && ...
        strcmp(e.source.prefix_review_sha256,src.prefix_review_sha256) && ...
        strcmp(e.source.prefix_execution_sha256,src.prefix_execution_sha256) && ...
        strcmp(e.source.operating_point_sha256,src.operating_point_sha256) && strcmp(e.source.operating_point_path,src.operating_point_path));
    proof=struct('review_sha256',c3.warm_restore_review_sha256,'execution_sha256',r.execution_sha256, ...
        'same_source_point_sha256',src.operating_point_sha256);
end

function [e,r,file]=checked_c3_source(repo,test,c3,run)
    r=read_verified(fullfile(repo,test.scoped_review_relative_path),test.scoped_review_sha256);
    assert(strcmp(r.schema,'ecc_se_native_c3_readback_v1') && strcmp(r.registration_sha256,test.c3_registration_sha256) && ...
        strcmp(r.reference_execution_sha256,run.reference_execution_sha256) && r.overlap_bitwise_exact && ...
        r.observed_mechanism_and_design.observed_scope_pass && r.requires_separate_native_terminal_restore && ...
        isempty(r.failed_diagnostic_gates) && ~r.rejected_diagnostic && ~r.periodic_steady_state && ...
        ~r.endpoint_eligible_for_bounded_followon_audit && ~r.production_recovery_allowed && ...
        r.terminal_reset_context.reset_at_tick==30000 && ~r.terminal_reset_context.native_endpoint_restore_verified);
    file=r.execution_path;e=read_verified(file,r.execution_sha256);
    assert(strcmp(e.schema,'ecc_se_native_c3_execution_v1') && strcmp(e.arm,'cycle3') && ...
        e.collection_complete && e.physical_simulation_completed && strcmp(e.stop_event,'ReachedStopTime') && ...
        ~e.source_state_modified && e.used_complete_operating_point && ~e.used_C200_or_C2_terminal_state && ...
        ~e.production_recovery_allowed && strcmp(e.model_sha256,run.model_sha256) && ...
        strcmp(e.registration_sha256,test.c3_registration_sha256) && strcmp(e.reference_execution_sha256,run.reference_execution_sha256) && ...
        isequal(e.window_s(:).',[c3.overlap_ticks(1) c3.new_cycle_ticks(2)]*.001) && e.process_pid~=run.process_pid);
end

function result=checked_successor_entry(repo,advance,test,prior,parent)
    r=read_verified(fullfile(repo,advance.endpoint_review_relative_path),advance.endpoint_review_sha256);
    assert(strcmp(r.schema,'ecc_se_native_endpoint_cost_readback_v1') && ...
        strcmp(r.registration_sha256,advance.endpoint_registration_sha256) && ...
        strcmp(r.c3_execution_sha256,prior.execution_sha256) && strcmp(r.parent_review_sha256,test.scoped_review_sha256) && ...
        strcmp(r.source_operating_point_sha256,parent.candidate.sha256) && r.same_native_endpoint_exact_and_advanced && ...
        r.permits_only_consideration_of_a_registered_C4 && ~r.production_recovery_allowed && ~r.periodic_steady_state && ...
        isequal(r.endpoint_ticks(:).',advance.entry_compare_ticks(:).'));
    a=r.arms.c3_endpoint_on;
    e=read_verified(a.path,a.sha256);
    assert(strcmp(e.arm,'c3_endpoint_on') && e.collection_complete && e.physical_simulation_completed && ...
        strcmp(e.stop_event,'ReachedStopTime') && e.process_pid==a.process_pid && ...
        strcmp(e.source.operating_point_sha256,parent.candidate.sha256) && ~e.source_state_modified && ...
        isequal(e.window_s(:).',advance.entry_compare_ticks(:).'* .001) && ...
        strcmp(e.observation_settings_effective.SimscapeLogSimulationStatistics,'on'));
    result=struct('review_sha256',advance.endpoint_review_sha256,'entry_sha256',a.sha256, ...
        'source_operating_point_sha256',r.source_operating_point_sha256);
end

function [e,r,file,name]=checked_chain_parent(repo,job,plan,run,start_tick)
    r=read_verified(job.parent_review_path,job.parent_review_sha256);
    assert(~r.rejected_diagnostic && r.candidate_may_only_enter_bounded_native_restore_audit && ...
        ~r.production_recovery_allowed && isequal(r.absolute_cycle_ticks(:).',[start_tick-10000 start_tick]));
    if job.target_cycle==plan.bootstrap_cycle+1
        p=char(java.io.File(fullfile(repo,plan.bootstrap_review_relative_path)).getCanonicalPath());
        assert(strcmpi(job.parent_review_path,p) && strcmp(job.parent_review_sha256,plan.bootstrap_review_sha256) && ...
            strcmp(r.schema,'ecc_se_native_c4_readback_v1') && strcmp(r.registration_sha256,plan.bootstrap_registration_sha256));
        name='QUARANTINE_native_C4_operating_point.mat';schema='ecc_se_native_c4_execution_v1';arm='cycle4';
    else
        assert(strcmp(r.schema,'ecc_se_native_chain_cycle_readback_v1') && r.completed_cycle==job.target_cycle-1 && ...
            strcmp(r.chain_registration_sha256,job.chain_registration_sha256));
        if r.completed_cycle>plan.max_registered_cycle
            assert(strcmp(r.chain_extension_sha256,job.extension.sha256),'Prior OP came from a different extension.');
        end
        name='QUARANTINE_native_chain_operating_point.mat';schema='ecc_se_native_chain_execution_v1';arm='chain_cycle';
    end
    g=struct2cell(r.diagnostic_gates);
    assert(numel(g)==15 && all(cellfun(@(x)islogical(x) && isscalar(x) && x,g)));
    file=r.execution_path;e=read_verified(file,r.execution_sha256);
    assert(strcmp(e.schema,schema) && strcmp(e.arm,arm) && e.collection_complete && e.physical_simulation_completed && ...
        strcmp(e.stop_event,'ReachedStopTime') && strcmp(e.registration_sha256,r.registration_sha256) && ...
        strcmp(e.reference_execution_sha256,run.reference_execution_sha256) && strcmp(e.model_sha256,run.model_sha256) && ...
        e.used_complete_operating_point && ~e.used_C200_or_C2_terminal_state && ~e.source_state_modified && ...
        ~e.production_recovery_allowed && e.process_pid~=run.process_pid && ...
        isequal(e.window_s(:).',[start_tick-10000 start_tick]*.001) && ...
        e.command_extension.extended_tick_count==start_tick+1);
end

function check_chain_extension(job,plan)
    d=job.extension;s=read_verified(d.path,d.sha256);limits=s.cycle_range(:).';
    assert(strcmp(s.schema,'ecc_se_native_guarded_chain_extension_v1') && ...
        strcmp(s.base_registration_sha256,job.chain_registration_sha256) && ~s.production_recovery_allowed && ...
        numel(limits)==2 && limits(1)==plan.max_registered_cycle+1 && limits(2)<=32 && ...
        job.target_cycle>=limits(1) && job.target_cycle<=limits(2));
    p=read_verified(s.sealed_source_progress_path,s.sealed_source_progress_sha256);
    assert(strcmp(p.schema,'ecc_se_native_chain_progress_v1') && p.latest_mechanism_passed_cycle==limits(1)-1 && ...
        strcmp(p.chain_registration_sha256,job.chain_registration_sha256) && ~p.production_recovery_allowed);
    if job.target_cycle==limits(1)
        assert(strcmp(p.completed_reviews(end).path,job.parent_review_path) && ...
            strcmp(p.completed_reviews(end).sha256,job.parent_review_sha256),'First extension must start at the sealed C20.');
    end
end

function result=checked_chain_entry(job,run,parent,prior,path,digest)
    r=read_verified(path,digest);
    assert(strcmp(r.schema,'ecc_se_native_chain_seam_readback_v1') && r.bounded_full_cycle_may_start, ...
        'Expected the passed short-window receipt for this actual cycle.');
    assert( ...
        ~r.production_recovery_allowed && strcmp(r.registration_sha256,run.registration_sha256) && ...
        strcmp(r.parent_review_sha256,job.parent_review_sha256) && strcmp(r.parent_execution_sha256,prior.execution_sha256) && ...
        strcmp(r.source_operating_point_sha256,parent.candidate.sha256) && isequal(r.absolute_ticks(:).',job.entry_ticks(:).'));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(strcmp(e.schema,'ecc_se_native_chain_execution_v1') && strcmp(e.arm,'chain_seam') && ...
        e.collection_complete && e.physical_simulation_completed && strcmp(e.stop_event,'ReachedStopTime') && ...
        strcmp(e.registration_sha256,run.registration_sha256) && strcmp(e.model_sha256,run.model_sha256) && ...
        strcmp(e.source.operating_point_sha256,parent.candidate.sha256) && ...
        ~e.source_state_modified && ~e.production_recovery_allowed && e.process_pid~=run.process_pid);
    result=struct('review_sha256',digest,'entry_sha256',r.execution_sha256, ...
        'source_operating_point_sha256',r.source_operating_point_sha256);
end

function [op,src]=admitted_candidate(path,digest,run,s,snapshot)
    r=read_verified(path,digest);
    assert(strcmp(r.schema,s.readback_schema) && strcmp(r.arm,s.arm) && ...
        r.all_named_values_exact && r.(s.gate) && ~r.production_recovery_allowed && ...
        strcmp(r.registration_sha256,s.registration_sha256) && strcmp(r.reference_execution_sha256,run.reference_execution_sha256));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(strcmp(e.schema,s.execution_schema) && strcmp(e.arm,s.arm) && e.collection_complete && ...
        e.physical_simulation_completed && strcmp(e.stop_event,'ReachedStopTime') && ~e.production_recovery_allowed && ...
        ~e.source_state_modified && ~e.used_C200_or_C2_terminal_state && ...
        e.used_complete_operating_point==strcmp(s.arm,'bridge') && strcmp(e.model_sha256,run.model_sha256) && ...
        strcmp(e.registration_sha256,s.registration_sha256) && ...
        strcmp(e.reference_execution_sha256,run.reference_execution_sha256) && e.process_pid~=run.process_pid && e.window_s(end)==snapshot);
    [op,src]=load_candidate(e,r.execution_path,path,digest,r,run,s.registration_sha256,s.candidate_name,snapshot);
end

function [op,src]=load_candidate(e,execution_path,path,digest,r,run,registration_sha,candidate_name,snapshot)
    c=e.candidate;verify(c.path,c.sha256);
    [parent,name,ext]=fileparts(c.path);
    assert(strcmp([name ext],candidate_name) && strcmpi(parent,fileparts(execution_path)) && ...
        strcmp(c.sha256,r.candidate_sha256) && c.snapshot_s==snapshot && ~c.production_recovery_allowed);
    x=load(c.path,'operating_point','metadata');op=x.operating_point;m=x.metadata;
    assert(isa(op,'Simulink.op.ModelOperatingPoint') && op.snapshotTime==snapshot && ...
        op.loggedStates.numElements==73 && m.global_time_s==snapshot && m.process_pid==e.process_pid && ...
        strcmp(m.model_sha256,run.model_sha256) && strcmp(m.registration_sha256,registration_sha) && ~m.production_recovery_allowed);
    src=struct('prefix_review_path',path,'prefix_review_sha256',digest,'prefix_execution_sha256',r.execution_sha256, ...
        'prefix_process_pid',e.process_pid,'operating_point_path',c.path,'operating_point_sha256',c.sha256,'snapshot_s',snapshot);
end

function proof=verified_moving_gate(repo,s,base,src)
    r=read_verified(fullfile(repo,s.moving_restore_review_relative_path),s.moving_restore_review_sha256);
    assert(strcmp(r.schema,'ecc_se_moving_restore_readback_v1') && strcmp(r.arm,'restore') && ...
        r.moving_stage2_disk_handoff_verified && r.separate_MATLAB_process && r.all_named_values_exact && ...
        ~r.production_recovery_allowed && isequal(r.absolute_ticks(:).',[base.snapshot_tick base.stop_tick]) && ...
        strcmp(r.registration_sha256,s.moving_registration_sha256) && ...
        strcmp(r.reference_execution_sha256,base.reference_execution_sha256) && strcmp(r.candidate_sha256,src.operating_point_sha256));
    counts=struct2cell(r.packet_comparisons);
    assert(numel(counts)==4 && sum(cellfun(@(x)x.trace_keys,counts))==729 && ...
        all(cellfun(@(x)x.trace_keys==x.bitwise_matching_trace_keys,counts)));
    e=read_verified(r.execution_path,r.execution_sha256);
    assert(e.collection_complete && e.used_complete_operating_point && ~e.production_recovery_allowed && ...
        strcmp(e.prefix.prefix_review_sha256,src.prefix_review_sha256) && ...
        strcmp(e.prefix.prefix_execution_sha256,src.prefix_execution_sha256) && ...
        strcmp(e.prefix.operating_point_sha256,src.operating_point_sha256) && strcmp(e.prefix.operating_point_path,src.operating_point_path));
    proof=struct('review_sha256',s.moving_restore_review_sha256,'execution_sha256',r.execution_sha256, ...
        'same_source_point_sha256',src.operating_point_sha256);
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
