function run=Run_HeatDriveECC_SMARoutedColdProbe(repo,design_file,digest,folder,cycle_file,cycle_digest,python)
% Fresh cold solve; C2 keeps its terminal state in memory until the readback.
    assert(~isfolder(folder),'Require a new isolated output root.');
    assert(any(nargin==[4 6 7]));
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
    whole=nargin>=6;two=nargin==7;stop=d.stop_s;result_name='routed_prefix_execution.json';out=[];
    if whole
        stop=10;result_name='routed_cycle_execution.json';
        run.schema='ecc_sma_routed_inventory_cold_C1_execution_v1';
        run.window_s=[0 stop];run.cycle_registration_sha256=cycle_digest;
        run.collector_sha256=file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m'));
    end
    if two
        stop=20;result_name='routed_double_cycle_execution.json';
        run.schema='ecc_sma_routed_inventory_cold_C2_execution_v1';run.window_s=[0 stop];
        run=rmfield(run,'full_state_imported_or_saved');
        run.complete_state_imported=false;run.terminal_state_held_in_memory_until_audit=true;
        validator=fullfile(v,'Review_HeatDriveECC_SMARoutedCycle.py');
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
        else
            target=fullfile(folder,[model '.slx']);copyfile(ref.model_path,target);
        end
        load_inputs(v,s,ref,target,folder);
        if two,addpath(fileparts(target),'-begin');end
        load_system(target);cleanup_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(target).getCanonicalPath())));
        run.numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        assert(isequaln(run.numerics.after,ref.execution_numerics));
        run.commands=check_commands(model,ref.two_cycle_program.existing_input_horizons_s);
        run.material_law_changed=false;run.control_program_changed=false;
        pump=[model '/SMA Pressure Source (TL)'];
        run.pump_power_spec=get_param(pump,'power_spec');
        if whole
            assert(isequaln(run.commands,prefix.commands) && strcmp(run.pump_power_spec,prefix.pump_power_spec));
            if two,assert(isequaln(run.commands,c1.commands));end
            assert(isequal(root_nets(after),root_nets(Export_HeatDriveECC_TLConnectivity(model))));
            thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
            tfile=fullfile(folder,'routed_thermal_topology.json');write_json(tfile,thermal);
            run.thermal_topology=struct('path',tfile,'sha256',file_hash(tfile));
            run.control_volumes=routed_inventory(ref.control_volumes,d,prefix.edits);
            run.same_sealed_cold_model_without_rebuild=true;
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
            assert(isequaln(run.commands,check_commands(model,ref.two_cycle_program.existing_input_horizons_s)));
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
            if two
                run.simulation_input_overrides=[run.simulation_input_overrides ...
                    {'SaveFinalState=on','SaveOperatingPoint=on','FinalStateName=routed_pending_terminal'}];
                [code,message]=system([readback_command(python,validator,cycle_file,cycle_digest) ' --preflight']);
                assert(code==0 && contains(message,'PREFLIGHT_C2_INPUTS_VERIFIED'),'%s',message);
                run.independent_entry_preflight_pass=true;
            end
        end
        registration=run;write_json(fullfile(folder,'preintegration_registry.json'),registration);
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
            .setModelParameter('CaptureErrors','on','StopTime',num(stop));
        if two
            input=input.setModelParameter('SaveFinalState','on','SaveOperatingPoint','on', ...
                'FinalStateName','routed_pending_terminal');
        end
        run.simulation_calls=1;fprintf('SCIENTIFIC_SEGMENT_START full_coupled_cold_routed_inventory=0..%.3f\n',stop);
        timer=tic;out=sim(input);run.sim_wall_s=toc(timer);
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
        if whole,verify(plan.component_library.path,plan.component_library.sha256);end
        run.collection_complete=run.physics_completed && isempty(issues);
        assert(run.collection_complete,'Incomplete native test or capture: %s (see capture_issues)',run.sim_error);
        clear observer
        if ~two,clear out cleanup_model cleanup_lib;end
    catch problem
        run.failure=getReport(problem,'extended','hyperlinks','off');
    end
    f=fullfile(folder,result_name);write_json(f,run);
    if two
        terminal=decide_terminal(out,folder,model_name(ref),run,f,python,validator,cycle_file,cycle_digest);
        clear out cleanup_model
        fprintf('FINAL_JSON=%s\n',jsonencode(terminal));
        assert(terminal.written,'HeatDriveECC:SMARoutedC2NotAdmitted','%s',terminal.reason);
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

function r=decide_terminal(out,folder,model,run,execution,python,validator,registration,digest)
    r=struct('schema','ecc_sma_routed_C2_terminal_state_decision_v1','written',false, ...
        'execution_path',execution,'execution_sha256',file_hash(execution),'scope_pass',false, ...
        'restart_eligible',false,'production_recovery_allowed',false,'reason','');
    review=fullfile(folder,'independent_C2_readback.json');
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
            r.scope_pass=proof.C2_scope_pass;
        end
        if status==0 && r.scope_pass
            assert(run.collection_complete && proof.candidate_may_be_quarantined_for_same_model_handoff_test && ...
                proof.both_original_and_routed_mechanism_pass && proof.exact_C1_prefix.bitwise_entire_prefix && ...
                proof.exact_C1_prefix.channel_count==750 && proof.exact_C1_prefix.samples==10001 && ...
                numel(proof.cycle_reviews)==2 && ~proof.restart_eligible && ~proof.production_recovery_allowed);
            operating_point=out.get('routed_pending_terminal'); %#ok<NASGU>
            assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==20);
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
            file=fullfile(folder,'QUARANTINE_routed_C2_operating_point.mat');assert(~isfile(file));
            metadata=struct('global_time_s',20,'model_sha256',run.model_sha256, ...
                'cycle_registration_sha256',digest,'source_execution_sha256',r.execution_sha256, ...
                'independent_readback_sha256',r.readback_sha256,'candidate_not_restore_authority',true, ...
                'production_recovery_allowed',false); %#ok<NASGU>
            save(file,'operating_point','metadata','-v7.3');
            r.path=file;r.sha256=file_hash(file);r.snapshot_s=20;r.written=true;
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

function load_inputs(v,s,ref,model_path,folder)
    plan=read_verified(s.blow_plan_path,s.blow_plan_sha256);
    prior=read_verified(s.r8_execution_path,s.r8_execution_sha256);
    for r=plan.original_sources(:).',verify(r.path,r.sha256);end
    for r=plan.component_dependencies(:).'
        verify(r.path,r.sha256);library(r.library_path,r.library_sha256);
    end
    pkg=fullfile(v,'simscape_SE_compliant_piston','+ecc_se_compliance');
    verify(fullfile(pkg,'interlocked_drive.ssc'),prior.valve_interlock_sha256);
    verify(fullfile(pkg,'compliant_piston.ssc'),prior.piston_sha256);
    library(prior.component_library_path,prior.component_library_sha256);
    lib=ref.rate_limited.library_path;
    verify(fullfile(fileparts(lib),'+ecc_se_rate','damped_piston.ssc'),ref.rate_limited.source_sha256);
    library(lib,ref.rate_limited.library_sha256);
    verify(plan.workspace_path,plan.workspace_sha256);raw=load(plan.workspace_path);
    for name=fieldnames(raw).'
        x=raw.(name{1});
        assert(~isa(x,'Simulink.op.ModelOperatingPoint') && ~isa(x,'Simulink.SimulationOutput'));
        if isa(x,'simscape.op.OperatingPoint'),assert(~hasPrivateData(x));end
        assignin('base',name{1},x);
    end
    opts=fullfile(plan.source_root,'CV_options.mat');verify(opts,plan.source_options_sha256);
    raw=load(opts,'options');options=raw.options;options.model_path=model_path;
    options.outputs_dir=folder;options.report_path=fullfile(options.outputs_dir,'diagnostic_report.txt');
    assignin('base','EIGHTH_ROUND_OPTIONS',options);
    r=read_verified(s.matched_precharge_path,s.matched_precharge_sha256);
    t=(0:10000)'*.001;u=zeros(numel(t),7);
    assert(isequal([r.velocity_programs.start_s],[3.5 8.5]));
    for k=1:2
        p=r.velocity_programs(k);x=t-p.start_s;
        u(:,1)=u(:,1)+interp1(p.knot_local_time_s(:),p.requested_signed_velocity_m_s(:),x,'linear',0.);
        f=max(0.,min(1.,min(x/r.two_openings_s(1),(1.5-x)/r.two_openings_s(2))));
        u(:,3*k-1:3*k+1)=repmat(f,1,3);
    end
    assert(all(u(1,:)==0) && all(u(end,:)==0));
    names=[{'SE_compliant_requested_velocity'},arrayfun(@(k)sprintf('SE_PhaseSynchronousValve_%d',k),1:6,'UniformOutput',false)];
    for k=1:numel(names),assignin('base',names{k},timeseries([u(:,k);u(2:end,k)],(0:20000)'*.001));end
end

function cmds=check_commands(model,horizons)
    b=find_system(model,'LookUnderMasks','all','FollowLinks','on','BlockType','FromWorkspace');
    names=unique(cellfun(@(k)get_param(k,'VariableName'),b,'UniformOutput',false));
    assert(isequal(sort(names(:)),sort(fieldnames(horizons))));
    cmds=struct();
    for k=1:numel(names)
        n=names{k};x=evalin('base',n);assert(isa(x,'timeseries'));
        assert(isequal([x.Time(1) x.Time(end)],horizons.(n)(:).'));
        d=java.security.MessageDigest.getInstance('SHA-256');
        d.update(typecast(double(x.Time(:)),'uint8'));d.update(typecast(double(x.Data(:)),'uint8'));
        cmds.(n)=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
    end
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
