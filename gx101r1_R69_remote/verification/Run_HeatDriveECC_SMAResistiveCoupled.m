function r=Run_HeatDriveECC_SMAResistiveCoupled(repo,input,digest,python)
% Cold coupled run without importing private state or replaying wall heat.
    b=read_verified(input,digest);root=fileparts(input);v=fullfile(repo,'verification');
    assert(~isfile(fullfile(root,'execution.json')) && strcmp(version('-release'),'2025b'));
    addpath(repo,v);cd(root);
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    r=struct('schema','ecc_sma_resistive_coupled_cold_C1_execution_v1','input_sha256',digest, ...
        'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'collector_sha256',file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m')), ...
        'pid',feature('getpid'),'window_s',[0 10],'simulation_calls',0,'collection_complete',false, ...
        'physics_completed',false,'complete_state_imported_or_saved',false, ...
        'restart_eligible',false,'table4_eligible',false,'failure','');
    two=isfield(b,'C2_registration');stop=10;out=[];
    if two
        stop=20;r.schema='ecc_sma_resistive_coupled_cold_C2_execution_v1';
        r.window_s=[0 stop];r.terminal_memory_disposition='hold_until_independent_two_cycle_audit';
    end
    try
        assert(strcmp(b.schema,'ecc_sma_resistive_coupled_cold_C1_inputs_v1'));
        for item=[b.source_model;b.installed(:)].',verify(item.path,item.sha256);end
        src=read_verified(b.source_execution.path,b.source_execution.sha256);
        assert(src.collection_complete && src.physics_completed && ~src.complete_state_imported_or_saved && ...
            src.simulation_calls==1 && strcmp(src.model.sha256,b.source_model.sha256));
        if two
            reg=read_verified(b.C2_registration.path,b.C2_registration.sha256);
            prior=read_verified(b.admitted_C1_execution.path,b.admitted_C1_execution.sha256);
            assert(strcmp(reg.schema,'ecc_sma_resistive_coupled_cold_C2_registration_v1') && ...
                isequal(reg.absolute_ticks(:).',[0 20000]) && reg.step_s==.001 && ...
                reg.single_native_simulation && reg.hold_end_state_in_memory && ...
                strcmp(prior.model.sha256,b.staged_model.sha256) && ...
                isequal(prior.window_s(:).',[0 10]) && prior.physics_completed && ...
                isequaln(prior.commands,src.commands) && ~prior.complete_state_imported_or_saved);
            r.C2_registration_sha256=b.C2_registration.sha256;
            r.admitted_C1_execution_sha256=b.admitted_C1_execution.sha256;
            verify(b.C2_reviewer.path,b.C2_reviewer.sha256);r.C2_reviewer_sha256=b.C2_reviewer.sha256;
        end
        ref=read_verified(b.reference.path,b.reference.sha256);
        s=read_verified(b.program.path,b.program.sha256);
        gen=Simulink.fileGenControl('getConfig');
        clean_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen)); %#ok<NASGU>
        Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
            'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
        [~,model]=fileparts(b.source_model.path);assert(~bdIsLoaded(model));
        target=fullfile(root,[model '.slx']);assert(~isfile(target));
        r.reused_unintegrated_model=isfield(b,'staged_model');
        template=b.source_model;
        if r.reused_unintegrated_model,template=b.staged_model;end
        verify(template.path,template.sha256);copyfile(template.path,target);verify(target,template.sha256);
        library=b.routed_library;
        verify(library.path,library.sha256);addpath(fileparts(library.path));load_system(library.path);
        Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,target,root);
        if r.reused_unintegrated_model
            assert(strcmp(b.staged_source.sha256,b.chamber_source.sha256));
            verify(b.staged_source.path,b.staged_source.sha256);
            lib=b.staged_library;verify(lib.path,lib.sha256);
            addpath(fileparts(lib.path),'-begin');load_system(lib.path);
        else
            component=build_stock(b.chamber_source,root);
        end
        load_system(target);clean_model=onCleanup(@() close_system(model,0)); %#ok<NASGU>
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(target).getCanonicalPath())));
        r.numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        % The recorded empty cell and empty vector both round-trip to JSON [].
        assert(isequaln(record_form(r.numerics),src.numerics) && isempty(r.numerics.changed_parameters));
        assert(strcmp(get_param(model,'StartTime'),'0') && ...
            strcmp(get_param(model,'SimscapeOperatingPoint'),'cold_public_targets'));
        for key={'LoadInitialState','SaveState','SaveFinalState','SaveOperatingPoint'}
            assert(strcmp(get_param(model,key{1}),'off'), 'Do not import or persist a private state.');
        end
        r.pump_power_spec=get_param([model '/SMA Pressure Source (TL)'],'power_spec');
        assert(strcmp(r.pump_power_spec,src.pump_power_spec));
        if ~r.reused_unintegrated_model,revise_connectors(model,b,component);end
        r.commands=Read_HeatDriveECC_SMARoutedCommands(model,ref.two_cycle_program.existing_input_horizons_s);
        assert(isequaln(record_form(r.commands),src.commands),'Original commands or bindings changed.');
        t=Export_HeatDriveECC_TLConnectivity(model);
        h=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
        r.topology=write_record(fullfile(root,'liquid_topology.json'),t);
        r.thermal_topology=write_record(fullfile(root,'thermal_topology.json'),h);
        if ~r.reused_unintegrated_model,save_system(model,target);end
        r.model=artifact(target);
        r.control_volumes=stock_registry(src.control_volumes,b);
        r.retained_public_targets=src.retained_public_targets;r.rate_limited=src.rate_limited;
        point=simscape.op.OperatingPoint;
        assert(numel(r.retained_public_targets)==162 && all([r.retained_public_targets.source_time_s]==0));
        for q=r.retained_public_targets(:).'
            point=set(point,q.path,simscape.op.Target(q.value,q.unit,q.priority));
        end
        assert(~hasPrivateData(point));assignin('base','cold_public_targets',point);
        taps=b.taps;if isstruct(taps),taps=num2cell(taps);end
        names=cellfun(@(q)q.signal,taps(:),'UniformOutput',false);
        s.workspace_signals=[s.workspace_signals(:);{b.return_observation};names];
        m=write_record(fullfile(root,'preintegration_registry.json'),r);
        args={python,fullfile(v,[mfilename '.py']),input,digest,m.path,m.sha256};
        assert(~any(cellfun(@(x)any(contains(x,{'"','%','!',newline,char(13)})),args)));
        [status,message]=system(sprintf('"%s" "%s" --preflight "%s" "%s" "%s" "%s"',args{:}));
        assert(status==0 && contains(message,'COUPLED_RESISTIVE_PREFLIGHT_PASSED'),'%s',message);
        r.independent_preflight_pass=true;
        HeatDriveECC_ObserverContext('register',model,fullfile(root,'solver_time.json'));
        obs=onCleanup(@() HeatDriveECC_ObserverContext('clear',model)); %#ok<NASGU>
        in=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
            .setModelParameter('StopTime',scalar(stop),'CaptureErrors','on');
        writer=@save_trace_packet;
        if two
            in=in.setModelParameter('SaveFinalState','on','SaveOperatingPoint','on', ...
                'FinalStateName','pending_resistive_C2_terminal');
            writer=@(p,traces,name) archive_C2_packet(p,traces,name,prior);
        end
        r.simulation_calls=1;
        fprintf('SCIENTIFIC_SEGMENT_START coupled_resistive_cold=0..%d s\n',stop);
        timer=tic;out=sim(in);r.sim_wall_s=toc(timer);
        if two
            timing=out.SimulationMetadata.TimingInfo;
            r.vendor_wall_s=struct('initialize',timing.InitializationElapsedWallTime, ...
                'execute',timing.ExecutionElapsedWallTime,'terminate',timing.TerminationElapsedWallTime);
        end
        r.solver_event=out.SimulationMetadata.ExecutionInfo.StopEvent;r.sim_error=out.ErrorMessage;
        r.physics_completed=strcmp(r.solver_event,'ReachedStopTime') && isempty(r.sim_error);
        if ismember('simlog',out.who)
            [r.packets,r.boundary,r.capture_issues]=Capture_HeatDriveECC_SECyclePackets(out,model,s,r,t,h,root,writer);
            r.fitting_packet=capture_fitting_fluxes(out.simlog,b,root,writer);
            r.storage_tags=read_storage_tags(out.simlog,b.chambers);
        end
        r.collection_complete=r.physics_completed && isfield(r,'packets') && ...
            numel(fieldnames(r.packets))==4 && isfield(r,'fitting_packet') && isempty(r.capture_issues);
        verify(target,r.model.sha256);verify(b.source_model.path,b.source_model.sha256);
        assert(r.collection_complete,'Incomplete coupled simulation or collection.');
    catch problem
        r.failure=getReport(problem,'extended','hyperlinks','off');
    end
    item=write_record(fullfile(root,'execution.json'),r);
    if two,item.terminal=decide_C2(out,r,item,b,root,python,input,digest);end
    fprintf('FINAL_JSON=%s\n',jsonencode(item));
    assert(r.collection_complete && isempty(r.failure),'HeatDriveECC:ResistiveCoupledIncomplete','%s',r.failure);
end

function r=decide_C2(out,e,execution,b,root,python,input,digest)
    r=struct('schema','ecc_sma_resistive_coupled_C2_terminal_v1','written',false,'scope_pass',false, ...
        'registration_sha256',b.C2_registration.sha256,'execution_sha256',execution.sha256, ...
        'restart_eligible',false,'production_recovery_allowed',false,'reason','');
    try
        if ~e.collection_complete,error('HeatDriveECC:C2NotComplete','No complete new two-cycle trajectory.');end
        verify(b.C2_reviewer.path,b.C2_reviewer.sha256);
        args={python,b.C2_reviewer.path,input,digest,execution.path,execution.sha256};
        assert(~any(cellfun(@(x)any(contains(x,{'"','%','!',newline,char(13)})),args)));
        [r.audit_exit,msg]=system(sprintf('"%s" "%s" --audit "%s" "%s" "%s" "%s"',args{:}));
        r.audit_output=msg;
        path=fullfile(root,'independent_C2_readback.json');
        if isfile(path)
            r.readback=artifact(path);p=read_verified(path,r.readback.sha256);
            assert(strcmp(p.schema,'ecc_sma_resistive_coupled_C2_readback_v1') && ...
                strcmp(p.source.sha256,execution.sha256) && strcmp(p.registration.sha256,r.registration_sha256));
            r.scope_pass=p.scope_pass;
        end
        if r.audit_exit~=0 || ~r.scope_pass
            error('HeatDriveECC:C2Rejected','Readback did not authorize a terminal state.');
        end
        assert(p.candidate_may_be_quarantined_for_same_model_handoff_test && ...
            ~p.restart_eligible && ~p.production_recovery_allowed && p.C1_prefix.bitwise_pass && ...
            p.C2_original_mechanism_pass && p.C2_original_capacity_pass && ...
            p.C2_signed_HHEX_and_sink_pass && p.C2_resistive_checks_pass);
        operating_point=out.get('pending_resistive_C2_terminal'); %#ok<NASGU>
        assert(isa(operating_point,'Simulink.op.ModelOperatingPoint') && operating_point.snapshotTime==20 && ...
            isa(operating_point.loggedStates,'Simulink.SimulationData.Dataset'));
        states=Extract_HeatDriveECC_ObservedStates(operating_point.loggedStates,10,1);
        [~,model]=fileparts(e.model.path);
        names={'ECC_Constitutive21_StateDelay','ECC_Constitutive21_SE_TempDelay', ...
               'ECC_Constitutive21_SMA_TempDelay','SMAPressurePI_Integrator'};
        width=[210 21 21 1];
        for k=1:numel(names)
            q=states.states(cellfun(@(x)strcmp(x.block_path,[model '/' names{k}]),states.states));
            assert(isscalar(q) && q{1}.channel_count==width(k),'Incomplete terminal memory: %s',names{k});
            a=q{1}.values(end,:);assert(all(isfinite(a)));
            r.named_public_memory.(names{k})=struct('width',numel(a),'min',min(a),'max',max(a));
        end
        r.public_state_group_count=states.logged_state_group_count;
        file=fullfile(root,'QUARANTINE_SMA_resistive_C2_operating_point.mat');assert(~isfile(file));
        metadata=struct('global_time_s',20,'model_sha256',e.model.sha256, ...
            'cycle_registration_sha256',r.registration_sha256,'source_execution_sha256',execution.sha256, ...
            'independent_readback_sha256',r.readback.sha256,'candidate_not_restore_authority',true, ...
            'production_recovery_allowed',false); %#ok<NASGU>
        save(file,'operating_point','metadata','-v7.3');
        r.operating_point=artifact(file);r.snapshot_s=20;r.written=true;
    catch err
        r.reason=getReport(err,'extended','hyperlinks','off');
    end
    r=write_record(fullfile(root,'terminal_state_decision.json'),r);
end

function component=build_stock(source,root)
    assert(strcmp(source.package,'ecc_inventory'));
    verify(source.path,source.sha256);
    build=fullfile(root,'build');pkg=fullfile(build,['+' source.package]);mkdir(pkg);
    target=fullfile(pkg,'conservative_chamber.ssc');copyfile(source.path,target);verify(target,source.sha256);
    path_guard=onCleanup(@() cd(root));
    addpath(build,'-begin');cd(build);ssc_build(source.package);
    lib='ecc_inventory_lib';load_system(fullfile(build,[lib '.slx']));
    matches=find_system(lib,'SearchDepth',1,'BlockType','SimscapeBlock', ...
        'SourceFile','ecc_inventory.conservative_chamber');
    assert(isscalar(matches));component=matches{1};
    clear path_guard
end

function revise_connectors(model,b,stock)
    before=Export_HeatDriveECC_TLConnectivity(model);
    handles=port_mapping(before);
    for row=b.previous_root_nets(:).'
        for port=ports(handles,row.ports)
            line=get_param(port,'Line');
            if line<0,continue;end
            parent=get_param(line,'LineParent');
            while parent>0,line=parent;parent=get_param(line,'LineParent');end
            delete_line(line);
        end
    end
    for q=b.chambers(:).'
        assert(strcmp(get_param(q.path,'SourceFile'),'ecc_inventory_endpoint.conservative_chamber'));
        assert(all(arrayfun(@(x)get_param(x,'Line')<0,ports(handles,{[q.path ':A'],[q.path ':B']}))));
        pos=get_param(q.path,'Position');delete_block(q.path);
        add_block(stock,q.path,'Position',pos);
        for name=fieldnames(q.mask).'
            k=name{1};x=q.mask.(k);
            set_param(q.path,k,x.expression,[k '_unit'],x.unit);
        end
        for x=q.cold_PT(:).'
            k=x.state_name;
            set_param(q.path,k,scalar(x.value),[k '_unit'],x.unit,[k '_specify'],'on',[k '_priority'],x.priority);
        end
    end
    lib='SimscapeFluids_lib/Thermal Liquid/Pipes & Fittings';load_system('SimscapeFluids_lib');
    loss=find_system(lib,'SearchDepth',1,'RegExp','on','Name','^Local Resistance');assert(isscalar(loss));
    for k=1:numel(b.fittings)
        row=b.fittings(k);pos=get_param(row.branch,'Position')+[80 0 80 0];
        add_block(loss{1},row.path,'Position',pos,'loss_coeff_AB','0.5','loss_coeff_BA','0.5', ...
            'flow_area',scalar(b.geometry.area_m2),'flow_area_unit','m^2','Re_c','150');
        assert(strcmp(get_param(row.path,'SourceFile'),'fluids.thermal_liquid.pipes_fittings.local_resistance'));
    end
    base=[model '/Diagnostic_sma_Pressure_a'];
    for k=1:numel(b.probes)
        row=b.probes(k);pos=[220*k 1510 220*k+70 1550];
        add_block([base 'Sensor'],row.sensor_path,'Position',pos);
        add_block([base 'PS'],row.converter_path,'Position',pos+[0 90 0 90]);
        add_block([model '/ToWorkspace_Diagnostic_sma_Pressure_a'],row.sink_path, ...
            'Position',pos+[0 180 0 180],'VariableName',row.signal);
        x=get_param(row.sensor_path,'PortHandles');y=get_param(row.converter_path,'PortHandles');
        z=get_param(row.sink_path,'PortHandles');
        add_line(model,x.RConn,y.LConn,'autorouting','on');
        add_line(model,y.Outport,z.Inport,'autorouting','on');
    end
    handles=port_mapping(Export_HeatDriveECC_TLConnectivity(model));
    for row=b.target_root_nets(:).'
        group=ports(handles,row.ports);
        assert(all(arrayfun(@(x)get_param(x,'Line')<0,group)));
        for j=2:numel(group),add_line(model,group(1),group(j),'autorouting','on');end
    end
end

function h=port_mapping(t)
    a=t.vertices;if isstruct(a),a=num2cell(a);end
    h=containers.Map(cellfun(@(r)r.key,a,'UniformOutput',false),cellfun(@(r)r.handle,a));
end

function h=ports(mapping,keys),h=cellfun(@(p)mapping(p),keys);h=h(:).';end

function c=stock_registry(c,b)
    x=c.storage_blocks;if isstruct(x),x=num2cell(x);end
    for row=b.chambers(:).'
        k=find(cellfun(@(v)strcmp(v.block_path,row.path),x));assert(isscalar(k));
        q=x{k};q.source_file=get_param(row.path,'SourceFile');q.mask_parameters=row.mask;
        q.reference_block=get_param(row.path,'ReferenceBlock');q.actual_mask_type=get_param(row.path,'MaskType');
        x{k}=q;
    end
    c.storage_blocks=x;
end

function info=capture_fitting_fluxes(log,b,root,writer)
    traces={};
    for row=b.fittings(:).'
        node=simscape.logging.findNode(log,row.path);assert(~isempty(node));
        for leaf={'mdot_A','mdot_B','Phi_A','Phi_B'}
            name=leaf{1};[t,y,unit]=Read_HeatDriveECC_NativeSeries(node.child(name));
            assert(numel(t)==numel(y) && all(isfinite(y)));
            traces{end+1}=struct('block_path',row.path,'state_name',name,'unit',unit, ... %#ok<AGROW>
                'time_s',t(:),'values',y(:),'channel_count',1);
        end
    end
    info=writer(fullfile(root,'fittings_observations.mat'),traces,'fittings');
end

function info=save_trace_packet(p,traces,~)
    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
    assert(~isfile(p));save(p,'packet','-v7');info=artifact(p);info.columns=numel(traces);
end

function receipt=archive_C2_packet(p,traces,name,prior)
    % Archive the second cycle alone only with a bitwise, named prefix witness.
    if strcmp(name,'fittings'),ref=prior.fitting_packet;else,ref=prior.packets.(name);end
    verify(ref.path,ref.sha256);source=load(ref.path,'packet');old=source.packet;
    assert(strcmp(old.schema,'heatdrive_ecc_shared_clock_trace_columns_v1'));
    count=10001;total=20001;
    key=@(x)[x.block_path char(9) x.state_name];
    keys=cellfun(key,traces,'UniformOutput',false);
    lookup=containers.Map(keys,num2cell(1:numel(keys)));
    [~,~,endian]=computer;assert(endian=='L');
    exact=numel(old.rows)==numel(traces);
    d=java.security.MessageDigest.getInstance('SHA-256');
    for r=old.rows(:).'
        a=r{1};namekey=key(a);
        if ~exact || ~isKey(lookup,namekey),exact=false;break;end
        b=traces{lookup(namekey)};clock=old.time_grids{a.grid_index}.time_s;
        if ~(strcmp(a.unit,b.unit) && a.channel_count==b.channel_count && ...
                numel(clock)==count && numel(b.time_s)==total && ...
                isequal(typecast(clock(:),'uint64'),typecast(b.time_s(1:count),'uint64')) && ...
                isequal(typecast(a.values(:),'uint64'),typecast(reshape(b.values(1:count,:),[],1),'uint64')))
            exact=false;break
        end
        d.update(typecast(b.time_s(1:count),'uint8'));
        d.update(typecast(reshape(b.values(1:count,:),[],1),'uint8'));
    end
    if exact
        prefix=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
        for k=1:numel(traces)
            traces{k}.time_s=traces{k}.time_s(count:end);
            traces{k}.values=traces{k}.values(count:end,:);
        end
        receipt=save_trace_packet(p,traces,name);
        receipt.prefix=struct('reference',ref,'layout','C1_packet_order_little_endian_time_then_column_major_values', ...
            'native_prefix_sha256',prefix,'samples_compared',count);
    else
        receipt=save_trace_packet(p,traces,name);
    end
    receipt.prefix_compacted=exact;
end

function rows=read_storage_tags(log,chambers)
    rows={};
    for row=chambers(:).'
        n=simscape.logging.findNode(log,row.path);assert(~isempty(n));
        for name={'stored_mass','stored_energy'}
            x=n.child(name{1});rows{end+1}=struct('block',row.path,'variable_name',name{1}, ... %#ok<AGROW>
                'tag_names',{x.tagNames},'tag_values',{x.tags});
        end
    end
end

function s=scalar(v),s=num2str(v,'%.17g');end
function s=record_form(value),s=jsondecode(jsonencode(value));end
function r=read_verified(path,digest),verify(path,digest);r=jsondecode(fileread(path));end
function verify(path,digest),assert(strcmp(file_hash(path),digest),'Changed input: %s',path);end
function r=artifact(p),r=struct('path',p,'sha256',file_hash(p));end
function r=write_record(p,a)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);
    c=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(a,'PrettyPrint',true));clear c
    r=artifact(p);
end
function h=file_hash(p)
    f=fopen(p,'rb');assert(f>=0,'Cannot read %s',p);c=onCleanup(@() fclose(f));
    md=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),md.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(md.digest(),'uint8'),2).',1,[]));
end
