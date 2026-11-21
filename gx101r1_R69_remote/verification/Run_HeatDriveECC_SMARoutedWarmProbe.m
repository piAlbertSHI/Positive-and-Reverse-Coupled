function run=Run_HeatDriveECC_SMARoutedWarmProbe(repo,registration,digest,root,arm,cut_review,cut_digest,python)
% One process, one simulation, and exactly one registered full-state import.
    assert(strcmp(version('-release'),'2025b'));
    s=read_verified(registration,digest);
    whole=strcmp(arm,'C003');down_entry=strcmp(arm,'D_entry');down_cycle=strcmp(arm,'D_C002');
    down_next=strcmp(arm,'D_C2_entry');down_c3=strcmp(arm,'D_C003');
    finite_next=down_next && strcmp(s.schema,'ecc_sma_hhex_finite_bundle_C2_entry_registration_v1');
    finite_c3=down_c3 && strcmp(s.schema,'ecc_sma_hhex_finite_bundle_warm_C3_registration_v1');
    finite_from_C2=finite_next || finite_c3;
    from_downstream_C2=down_next || down_c3;
    downstream=down_entry || down_cycle || from_downstream_C2;held=whole || down_cycle || down_c3;
    if from_downstream_C2
        c=s;
        assert((finite_from_C2 || strcmp(c.schema,'ecc_sma_hhex_downstream_warm_C3_registration_v1')) && ...
            c.command_end_tick==30000 && ...
            ~c.production_recovery_allowed && ~c.table4_eligible && same_file(root,c.fresh_output_root));
        parent=read_verified(fullfile(repo,c.C2_registration.repo_path),c.C2_registration.sha256);
        if finite_from_C2
            assert(strcmp(parent.schema,'ecc_sma_hhex_finite_bundle_warm_C2_registration_v1') && ...
                ~isfield(parent,'terminal_reacquisition'));
            if finite_next,assert(~c.entry_saves_state);else,assert(c.terminal_state_held_in_memory_until_review);end
        else
            assert(c.terminal_state_held_in_memory_until_review && ...
                strcmp(parent.schema,'ecc_sma_hhex_downstream_warm_C2_registration_v1') && isfield(parent,'terminal_reacquisition'));
        end
        assert(~parent.production_recovery_allowed && ~parent.table4_eligible);
        s=read_verified(fullfile(repo,parent.entry_registration.repo_path),parent.entry_registration.sha256);
        if down_next
            assert(nargin==7 && isempty(cut_review) && isempty(cut_digest));
            win=c.seam_ticks(:).';assert(isequal(win,[20000 20500]));
        else
            assert(nargin==8 && ~isempty(cut_review) && ~isempty(cut_digest));
            win=c.absolute_ticks(:).';assert(isequal(win,[20000 30000]));
        end
    elseif down_cycle
        assert(nargin==8 && ~isempty(cut_review) && ~isempty(cut_digest));
        c=s;
        assert(any(strcmp(c.schema,{'ecc_sma_hhex_downstream_warm_C2_registration_v1', ...
            'ecc_sma_hhex_finite_bundle_warm_C2_registration_v1'})) && ...
            c.terminal_state_held_in_memory_until_review && ~c.production_recovery_allowed && ...
            ~c.table4_eligible && same_file(root,c.fresh_output_root));
        s=read_verified(fullfile(repo,c.entry_registration.repo_path),c.entry_registration.sha256);
        win=c.absolute_ticks(:).';assert(isequal(win,[10000 20000]));
    elseif down_entry
        assert(nargin==7 && isempty(cut_review) && isempty(cut_digest) && same_file(root,s.fresh_output_root));
        win=s.absolute_ticks(:).';assert(isequal(win,[10000 10500]));
    elseif whole
        assert(nargin==8 && isempty(cut_review) && isempty(cut_digest));
        c=s;
        assert(strcmp(c.schema,'ecc_sma_routed_warm_C3_registration_v1') && ...
            ~c.production_recovery_allowed && ~c.table4_eligible && ...
            same_file(root,c.fresh_output_root) && c.terminal_state_held_in_memory_until_review);
        s=read_verified(fullfile(repo,c.warm_registration.repo_path),c.warm_registration.sha256);
        win=c.absolute_ticks(:).';
        assert(isequal(win,[20000 30000]));
    else
        assert(nargin==7);
        win=s.arms.(arm)(:).';
    end
    finite_bundle=(down_entry || down_cycle || finite_from_C2) && ...
        strcmp(s.schema,'ecc_sma_hhex_finite_bundle_C1_entry_registration_v1');
    assert(~finite_from_C2 || finite_bundle);
    if down_cycle
        assert(finite_bundle==strcmp(c.schema,'ecc_sma_hhex_finite_bundle_warm_C2_registration_v1'));
    end
    if downstream
        assert((finite_bundle || strcmp(s.schema,'ecc_sma_hhex_downstream_C1_entry_registration_v1')) && ...
            s.required_trace_identities==751 && s.unchanged_command_count==28 && ...
            s.clock_reference_s==0 && ~s.production_recovery_allowed && ~s.table4_eligible);
    else
        assert(strcmp(s.schema,'ecc_sma_routed_warm_handoff_v1') && ~s.production_recovery_allowed);
    end
    stop=win(2)*.001;start=win(1)*.001;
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
        'collection_complete',false,'physics_completed',false, ...
        'used_complete_operating_point',false,'source_state_modified',false, ...
        'production_recovery_allowed',false,'Table4_eligible',false,'simulation_calls',0,'failure','');
    pending=[];model='';
    if downstream,run.schema='ecc_sma_hhex_downstream_warm_execution_v1';
    else,run.C2_execution_sha256=s.C2_execution.sha256;end
    if held
        validator=fullfile(v,'Run_HeatDriveECC_SMARoutedWarmC3.py');
        if down_cycle,validator=fullfile(v,'Run_HeatDriveECC_HHEXDownstreamWarm.py');end
        if down_cycle && finite_bundle,validator=fullfile(v,'Run_HeatDriveECC_HHEXFiniteWarmC2.py');end
        if down_c3,validator=fullfile(v,'Run_HeatDriveECC_HHEXDownstreamC3.py');end
        if finite_c3,validator=fullfile(v,'Run_HeatDriveECC_HHEXFiniteWarmC3.py');end
        run.independent_readback_source_sha256=file_hash(validator);
        run.terminal_state_held_in_memory_until_review=true;
        if whole,run.warm_handoff_sha256=c.warm_handoff.sha256;end
    end
    try
        if downstream
            [e,q,d,origin]=downstream_origin(repo,s,finite_bundle);
            run.C1_execution_sha256=origin.execution.sha256;
            run.return_observation=e.return_observation;
            if finite_bundle,run.finite_bundle_C1_origin=true;end
            if from_downstream_C2
                if finite_from_C2
                    [prior,q]=finite_bundle_C2_origin(c,parent,e);
                    run.finite_bundle_C2_origin=true;
                else
                    [prior,q]=downstream_C2_origin(c,parent,e);
                end
                run.C2_execution_sha256=prior.cycle_matlab.execution.sha256;
                run.C2_readback_sha256=prior.cycle_readback.sha256;
            end
        else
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
        end
        ref=read_verified(fullfile(repo,d.reference.path),d.reference.sha256);
        spec=read_verified(fullfile(repo,d.native_program.path),d.native_program.sha256);
        if downstream
            assert(~ismember(e.return_observation,spec.workspace_signals));
            spec.workspace_signals=[spec.workspace_signals(:);{e.return_observation}];
        end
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
        if downstream && ~from_downstream_C2
            assert(stop<=20 && numel(fieldnames(run.original_command_hashes))==28);
            run.command_hashes=run.original_command_hashes;run.unchanged_command_count=28;
        else
            if from_downstream_C2,last=c.command_end_tick;else,last=s.command_end_tick;end
            [horizons,witness]=extend_commands(names,horizons,last);
            run.command_hashes=Read_HeatDriveECC_SMARoutedCommands(model,horizons);
            run.unchanged_command_count=numel(setdiff(fieldnames(horizons),names));
            for k=setdiff(fieldnames(horizons),names).'
                assert(strcmp(run.command_hashes.(k{1}),e.commands.(k{1})));
            end
        end
        if whole
            handoff=record(c.warm_handoff);
            assert(handoff.same_model_split_pass && handoff.protected_inputs_unchanged && ...
                ~handoff.production_recovery_allowed && strcmp(handoff.registration.sha256,c.warm_registration.sha256));
            rows=handoff.completed(strcmp({handoff.completed.arm},'anchor'));
            assert(isscalar(rows) && rows.scope_pass);
            a=record(rows);b=record(a.execution);
            assert(a.scope_pass && a.entry_against_cold_C2_terminal.bitwise_matching_trace_keys==750 && ...
                a.samples==501 && b.process_pid~=run.process_pid && ...
                strcmp(b.model_sha256,e.model_sha256) && strcmp(b.source.sha256,s.C2_operating_point.sha256));
            assert(isequaln(run.command_hashes,b.command_hashes),'C3 must use the already tested warm commands.');
        elseif strcmp(arm,'anchor') || down_next
            file=fullfile(folder,'extended_command_witness.mat');
            save(file,'witness','-v7');
            run.command_witness=struct('path',file,'sha256',file_hash(file));
        end

        if downstream
            if from_downstream_C2
                assert(start==20);src=c.C2_operating_point;
            else
                assert(start==10);src=s.source_operating_point;
            end
            expected=q.named_public_memory;
            assert(same_file(src.path,q.path));
            if down_cycle
                entry=read_verified(cut_review,cut_digest);
                assert(same_file(cut_review,fullfile(s.fresh_output_root,'D_entry','independent_entry_readback.json')) && ...
                    strcmp(entry.schema,'ecc_sma_hhex_downstream_C1_entry_readback_v1') && entry.scope_pass && ...
                    strcmp(entry.registration.sha256,c.entry_registration.sha256) && ...
                    strcmp(entry.source_C1_operating_point_sha256,src.sha256) && ...
                    entry.first_frame.bitwise_matching_trace_keys==751 && entry.samples==501 && ...
                    ~entry.production_recovery_allowed);
                witness=record(entry.execution);
                assert(witness.process_pid~=run.process_pid && witness.physics_completed && ...
                    strcmp(witness.model_sha256,e.model_sha256) && strcmp(witness.source.sha256,src.sha256) && ...
                    strcmp(witness.C1_execution_sha256,origin.execution.sha256) && isequaln(witness.command_hashes,e.commands));
                run.entry_readback=struct('path',cut_review,'sha256',cut_digest);
                if finite_bundle
                    qualified=record(c.qualified_entry_result);
                    assert(c.previous_cycle_not_modified && same_file(cut_review,c.qualified_entry_readback.path) && ...
                        strcmp(cut_digest,c.qualified_entry_readback.sha256) && ...
                        strcmp(qualified.schema,'ecc_sma_hhex_finite_bundle_C1_entry_result_v1') && qualified.entry_pass && ...
                        qualified.entry_matlab.completed && qualified.entry_matlab.process_exit==0 && ...
                        same_file(qualified.entry_readback.path,cut_review) && strcmp(qualified.entry_readback.sha256,cut_digest) && ...
                        same_file(src.path,c.source_operating_point.path) && strcmp(src.sha256,c.source_operating_point.sha256) && ...
                        witness.finite_bundle_C1_origin && ~isfield(c,'terminal_reacquisition'));
                end
                if isfield(c,'terminal_reacquisition')
                    sealed=record(c.terminal_reacquisition.post_exit_result);
                    previous=record(sealed.original_run_result);r0=record(sealed.cycle_readback);
                    prior=record(previous.cycle_matlab.execution);
                    assert(strcmp(sealed.schema,'ecc_sma_hhex_warm_C2_post_exit_result_v1') && ...
                        sealed.C2_scope_pass && ~sealed.candidate_written && ~sealed.restart_eligible && ...
                        ~sealed.production_recovery_allowed && ~sealed.Table4_eligible && ...
                        previous.entry_pass && ~previous.candidate_written && r0.post_exit_evidence_only && ...
                        r0.C2_scope_pass && r0.C2_original_and_routed_mechanism_pass && r0.C2_capacity_pass && ...
                        same_file(cut_review,previous.entry_readback.path) && strcmp(cut_digest,previous.entry_readback.sha256) && ...
                        strcmp(r0.source.sha256,previous.cycle_matlab.execution.sha256) && ...
                        prior.collection_complete && prior.physics_completed && prior.process_pid~=run.process_pid && ...
                        strcmp(prior.source.sha256,src.sha256) && strcmp(prior.model_sha256,run.model_sha256) && ...
                        isequaln(prior.command_hashes,run.command_hashes));
                    run.reference_C2_execution=previous.cycle_matlab.execution;
                end
            end
            if down_c3
                seam=read_verified(cut_review,cut_digest);short=record(seam.execution);
                entry_root=root;entry_digest=digest;
                if finite_c3
                    r=c.qualified_entry_registration;
                    registered=read_verified(fullfile(repo,r.repo_path),r.sha256);
                    qualified=record(c.qualified_entry_result);
                    entry_root=registered.fresh_output_root;entry_digest=r.sha256;
                    assert(strcmp(registered.schema,'ecc_sma_hhex_finite_bundle_C2_entry_registration_v1') && ...
                        ~registered.entry_saves_state && strcmp(registered.C2_registration.sha256,c.C2_registration.sha256) && ...
                        strcmp(registered.C2_result.sha256,c.C2_result.sha256) && ...
                        same_file(registered.C2_operating_point.path,src.path) && strcmp(registered.C2_operating_point.sha256,src.sha256) && ...
                        strcmp(qualified.schema,'ecc_sma_hhex_finite_bundle_C2_entry_result_v1') && ...
                        qualified.entry_pass && qualified.entry_matlab.completed && qualified.entry_matlab.process_exit==0 && ...
                        strcmp(qualified.registration.sha256,entry_digest) && ...
                        same_file(cut_review,qualified.entry_readback.path) && strcmp(cut_digest,qualified.entry_readback.sha256) && ...
                        same_file(cut_review,c.qualified_entry_readback.path) && strcmp(cut_digest,c.qualified_entry_readback.sha256) && ...
                        short.finite_bundle_C2_origin);
                end
                assert(same_file(cut_review,fullfile(entry_root,'D_C2_entry','independent_C3_entry_readback.json')) && ...
                    strcmp(seam.schema,'ecc_sma_hhex_downstream_C3_entry_readback_v1') && seam.scope_pass && ...
                    strcmp(seam.registration.sha256,entry_digest) && strcmp(seam.C2_operating_point.sha256,src.sha256) && ...
                    seam.exact_C2_terminal_entry.bitwise_matching_trace_keys==751 && seam.samples==501 && ...
                    ~seam.production_recovery_allowed && ~seam.checkpoint_written && ...
                    short.physics_completed && short.process_pid~=run.process_pid && ...
                    strcmp(short.model_sha256,run.model_sha256) && strcmp(short.source.sha256,src.sha256) && ...
                    strcmp(short.C2_execution_sha256,run.C2_execution_sha256) && isequaln(short.command_hashes,run.command_hashes));
                verify(seam.command_witness.path,seam.command_witness.sha256);
                run.entry_readback=struct('path',cut_review,'sha256',cut_digest);
            end
        elseif strcmp(arm,'resume')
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
        if from_downstream_C2
            assert(m.candidate_not_restore_authority && strcmp(m.registration_sha256,c.C2_registration.sha256) && ...
                strcmp(m.source_execution_sha256,run.C2_execution_sha256) && ...
                strcmp(m.independent_readback_sha256,run.C2_readback_sha256));
        elseif downstream
            assert(m.candidate_not_restore_authority && ...
                strcmp(m.cycle_registration_sha256,s.source_registration.sha256) && ...
                strcmp(m.source_execution_sha256,origin.execution.sha256) && ...
                strcmp(m.independent_readback_sha256,origin.readback.sha256));
        elseif strcmp(arm,'resume')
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
        if held
            input=input.setModelParameter('SaveFinalState','on','SaveOperatingPoint','on', ...
                'FinalStateName','routed_pending_terminal');
        elseif strcmp(arm,'cut')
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
        if held && ismember('routed_pending_terminal',out.who)
            pending=out.get('routed_pending_terminal');
        end
        clear out
        clear observer
        if ~held,clear cleanup_model;end
    catch err
        run.failure=getReport(err,'extended','hyperlinks','off');
    end
    p=fullfile(folder,'execution.json');write_json(p,run);
    if held
        decision=decide_terminal(pending,folder,model,run,p,python,validator,registration,digest,down_cycle,finite_bundle);
        clear pending cleanup_model
        fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',p,'sha256',file_hash(p), ...
            'collection_complete',run.collection_complete,'terminal_written',decision.written, ...
            'terminal_decision_path',decision.path_to_decision,'terminal_decision_sha256',file_hash(decision.path_to_decision), ...
            'failure',decision.reason)));
        assert(decision.written,'HeatDriveECC:SMARoutedWarmTerminalNotAdmitted','%s',decision.reason);
        return
    end
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',p,'sha256',file_hash(p), ...
        'collection_complete',run.collection_complete,'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SMARoutedWarmArmIncomplete','%s',run.failure);
end

function [e,q,d,z]=downstream_origin(repo,s,bundle)
    z=record(s.source_result);
    e=record(z.execution);proof=record(z.readback);q=record(z.terminal_decision);
    schema='ecc_sma_hhex_downstream_cold_C1_execution_v1';
    if bundle,schema='ecc_sma_hhex_finite_bundle_cold_C1_execution_v1';end
    assert(z.matlab_exit==0 && z.C1_scope_pass && z.candidate_written && ...
        ~z.production_recovery_allowed && strcmp(z.registration.sha256,s.source_registration.sha256) && ...
        e.collection_complete && e.physics_completed && ~e.complete_state_imported && ...
        strcmp(e.schema,schema) && ...
        strcmp(e.cycle_registration_sha256,s.source_registration.sha256) && proof.C1_scope_pass && ...
        proof.C1_original_and_routed_mechanism_pass && proof.C1_capacity_pass && proof.named_channels==751 && ...
        q.written && ~q.restart_eligible && ~q.production_recovery_allowed && q.snapshot_s==10 && ...
        strcmp(q.sha256,s.source_operating_point.sha256) && strcmp(q.execution_sha256,z.execution.sha256) && ...
        strcmp(q.readback_sha256,z.readback.sha256));
    p=s.source_registration;
    c=read_verified(fullfile(repo,p.repo_path),p.sha256);
    if bundle
        assert(strcmp(c.schema,'ecc_sma_hhex_finite_bundle_cold_C1_registration_v1') && ...
            proof.separate_HHEX_and_return_diagnostics.shared_sink_pass && ...
            q.public_state_group_count==73 && strcmp(q.schema,'ecc_sma_hhex_finite_bundle_cold_C1_terminal_decision_v1'));
        k=c.source_contract;source=read_verified(fullfile(repo,k.path),k.sha256);
        k=source.baseline_registration;c=read_verified(fullfile(repo,k.path),k.sha256);
    end
    p=c.parent_C1_registration;
    first=read_verified(fullfile(repo,p.repo_path),p.sha256);
    d=record(first.design);
end

function [z,q]=downstream_C2_origin(c,parent,model_evidence)
    z=record(c.C2_result);e=record(z.cycle_matlab.execution);
    p=record(z.cycle_readback);q=record(z.terminal_decision);
    assert(strcmp(z.schema,'ecc_sma_hhex_downstream_warm_C2_result_v1') && ...
        strcmp(z.registration.sha256,c.C2_registration.sha256) && z.reused_existing_entry && ...
        z.C2_scope_pass && z.candidate_written && z.cycle_matlab.completed && z.cycle_matlab.process_exit==0 && ...
        ~z.production_recovery_allowed && ~z.Table4_eligible && e.physics_completed && e.collection_complete && ...
        e.used_complete_operating_point && ~e.source_state_modified && ...
        strcmp(e.registration_sha256,c.C2_registration.sha256) && strcmp(e.model_sha256,model_evidence.model_sha256) && ...
        isequaln(e.command_hashes,model_evidence.commands) && isequal(e.window_s(:).',[10 20]) && ...
        p.C2_scope_pass && p.C2_original_and_routed_mechanism_pass && p.C2_capacity_pass && ~p.post_exit_evidence_only && ...
        strcmp(p.source.sha256,z.cycle_matlab.execution.sha256) && p.reference_C2_physics_ledger_equal && ...
        p.exact_reference_C2_trajectory.bitwise_matching_trace_keys==751 && p.exact_reference_C2_trajectory.window_samples==10001 && ...
        q.written && q.scope_pass && ~q.restart_eligible && ~q.production_recovery_allowed && q.snapshot_s==20 && ...
        same_file(q.path,c.C2_operating_point.path) && strcmp(q.sha256,c.C2_operating_point.sha256) && ...
        same_file(q.path,fullfile(parent.fresh_output_root,'D_C002','QUARANTINE_HHEX_downstream_C2_operating_point.mat')) && ...
        strcmp(q.execution_sha256,z.cycle_matlab.execution.sha256) && strcmp(q.readback_sha256,z.cycle_readback.sha256));
end

function [z,q]=finite_bundle_C2_origin(c,parent,model_evidence)
    z=record(c.C2_result);e=record(z.cycle_matlab.execution);
    p=record(z.cycle_readback);q=record(z.terminal_decision);
    assert(strcmp(z.schema,'ecc_sma_hhex_finite_bundle_warm_C2_result_v1') && ...
        strcmp(z.registration.sha256,c.C2_registration.sha256) && z.reused_existing_entry && ...
        z.C2_scope_pass && z.candidate_written && z.cycle_matlab.completed && z.cycle_matlab.process_exit==0 && ...
        ~z.production_recovery_allowed && ~z.Table4_eligible && e.physics_completed && e.collection_complete && ...
        e.finite_bundle_C1_origin && e.used_complete_operating_point && ~e.source_state_modified && ...
        strcmp(e.registration_sha256,c.C2_registration.sha256) && strcmp(e.model_sha256,model_evidence.model_sha256) && ...
        isequaln(e.command_hashes,model_evidence.commands) && isequal(e.window_s(:).',[10 20]) && ...
        p.C2_scope_pass && p.C2_original_and_routed_mechanism_pass && p.C2_capacity_pass && ...
        p.full_cycle_mechanism_evaluated && p.signed_HHEX_and_shared_sink_pass && p.sample_count==10001 && ...
        p.exact_warm_prefix.window_samples==501 && p.exact_warm_prefix.bitwise_matching_trace_keys==751 && ...
        p.exact_C1_terminal_entry.bitwise_matching_trace_keys==751 && ...
        strcmp(p.source.sha256,z.cycle_matlab.execution.sha256) && ...
        strcmp(q.schema,'ecc_sma_hhex_finite_bundle_warm_C2_terminal_decision_v1') && ...
        q.written && q.scope_pass && ~q.restart_eligible && ~q.production_recovery_allowed && q.snapshot_s==20 && ...
        same_file(q.path,c.C2_operating_point.path) && strcmp(q.sha256,c.C2_operating_point.sha256) && ...
        same_file(q.path,fullfile(parent.fresh_output_root,'D_C002','QUARANTINE_HHEX_finite_bundle_C2_operating_point.mat')) && ...
        strcmp(q.execution_sha256,z.cycle_matlab.execution.sha256) && strcmp(q.readback_sha256,z.cycle_readback.sha256));
end

function r=decide_terminal(operating_point,folder,model,run,execution,python,validator,registration,digest,down_cycle,finite_bundle)
    r=struct('schema','ecc_sma_routed_C3_terminal_decision_v1','written',false, ...
        'execution_sha256',file_hash(execution),'registration_sha256',digest, ...
        'scope_pass',false,'restart_eligible',false,'production_recovery_allowed',false,'reason','');
    review=fullfile(folder,'independent_C3_readback.json');
    result_key='C3_scope_pass';prefix_count=750;basename='QUARANTINE_routed_C3_operating_point.mat';
    if down_cycle
        r.schema='ecc_sma_hhex_downstream_C2_terminal_decision_v1';
        review=fullfile(folder,'independent_C2_readback.json');
        result_key='C2_scope_pass';prefix_count=751;basename='QUARANTINE_HHEX_downstream_C2_operating_point.mat';
    elseif strcmp(run.arm,'D_C003')
        r.schema='ecc_sma_hhex_downstream_C3_terminal_decision_v1';
        prefix_count=751;basename='QUARANTINE_HHEX_downstream_C3_operating_point.mat';
    end
    if down_cycle && finite_bundle
        r.schema='ecc_sma_hhex_finite_bundle_warm_C2_terminal_decision_v1';
        basename='QUARANTINE_HHEX_finite_bundle_C2_operating_point.mat';
    end
    if strcmp(run.arm,'D_C003') && finite_bundle
        r.schema='ecc_sma_hhex_finite_bundle_warm_C3_terminal_decision_v1';
        basename='QUARANTINE_HHEX_finite_bundle_C3_operating_point.mat';
    end
    try
        verify(validator,run.independent_readback_source_sha256);
        command=sprintf('"%s" "%s" --registration "%s" --registration-sha256 "%s" --execution "%s" --execution-sha256 "%s"', ...
            python,validator,registration,digest,execution,r.execution_sha256);
        [code,message]=system(command);
        r.readback_exit=code;r.readback_message=message;
        if isfile(review)
            r.readback_path=review;r.readback_sha256=file_hash(review);
            proof=read_verified(review,r.readback_sha256);
            assert(strcmp(proof.source.sha256,r.execution_sha256) && strcmp(proof.registration.sha256,digest));
            r.scope_pass=proof.(result_key);
        end
        if code==0 && r.scope_pass
            if down_cycle,assert(proof.C2_original_and_routed_mechanism_pass && proof.C2_capacity_pass);
            else,assert(proof.C3_original_and_routed_mechanism_pass && proof.C3_capacity_pass);end
            assert(run.collection_complete && proof.exact_warm_prefix.bitwise_matching_trace_keys==prefix_count && ...
                proof.exact_warm_prefix.window_samples==501 && ...
                proof.candidate_may_be_quarantined_for_separate_next_seam_audit && ...
                ~proof.production_recovery_allowed && ~proof.restart_eligible);
            if down_cycle && finite_bundle
                assert(proof.sample_count==10001 && proof.exact_C1_terminal_entry.bitwise_matching_trace_keys==751 && ...
                    proof.exact_C1_terminal_entry.window_samples==1 && proof.full_cycle_mechanism_evaluated && ...
                    proof.signed_HHEX_and_shared_sink_pass);
            end
            if strcmp(run.arm,'D_C003') && finite_bundle
                assert(proof.sample_count==10001 && proof.exact_C2_terminal_entry.bitwise_matching_trace_keys==751 && ...
                    proof.exact_C2_terminal_entry.window_samples==1 && proof.full_cycle_mechanism_evaluated && ...
                    proof.signed_HHEX_and_shared_sink_pass);
            end
            if isfield(run,'reference_C2_execution')
                assert(strcmp(proof.reference_C2_execution.sha256,run.reference_C2_execution.sha256) && ...
                    proof.reference_C2_physics_ledger_equal && proof.exact_reference_C2_trajectory.window_samples==10001 && ...
                    proof.exact_reference_C2_trajectory.bitwise_matching_trace_keys==751);
            end
            stop=run.window_s(2);
            assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==stop);
            r.named_public_memory=checked_memory(operating_point,model);
            r.public_state_group_count=73;
            file=fullfile(folder,basename);assert(~isfile(file));
            metadata=struct('global_time_s',stop,'model_sha256',run.model_sha256, ...
                'registration_sha256',digest,'source_execution_sha256',r.execution_sha256, ...
                'independent_readback_sha256',r.readback_sha256,'candidate_not_restore_authority',true, ...
                'production_recovery_allowed',false); %#ok<NASGU>
            save(file,'operating_point','metadata','-v7.3');
            r.path=file;r.sha256=file_hash(file);r.snapshot_s=stop;r.written=true;
        elseif isfile(review)
            r.reason='Independent full-cycle readback did not qualify the terminal state.';
        else
            r.reason='Independent full-cycle readback did not finish. No terminal state was exported.';
        end
    catch problem
        r.reason=getReport(problem,'extended','hyperlinks','off');
    end
    r.path_to_decision=fullfile(folder,'terminal_state_decision.json');write_json(r.path_to_decision,r);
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
