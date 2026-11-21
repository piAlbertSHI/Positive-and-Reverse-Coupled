function run=Run_HeatDriveECC_SMARoutedColdProbe(repo,design_file,digest,folder,cycle_file,cycle_digest,python,variant)
% Fresh cold solve. Selected runs keep the terminal state in memory until readback.
    assert(~isfolder(folder),'Require a new isolated output root.');
    assert(any(nargin==[4 6 7 8]));
    downstream=nargin==8;bundle=downstream && strcmp(variant,'HHEX_finite_bundle_C1');
    if downstream,assert(bundle || strcmp(variant,'HHEX_downstream_C1'));end
    d=read_verified(design_file,digest);
    assert(strcmp(d.schema,'ecc_sma_routed_inventory_cold_prefix_v1') && ...
        isequal([d.start_s d.stop_s d.step_s],[0 .5 .001]) && ...
        d.joint_intervention_not_factorial && d.preserve_actual_SMA_pump_power_mode && ...
        ~d.production_recovery_allowed && ~d.full_cycle_eligible);
    ref=read_verified(fullfile(repo,d.reference.path),d.reference.sha256);
    s=read_verified(fullfile(repo,d.native_program.path),d.native_program.sha256);
    assert(strcmp(version('-release'),'2025b') && ref.collection_complete && ...
        strcmp(ref.contract_sha256,d.native_program.sha256) && ~ref.complete_state_imported);
    v=fullfile(repo,'verification');old=pwd;oldpath=path;
    cleanup_path=onCleanup(@() restore(old,oldpath));addpath(repo,v);
    [rc,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(rc==0);
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));
    cleanup_diary=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');
    cleanup_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    run=struct('schema','ecc_sma_routed_inventory_cold_prefix_execution_v1', ...
        'registration_sha256',digest,'execution_commit',strtrim(commit), ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'pid',feature('getpid'), ...
        'window_s',[0 d.stop_s],'reference_execution_sha256',d.reference.sha256, ...
        'full_state_imported_or_saved',false,'collection_complete',false,'physics_completed',false, ...
        'restart_eligible',false,'Table4_eligible',false,'simulation_calls',0,'failure','');
    whole=nargin>=6;two=nargin==7;held=two || downstream;reuse=false;
    stop=d.stop_s;result_name='routed_prefix_execution.json';out=[];
    if whole
        stop=10;result_name='routed_cycle_execution.json';
        run.schema='ecc_sma_routed_inventory_cold_C1_execution_v1';
        run.window_s=[0 stop];run.cycle_registration_sha256=cycle_digest;
        run.collector_sha256=file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m'));
    end
    if two
        stop=20;result_name='routed_double_cycle_execution.json';
        run.schema='ecc_sma_routed_inventory_cold_C2_execution_v1';run.window_s=[0 stop];
        validator=fullfile(v,'Review_HeatDriveECC_SMARoutedCycle.py');
    elseif downstream
        result_name='HHEX_downstream_C1_execution.json';
        run.schema='ecc_sma_hhex_downstream_cold_C1_execution_v1';
        validator=fullfile(v,'Review_HeatDriveECC_HHEXDownstreamColdC1.py');
        if bundle
            result_name='HHEX_finite_bundle_C1_execution.json';
            run.schema='ecc_sma_hhex_finite_bundle_cold_C1_execution_v1';
            validator=fullfile(v,'Review_HeatDriveECC_HHEXFiniteColdC1.py');
        end
    end
    if held
        run=rmfield(run,'full_state_imported_or_saved');
        run.complete_state_imported=false;run.terminal_state_held_in_memory_until_audit=true;
        run.independent_readback_source_sha256=file_hash(validator);
    end
    try
        protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');
        verify(protected,ref.protected_model_sha256);verify(ref.model_path,ref.model_sha256);
        [~,model]=fileparts(ref.model_path);assert(~bdIsLoaded(model));
        if whole
            plan=read_verified(cycle_file,cycle_digest);
            if two
                [plan,c1,entry]=sealed_C1(repo,plan,digest);
                run.C1_execution_sha256=entry.C1_execution.sha256;
                run.C1_readback_sha256=entry.C1_readback.sha256;
            elseif downstream
                if bundle
                    [relocation,base,change,source]=finite_bundle_entry(repo,plan,folder);
                    run.finite_bundle_source_contract_sha256=plan.source_contract.sha256;
                    run.baseline_C1_execution_sha256=source.baseline_execution.sha256;
                    run.component_readback_sha256=source.component_readback.sha256;
                    [plan,screen]=downstream_entry(repo,relocation,relocation.fresh_output_root);
                else
                    relocation=plan;
                    [plan,screen]=downstream_entry(repo,relocation,folder);
                end
                run.relocation_screen_sha256=relocation.coupled_screen.sha256;
                run.upstream_C1_execution_sha256=relocation.parent_C1_execution.sha256;
                run.upstream_C1_readback_sha256=relocation.parent_C1_readback.sha256;
            end
            [prefix,after]=sealed_prefix(plan,digest);
            target=prefix.model_path;
            run.prefix_execution_sha256=plan.prefix_execution.sha256;
            run.prefix_readback_sha256=plan.prefix_readback.sha256;
            run.topology=prefix.topology;
            run.sealed_component_library=plan.component_library;
            run.component_source_sha256=prefix.component_source_sha256;
            run.model_sha256=prefix.model_sha256;
            run.model_path=target;
            library(plan.component_library.path,plan.component_library.sha256);
            if downstream
                run.source_model=struct('path',target,'sha256',run.model_sha256);
                if bundle,run.source_model=source.reference_model;end
                reuse=~bundle && isfield(relocation,'reuse_staged_model');
                if reuse
                    saved=relocation.reuse_staged_model;
                    prior=read_verified(saved.previous_execution.path,saved.previous_execution.sha256);
                    assert(prior.simulation_calls==0 && ~prior.physics_completed && ~prior.collection_complete && ...
                        strcmpi(char(java.io.File(prior.model_path).getCanonicalPath()), ...
                            char(java.io.File(saved.model.path).getCanonicalPath())) && ...
                        strcmp(prior.model_sha256,saved.model.sha256));
                    target=saved.model.path;verify(target,saved.model.sha256);run.model_sha256=saved.model.sha256;
                else
                    target=fullfile(folder,[model '.slx']);assert(~isfile(target));
                    copyfile(run.source_model.path,target);verify(target,run.source_model.sha256);
                end
                run.model_path=target;
                run.reused_unintegrated_model=reuse;
            end
        else
            target=fullfile(folder,[model '.slx']);copyfile(ref.model_path,target);
        end
        Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,target,folder);
        if held,addpath(fileparts(target),'-begin');end
        load_system(target);cleanup_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(target).getCanonicalPath())));
        run.numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        assert(isequaln(run.numerics.after,ref.execution_numerics));
        run.commands=Read_HeatDriveECC_SMARoutedCommands(model,ref.two_cycle_program.existing_input_horizons_s);
        run.material_law_changed=false;run.control_program_changed=false;
        pump=[model '/SMA Pressure Source (TL)'];
        run.pump_power_spec=get_param(pump,'power_spec');
        if whole
            assert(isequaln(run.commands,prefix.commands) && strcmp(run.pump_power_spec,prefix.pump_power_spec));
            if two,assert(isequaln(run.commands,c1.commands));end
            actual=Export_HeatDriveECC_TLConnectivity(model);
            if ~reuse && ~bundle,assert(isequal(root_nets(after),root_nets(actual)));end
            if downstream
                if bundle
                    assert(isequaln(run.commands,base.commands) && isequaln(run.numerics.after,base.numerics.after));
                    original=read_verified(base.topology.path,base.topology.sha256);
                    expected=root_nets(original);after=actual;
                    run.finite_bundle_mask=apply_finite_bundle_mask(change);
                elseif reuse
                    expected=apply_screened_relocation(model,after,screen.root_edit_contract,false);
                    after=actual;
                else
                    expected=apply_screened_relocation(model,actual,screen.root_edit_contract,true);
                    after=Export_HeatDriveECC_TLConnectivity(model);
                end
                assert(isequal(root_nets(after),expected),'Unexpected root net membership after relocation.');
                tfile=fullfile(folder,'routed_tl_topology.json');write_json(tfile,after);
                run.topology=struct('path',tfile,'sha256',file_hash(tfile));
                if ~reuse,save_system(model,target);run.model_sha256=file_hash(target);end
                existing=find_system(model,'LookUnderMasks','all','BlockType','ToWorkspace', ...
                    'VariableName',relocation.return_observation);
                assert(isscalar(existing) && ~ismember(relocation.return_observation,s.workspace_signals));
                s.workspace_signals=[s.workspace_signals(:);{relocation.return_observation}];
                run.return_observation=relocation.return_observation;
            end
            thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
            tfile=fullfile(folder,'routed_thermal_topology.json');write_json(tfile,thermal);
            run.thermal_topology=struct('path',tfile,'sha256',file_hash(tfile));
            run.control_volumes=routed_inventory(ref.control_volumes,d,prefix.edits);
            run.same_sealed_cold_model_without_rebuild=~downstream;
        else
            before=Export_HeatDriveECC_TLConnectivity(model);
            origin=read_verified(ref.topologies.tl_path,ref.topologies.tl_sha256);
            assert(isequal(root_nets(before),root_nets(origin)),'Wrong compiled cold reference template.');
            src=fullfile(v,'simscape_SMA_routed','+ecc_sma_routed','routed_inventory.ssc');
            run.component_source_sha256=file_hash(src);
            build=fullfile(folder,'component_build');pkg=fullfile(build,'+ecc_sma_routed');
            mkdir(pkg);copyfile(src,pkg);verify(fullfile(pkg,'routed_inventory.ssc'),run.component_source_sha256);
            addpath(build);cd(build);ssc_build('ecc_sma_routed');cd(folder);
            lib='ecc_sma_routed_lib';load_system(lib);cleanup_lib=onCleanup(@() close_system(lib,0));
            component=setdiff(find_system(lib,'SearchDepth',1,'Type','Block'),{lib});
            assert(isscalar(component) && strcmp(get_param(component{1},'SourceFile'),'ecc_sma_routed.routed_inventory'));
            [expected,changed]=apply_routes(model,before,d,component{1});
            after=Export_HeatDriveECC_TLConnectivity(model);
            assert(isequal(root_nets(after),expected),'Unexpected edits to compiled liquid nets.');
            assert(strcmp(get_param(pump,'power_spec'),run.pump_power_spec));
            assert(isequaln(run.commands,Read_HeatDriveECC_SMARoutedCommands(model, ...
                ref.two_cycle_program.existing_input_horizons_s)));
            run.edits=changed;
            tfile=fullfile(folder,'routed_tl_topology.json');write_json(tfile,after);
            run.topology=struct('path',tfile,'sha256',file_hash(tfile));
        end
        run.root_liquid_nets_match_registered_intervention=true;

        retained=ref.retained_public_targets(~strcmp({ref.retained_public_targets.block_path},d.retired));
        assert(numel(ref.retained_public_targets)-numel(retained)==4 && all([retained.source_time_s]==0));
        point=simscape.op.OperatingPoint;
        for q=retained(:).',point=set(point,q.path,simscape.op.Target(q.value,q.unit,q.priority));end
        assert(~hasPrivateData(point));
        run.unchanged_other_cold_target_count=numel(retained);
        assignin('base','cold_public_targets',point);
        if ~whole
            set_param(model,'LoadInitialState','off','SaveTime','off','SaveState','off','SaveFinalState','off', ...
            'SaveOperatingPoint','off','StartTime','0','StopTime',num(d.stop_s),'ReturnWorkspaceOutputs','on', ...
            'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
            save_system(model,target);run.model_path=target;run.model_sha256=file_hash(target);
        else
            run.retained_public_targets=retained;
            run.rate_limited=ref.rate_limited;
            assert(strcmp(get_param(model,'StartTime'),'0') && str2double(get_param(model,'StopTime'))==.5);
            for field={'LoadInitialState','SaveState','SaveFinalState','SaveOperatingPoint'}
                assert(strcmp(get_param(model,field{1}),'off'),'Never load or save a private state.');
            end
            assert(strcmp(get_param(model,'SimscapeOperatingPoint'),'cold_public_targets'));
            run.simulation_input_overrides={['StopTime=' num(stop)],'CaptureErrors=on'};
            if held
                run.simulation_input_overrides=[run.simulation_input_overrides ...
                    {'SaveFinalState=on','SaveOperatingPoint=on','FinalStateName=routed_pending_terminal'}];
            end
            if two
                [code,message]=system([readback_command(python,validator,cycle_file,cycle_digest) ' --preflight']);
                assert(code==0 && contains(message,'PREFLIGHT_C2_INPUTS_VERIFIED'),'%s',message);
                run.independent_entry_preflight_pass=true;
            end
        end
        registration=run;write_json(fullfile(folder,'preintegration_registry.json'),registration);
        if downstream
            p=fullfile(folder,'preintegration_registry.json');
            cmd=[readback_command(python,validator,cycle_file,cycle_digest) sprintf( ...
                ' --preflight-model "%s" --preflight-model-sha256 "%s"',p,file_hash(p))];
            [code,message]=system(cmd);
            marker='PREFLIGHT_HHEX_DOWNSTREAM_MODEL_VERIFIED';
            if bundle,marker='PREFLIGHT_HHEX_FINITE_BUNDLE_MODEL_VERIFIED';end
            assert(code==0 && contains(message,marker),'%s',message);
            run.independent_entry_preflight_pass=true;
        end
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
            .setModelParameter('CaptureErrors','on','StopTime',num(stop));
        if held
            input=input.setModelParameter('SaveFinalState','on','SaveOperatingPoint','on', ...
                'FinalStateName','routed_pending_terminal');
        end
        run.simulation_calls=1;fprintf('SCIENTIFIC_SEGMENT_START full_coupled_cold_routed_inventory=0..%.3f\n',stop);
        timer=tic;out=sim(input);run.sim_wall_s=toc(timer);
        if downstream
            timing=out.SimulationMetadata.TimingInfo;
            run.vendor_wall_s=struct('initialize',timing.InitializationElapsedWallTime, ...
                'execute',timing.ExecutionElapsedWallTime,'terminate',timing.TerminationElapsedWallTime);
        end
        run.solver_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        run.sim_error=out.ErrorMessage;
        run.physics_completed=strcmp(run.solver_event,'ReachedStopTime') && isempty(run.sim_error);
        if whole && run.physics_completed
            [run.packets,run.boundary,issues]=Capture_HeatDriveECC_SECyclePackets(out,model,s,run,after,thermal,folder);
            if isempty(issues) && numel(fieldnames(run.packets))~=4
                issues={'Missing full-cycle packets.'};
            end
        else
            [traces,issues]=capture(out,model,d,ref);
            if ~isempty(traces)
                p=fullfile(folder,'observation_packet.mat');
                packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
                save(p,'packet','-v7');
                run.packet=struct('path',p,'sha256',file_hash(p),'columns',numel(traces));
            end
        end
        run.capture_issues=issues;
        verify(protected,ref.protected_model_sha256);verify(ref.model_path,ref.model_sha256);
        verify(target,run.model_sha256);
        if downstream,verify(run.source_model.path,run.source_model.sha256);end
        if whole,verify(plan.component_library.path,plan.component_library.sha256);end
        run.collection_complete=run.physics_completed && isempty(issues);
        assert(run.collection_complete,'Incomplete native test or capture: %s (see capture_issues)',run.sim_error);
        clear observer
        if ~held,clear out cleanup_model cleanup_lib;end
    catch problem
        run.failure=getReport(problem,'extended','hyperlinks','off');
    end
    f=fullfile(folder,result_name);write_json(f,run);
    if held
        terminal=decide_terminal(out,folder,model_name(ref),run,f,python,validator,cycle_file,cycle_digest,downstream,bundle);
        clear out cleanup_model
        fprintf('FINAL_JSON=%s\n',jsonencode(terminal));
        assert(terminal.written,'HeatDriveECC:SMARoutedTerminalNotAdmitted','%s',terminal.reason);
        return
    end
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('file',f,'sha256',file_hash(f), ...
        'collection_complete',run.collection_complete,'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:SMARoutedPrefixIncomplete','%s',run.failure);
end

function [plan,e,s]=sealed_C1(repo,s,digest)
    assert(strcmp(s.schema,'ecc_sma_routed_inventory_C2_registration_v1') && ...
        isequal(s.window_s(:).',[0 20]) && s.native_step_s==.001 && ...
        s.memory_only_until_both_cycle_gates_pass && ~s.production_recovery_allowed && ~s.table4_eligible);
    plan=read_verified(fullfile(repo,s.C1_registration.path),s.C1_registration.sha256);
    e=read_verified(s.C1_execution.path,s.C1_execution.sha256);
    r=read_verified(s.C1_readback.path,s.C1_readback.sha256);
    assert(e.collection_complete && e.physics_completed && isequal(e.window_s(:).',[0 10]) && ...
        strcmp(e.registration_sha256,digest) && strcmp(e.cycle_registration_sha256,s.C1_registration.sha256) && ...
        ~e.full_state_imported_or_saved && strcmp(e.model_sha256,plan.model.sha256) && ...
        r.C1_scope_pass && r.original_diagnostic_capacity_conditions_met && ...
        r.prefix_reproducibility.bitwise_entire_prefix && all(cellfun(@(x)isequal(x,true),struct2cell(r.checks))) && ...
        strcmp(r.source.sha256,s.C1_execution.sha256) && strcmp(r.registration.sha256,s.C1_registration.sha256));
end

function r=decide_terminal(out,folder,model,run,execution,python,validator,registration,digest,downstream,bundle)
    r=struct('schema','ecc_sma_routed_C2_terminal_state_decision_v1','written',false, ...
        'execution_path',execution,'execution_sha256',file_hash(execution),'scope_pass',false, ...
        'restart_eligible',false,'production_recovery_allowed',false,'reason','');
    review=fullfile(folder,'independent_C2_readback.json');
    result_key='C2_scope_pass';basename='QUARANTINE_routed_C2_operating_point.mat';
    if downstream
        r.schema='ecc_sma_hhex_downstream_C1_terminal_decision_v1';
        review=fullfile(folder,'independent_downstream_C1_readback.json');
        result_key='C1_scope_pass';basename='QUARANTINE_HHEX_downstream_C1_operating_point.mat';
    end
    if bundle
        r.schema='ecc_sma_hhex_finite_bundle_cold_C1_terminal_decision_v1';
        review=fullfile(folder,'independent_finite_bundle_C1_readback.json');
        basename='QUARANTINE_HHEX_finite_bundle_C1_operating_point.mat';
    end
    stop=run.window_s(2);
    try
        verify(validator,run.independent_readback_source_sha256);
        cmd=[readback_command(python,validator,registration,digest) sprintf( ...
            ' --execution "%s" --execution-sha256 "%s" --output "%s"',execution,r.execution_sha256,review)];
        [status,message]=system(cmd);
        r.independent_readback_exit=status;
        r.independent_readback_message=message;
        if isfile(review)
            r.readback_path=review;r.readback_sha256=file_hash(review);
            proof=read_verified(review,r.readback_sha256);
            assert(strcmp(proof.source.sha256,r.execution_sha256) && strcmp(proof.registration.sha256,digest));
            r.scope_pass=proof.(result_key);
        end
        if status==0 && r.scope_pass
            assert(run.collection_complete && proof.candidate_may_be_quarantined_for_same_model_handoff_test && ...
                ~proof.restart_eligible && ~proof.production_recovery_allowed);
            if downstream
                assert(proof.C1_original_and_routed_mechanism_pass && proof.C1_capacity_pass && ...
                    numel(fieldnames(proof.C1_cycle_checks))==17 && proof.sample_count==10001);
            else
                assert(proof.both_original_and_routed_mechanism_pass && proof.exact_C1_prefix.bitwise_entire_prefix && ...
                    proof.exact_C1_prefix.channel_count==750 && proof.exact_C1_prefix.samples==10001 && ...
                    numel(proof.cycle_reviews)==2);
            end
            operating_point=out.get('routed_pending_terminal'); %#ok<NASGU>
            assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==stop);
            assert(isa(operating_point.loggedStates,'Simulink.SimulationData.Dataset'));
            states=Extract_HeatDriveECC_ObservedStates(operating_point.loggedStates,10,1);
            required={'ECC_Constitutive21_StateDelay','ECC_Constitutive21_SE_TempDelay', ...
                'ECC_Constitutive21_SMA_TempDelay','SMAPressurePI_Integrator'};
            widths=[210 21 21 1];
            for i=1:numel(required)
                key=required{i};
                find_row=states.states(cellfun(@(x)strcmp(x.block_path,[model '/' key]),states.states));
                assert(isscalar(find_row) && find_row{1}.channel_count==widths(i),'Missing terminal memory: %s',key);
                a=find_row{1}.values(end,:);assert(all(isfinite(a)));
                r.named_public_memory.(key)=struct('width',numel(a),'min',min(a),'max',max(a));
            end
            r.public_state_group_count=states.logged_state_group_count;
            if downstream,assert(r.public_state_group_count==73);end
            file=fullfile(folder,basename);assert(~isfile(file));
            metadata=struct('global_time_s',stop,'model_sha256',run.model_sha256, ...
                'cycle_registration_sha256',digest,'source_execution_sha256',r.execution_sha256, ...
                'independent_readback_sha256',r.readback_sha256,'candidate_not_restore_authority',true, ...
                'production_recovery_allowed',false); %#ok<NASGU>
            save(file,'operating_point','metadata','-v7.3');
            r.path=file;r.sha256=file_hash(file);r.snapshot_s=stop;r.written=true;
        elseif isfile(review)
            r.reason='Readback did not authorize an end-state file. See the separate gate report.';
        else
            r.reason='No independent verdict was emitted; held memory was not exported.';
        end
    catch err
        r.reason=getReport(err,'extended','hyperlinks','off');
    end
    r.decision_file=fullfile(folder,'terminal_state_decision.json');write_json(r.decision_file,r);
end

function [relocation,base,edit,s]=finite_bundle_entry(repo,r,folder)
    assert(strcmp(r.schema,'ecc_sma_hhex_finite_bundle_cold_C1_registration_v1') && ...
        ~r.production_recovery_allowed && ~r.table4_eligible && ...
        strcmpi(char(java.io.File(r.fresh_output_root).getCanonicalPath()),char(java.io.File(folder).getCanonicalPath())));
    s=read_verified(fullfile(repo,r.source_contract.path),r.source_contract.sha256);
    assert(strcmp(s.schema,'ecc_sma_hhex_finite_bundle_cold_C1_source_contract_v1') && ...
        isequal(s.one_native_cold_window_s(:).',[0 10]) && s.step_s==.001 && ...
        s.not_a_native_C1_launch_or_result && s.cold_state_only_from_original_public_recipe && ...
        ~s.may_import_complete_operating_point && ~s.may_use_prescribed_component_drives_in_closed_loop && ...
        s.hold_terminal_in_memory_until_independent_native_review && ~s.production_recovery_allowed && ~s.table4_eligible);
    relocation=read_verified(fullfile(repo,s.baseline_registration.path),s.baseline_registration.sha256);
    base=read_verified(s.baseline_execution.path,s.baseline_execution.sha256);
    proof=read_verified(s.baseline_readback.path,s.baseline_readback.sha256);
    component=read_verified(s.component_readback.path,s.component_readback.sha256);
    assert(base.physics_completed && base.collection_complete && ~base.complete_state_imported && ...
        strcmp(base.cycle_registration_sha256,s.baseline_registration.sha256) && ...
        strcmp(base.model_sha256,s.reference_model.sha256) && strcmpi(base.model_path,s.reference_model.path) && ...
        proof.C1_scope_pass && strcmp(proof.source.sha256,s.baseline_execution.sha256) && ...
        component.component_physics_pass && component.candidate_for_independent_cold_C1_design_review && ...
        ~component.closed_loop_mechanism_or_steady_evaluated);
    edit=s.only_allowed_physical_edit;
    assert(edit.preserve_units_of_both && endsWith(edit.block_path,'/SMAHotPipe') && ...
        component.geometry.hydraulic_diameter_m==edit.parameters.Dh && ...
        component.geometry.laminar_Nu==edit.parameters.Nu_lam && edit.parameters.Nu_lam==3.66);
    verify(s.reference_model.path,s.reference_model.sha256);
end

function m=apply_finite_bundle_mask(edit)
    p=edit.block_path;
    assert(strcmp(get_param(p,'SourceFile'),'foundation.thermal_liquid.elements.pipe') && ...
        strcmp(get_param(p,'Dh_unit'),'m') && strcmp(get_param(p,'Nu_lam_unit'),'1') && ...
        strcmp(get_param(p,'Dh'),'D_e') && strcmp(get_param(p,'Nu_lam'),'nuh'));
    names={'Dh','Nu_lam'};
    m=struct('block_path',p,'old',struct(),'new',struct(),'units',struct());
    for k=1:numel(names)
        n=names{k};
        m.old.(n)=get_param(p,n);m.units.(n)=get_param(p,[n '_unit']);
        set_param(p,n,num(edit.parameters.(n)));
        m.new.(n)=str2double(get_param(p,n));assert(m.new.(n)==edit.parameters.(n));
    end
end

function [parent,screen]=downstream_entry(repo,r,folder)
    assert(strcmp(r.schema,'ecc_sma_hhex_downstream_cold_C1_registration_v1') && ...
        isequal(r.window_s(:).',[0 10]) && r.native_step_s==.001 && r.cold_coordinates_unchanged && ...
        r.terminal_state_held_in_memory_until_audit && ~r.production_recovery_allowed && ~r.table4_eligible && ...
        strcmpi(char(java.io.File(r.fresh_output_root).getCanonicalPath()),char(java.io.File(folder).getCanonicalPath())));
    p=r.parent_C1_registration;
    parent=read_verified(fullfile(repo,p.repo_path),p.sha256);
    e=read_verified(r.parent_C1_execution.path,r.parent_C1_execution.sha256);
    a=read_verified(r.parent_C1_readback.path,r.parent_C1_readback.sha256);
    assert(e.collection_complete && e.physics_completed && ~e.full_state_imported_or_saved && ...
        strcmp(e.cycle_registration_sha256,p.sha256) && strcmp(e.model_sha256,parent.model.sha256) && ...
        a.C1_scope_pass && a.original_diagnostic_capacity_conditions_met && ...
        strcmp(a.source.sha256,r.parent_C1_execution.sha256));
    screen=read_verified(r.coupled_screen.path,r.coupled_screen.sha256);
    assert(strcmp(screen.schema,'ecc_sma_hhex_order_coupled_screen_v1') && ...
        ~screen.full_coupled_simulation_called && ~screen.failure_endpoint_tolerance_changed && ...
        screen.root_edit_contract.HHEX_A_B_probes_stay_on_actual_pipe_faces && ...
        screen.root_edit_contract.no_source_block_or_stock_recipe_changes && ~screen.production_recovery_allowed);
end

function expected=apply_screened_relocation(model,tl,edit,perform_edit)
    [old,vertices]=root_nets(tl);
    prior=canonical_nets(edit.previous_root_nets);next=canonical_nets(edit.target_root_nets);
    assert(numel(prior)==3 && numel(next)==3 && ...
        isequal(sort([prior{:}]),sort([next{:}])) && numel(unique([prior{:}]))==numel([prior{:}]));
    for i=1:numel(prior)
        hit=find(cellfun(@(n)isequal(n,prior{i}),old));
        assert(isscalar(hit),'The screened root terminals changed.');
        if perform_edit,detach(handles(vertices,prior{i}));end
        old(hit)=[];
    end
    if perform_edit
        for i=1:numel(next),reconnect(model,handles(vertices,next{i}));end
    end
    expected=canonical_nets([old;next]);
end

function n=model_name(ref),[~,n]=fileparts(ref.model_path);end

function cmd=readback_command(python,validator,registration,digest)
    assert(isfile(python) && isfile(validator) && isfile(registration));
    args={python,validator,registration,digest};
    assert(~any(cellfun(@(x)any(contains(x,{'"','%','!',newline,char(13)})),args)));
    cmd=sprintf('"%s" "%s" --registration "%s" --registration-sha256 "%s"',args{:});
end

function [prefix,tl]=sealed_prefix(plan,digest)
    assert(strcmp(plan.schema,'ecc_sma_routed_inventory_C1_registration_v1') && ...
        isequal(plan.window_s(:).',[0 10]) && strcmp(plan.design.sha256,digest) && ...
        ~plan.OP_import_or_export && ~plan.production_recovery_allowed && ~plan.table4_eligible);
    prefix=read_verified(plan.prefix_execution.path,plan.prefix_execution.sha256);
    r=read_verified(plan.prefix_readback.path,plan.prefix_readback.sha256);
    assert(prefix.collection_complete && prefix.physics_completed && isequal(prefix.window_s(:).',[0 .5]) && ...
        strcmp(prefix.registration_sha256,digest) && ~prefix.full_state_imported_or_saved && ...
        r.scope_pass && all(cellfun(@(x)isequal(x,true),struct2cell(r.checks))) && ...
        ~r.full_cycle_eligible && strcmp(r.source.sha256,plan.prefix_execution.sha256) && strcmp(r.design.sha256,digest));
    actual=char(java.io.File(prefix.model_path).getCanonicalPath());
    registered=char(java.io.File(plan.model.path).getCanonicalPath());
    assert(strcmp(prefix.model_sha256,plan.model.sha256) && strcmpi(actual,registered), ...
        'The registered specimen must resolve to the same sealed model file and SHA-256.');
    verify(prefix.model_path,prefix.model_sha256);
    source=fullfile(fileparts(plan.component_library.path),'+ecc_sma_routed','routed_inventory.ssc');
    verify(source,prefix.component_source_sha256);
    tl=read_verified(prefix.topology.path,prefix.topology.sha256);
end

function c=routed_inventory(c,d,edits)
    b=c.storage_blocks;if isstruct(b),b=num2cell(b);end
    b=b(:);
    keep=~cellfun(@(x)strcmp(x.block_path,d.retired),b);
    assert(nnz(~keep)==1 && numel(b)==95 && isequal(c.type_counts(:).',[46 1 2 46]));
    template=b{find(cellfun(@(x)strcmp(x.mask_type,'Endpoint Chamber'),b),1)};
    b=b(keep);
    if isstruct(edits),edits=num2cell(edits);end
    for i=1:numel(d.routes)
        entry=edits{i};
        assert(strcmp(entry.path,d.routes(i).block_path));
        r=template;r.block_path=entry.path;r.source_file='ecc_sma_routed.routed_inventory';
        r.actual_mask_type='Routed inventory diagnostic';r.reference_block='ecc_sma_routed_lib';
        r.mask_parameters=struct();
        for j=1:numel(entry.parameter_names)
            value=entry.parameter_values(j);
            r.mask_parameters.(entry.parameter_names{j})=struct('expression',num(value), ...
                'value',value,'unit',entry.parameter_units{j});
        end
        b{end+1}=r; %#ok<AGROW>
    end
    c.storage_blocks=b;c.storage_paths=sort(cellfun(@(r)r.block_path,b,'UniformOutput',false));
    c.routed_stock_paths={d.routes.block_path};
    c.endpoint_chamber_paths=[c.endpoint_chamber_paths(:);c.routed_stock_paths(:)];
    c.endpoint_buffer_paths=setdiff(c.endpoint_buffer_paths,{d.retired});
    c.type_counts=[46 0 4 46];
    c.storage_formulation='endpoint_inventory_distributed_SMA_routed_stocks';
    assert(isempty(c.endpoint_buffer_paths) && numel(c.storage_paths)==96);
end

function [expected,receipt]=apply_routes(model,before,d,src)
    [expected,verts]=root_nets(before);
    scratch='ecc_routed_port_map';assert(~bdIsLoaded(scratch));new_system(scratch);
    clean=onCleanup(@() close_system(scratch,0));
    key=[d.retired ':A'];index=find(cellfun(@(x)ismember(key,x),expected));assert(isscalar(index));
    orig=expected{index};assert(any(strcmp([model '/SMA Pressure Source (TL):B'],orig)));
    detach(handles(verts,orig));expected{index}=setdiff(orig,{key});
    reconnect(model,handles(verts,expected{index}));
    H=Map_HeatDriveECC_PhysicalPortHandles(d.retired,scratch,'foundation.thermal.thermal');
    assert(isscalar(H) && strcmp(H{1}.name,'H') && get_param(H{1}.handle,'Line')<0);
    delete_block(d.retired);
    receipt=cell(1,numel(d.routes));
    fields={'nominal_volume','port_area','compliance','p_reference','cold_temperature','cold_mass','cold_energy', ...
        'auxiliary_reference_temperature','auxiliary_capacity','frozen_preload_datum'};
    units={'m^3','m^2','m^3/Pa','Pa','K','kg','J','K','J/K','J'};
    for i=1:numel(d.routes)
        r=d.routes(i);at=find(cellfun(@(x)ismember(r.valve_port,x),expected));
        assert(isscalar(at) && isequal(sort(r.root_peers(:)),expected{at}(:)));
        peers=setdiff(expected{at},{r.valve_port});
        assert(numel(peers)>=2 && getSimulinkBlockHandle(r.block_path)<0);
        detach(handles(verts,expected{at}));
        add_block(src,r.block_path);
        values=[r.nominal_volume_m3 r.area_m2 r.compliance_m3_Pa r.p0_Pa r.T0_K r.mass0_kg r.E0_J ...
            r.auxiliary_T_reference_K r.auxiliary_capacity_J_K r.frozen_preload_datum_J];
        for k=1:numel(fields),set_param(r.block_path,fields{k},num(values(k)),[fields{k} '_unit'],units{k});end
        ports=Map_HeatDriveECC_PhysicalPortHandles(r.block_path,scratch);
        a=ports{find(cellfun(@(x)strcmp(x.name,'A'),ports),1)}.handle;
        b=ports{find(cellfun(@(x)strcmp(x.name,'B'),ports),1)}.handle;
        reconnect(model,[handles(verts,peers) a]);reconnect(model,[handles(verts,{r.valve_port}) b]);
        expected{at}=sort([peers(:);{[r.block_path ':A']}]).';
        expected{end+1}=sort({r.valve_port,[r.block_path ':B']}); %#ok<AGROW>
        receipt{i}=struct('path',r.block_path,'retained_HX_side',{peers},'valve_side',r.valve_port, ...
            'parameter_names',{fields},'parameter_units',{units},'parameter_values',values);
    end
    expected=canonical_nets(expected);
end

function [nets,verts]=root_nets(top)
    verts=top.vertices;if isstruct(verts),verts=num2cell(verts);end
    e=top.edges;if isstruct(e),e=num2cell(e);end
    e=e(cellfun(@(x)strcmp(x.kind,'physical_wire_net'),e));
    map=conncomp(graph(cellfun(@(x)x.a,e),cellfun(@(x)x.b,e),[],numel(verts)));
    root=find(cellfun(@(x)count(x.block_path,'/')==1,verts));
    nets=cellfun(@(id)sort(cellfun(@(r)r.key,verts(root(map(root)==id)), ...
        'UniformOutput',false)).',num2cell(unique(map(root))),'UniformOutput',false);
    nets=canonical_nets(nets(cellfun(@numel,nets)>1));
end

function a=canonical_nets(a)
    a=cellfun(@(g)sort(g(:)).',a(:),'UniformOutput',false);
    [~,idx]=sort(cellfun(@(g)strjoin(g,'|'),a,'UniformOutput',false));a=a(idx);
end

function h=handles(vertices,keys)
    names=cellfun(@(p)p.key,vertices,'UniformOutput',false);
    [found,idx]=ismember(keys,names);assert(all(found));
    h=cellfun(@(x)x.handle,vertices(idx));h=h(:).';
end

function detach(h)
    for k=1:numel(h)
        l=get_param(h(k),'Line');if l<0,continue;end
        p=get_param(l,'LineParent');while p>0,l=p;p=get_param(l,'LineParent');end
        delete_line(l);
    end
    assert(all(arrayfun(@(x)get_param(x,'Line')<0,h)));
end

function reconnect(model,h)
    for k=2:numel(h),add_line(model,h(1),h(k),'autorouting','on');end
end

function [traces,issues]=capture(out,model,d,ref)
    traces={};issues={};
    if ~ismember('simlog',out.who),issues={'No native log after solver exit.'};return;end
    specs={};route_fields={'p_I','T_I','rho_I','u_I','volume','wall_offset','stored_mass','stored_energy', ...
        'fluid_energy','wall_load_energy','auxiliary_energy','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'};
    for r=d.routes(:).',specs(end+1,:)={r.block_path,route_fields};end %#ok<AGROW>
    old=ref.control_volumes.endpoint_chamber_paths;
    for k=1:numel(old)
        if contains(old{k},'SMA_Pump'),specs(end+1,:)={old{k},{'p_I','T_I','stored_mass','stored_energy'}};end %#ok<AGROW>
    end
    for r=ref.control_volumes.hex_channel_records(:).'
        specs(end+1,:)={r.block_path,{'T_I','mdot_A','Phi_A','Phi_B','Q_H'}}; %#ok<AGROW>
    end
    specs(end+1,:)={[model '/SMA Pressure Source (TL)'],{'q_A','power','Phi_A','Phi_B'}};
    specs(end+1,:)={[model '/SE_CompliantSharedPiston'],{'x','v','p_A','p_B','work_A','work_B'}};
    for k=1:size(specs,1)
        p=specs{k,1};
        try
            node=simscape.logging.findNode(out.simlog,p);assert(~isempty(node),'Missing native block.');
        catch problem
            issues{end+1}=sprintf('%s: %s',p,problem.message); %#ok<AGROW>
            continue
        end
        for leaf=specs{k,2}
            try
                [t,y,u]=Read_HeatDriveECC_NativeSeries(node.child(leaf{1}));
                traces{end+1}=row(p,leaf{1},t,y,u); %#ok<AGROW>
            catch problem
                issues{end+1}=sprintf('%s/%s: %s',p,leaf{1},problem.message); %#ok<AGROW>
            end
        end
    end
    names={'ECC_constitutive21_output','cv_PI_sma_state','pump_pressure_sma_port_a_MPa', ...
        'pump_pressure_sma_port_b_MPa','mass_flow_sma_stage1_route_kgps','mass_flow_sma_stage3_route_kgps', ...
        'shex_source_heat_flow_W','Qdot_cold_sink_mass_to_hx_pipe_W'};
    for n=names
        try
            x=out.get(n{1});
            if isa(x,'timeseries'),t=x.Time;y=x.Data;else,t=x.time;y=x.signals.values;end
            y=squeeze(double(y));if isvector(y),y=y(:);elseif size(y,1)~=numel(t),y=y.';end
            traces{end+1}=row(model,n{1},t,y,'model-signal'); %#ok<AGROW>
        catch problem
            issues{end+1}=sprintf('%s: %s',n{1},problem.message); %#ok<AGROW>
        end
    end
end

function r=row(p,n,t,y,u)
    assert(~isempty(t) && size(y,1)==numel(t) && all(isfinite(t(:))) && ...
        all(diff(t(:))>=0) && all(isfinite(y),'all'),'Invalid named observation.');
    r=struct('block_path',p,'state_name',n,'time_s',t(:),'values',y,'unit',u,'channel_count',size(y,2));
end

function library(p,d),verify(p,d);addpath(fileparts(p));load_system(p);end
function r=read_verified(p,d),verify(p,d);r=jsondecode(fileread(p));end
function verify(p,d),assert(strcmp(file_hash(p),d),'Changed input: %s',p);end
function s=num(x),s=num2str(x,'%.17g');end
function restore(p,n),cd(p);path(n);end
function h=file_hash(p)
    f=fopen(p,'rb');assert(f>=0);c=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);c=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));
end
