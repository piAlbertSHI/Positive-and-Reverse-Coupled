function result=Run_HeatDriveECC_SECompliantBlows(repo,plan_path,plan_sha,folder)
% Two independent cold active-stage probes of the actual native coupled topology.
    assert(~isfolder(folder),'Require a fresh output root.');
    verify(plan_path,plan_sha);plan=jsondecode(fileread(plan_path));
    assert(strcmp(plan.schema,'ecc_native_SE_passive_compliant_blows_v1') && ...
        isequal([plan.cases.stage],[2 4]) && plan.step_s==.001 && ...
        ~plan.production_recovery_allowed && ~plan.long_chain_seed_eligible);
    v=fullfile(repo,'verification');addpath(repo,v);
    assert(plan.model_installed_valve_open_min==.999 && plan.other_route_max==.001);
    forward=[1 1 1 0 0 0];reverse=1-forward;
    assert(HeatDriveECC_SEValveInterlock(1,forward)==1 && HeatDriveECC_SEValveInterlock(-1,reverse)==-1);
    assert(HeatDriveECC_SEValveInterlock(1,reverse)==0 && HeatDriveECC_SEValveInterlock(-1,forward)==0 && ...
        HeatDriveECC_SEValveInterlock(1,[1 1 .98 0 0 0])==0 && ...
        HeatDriveECC_SEValveInterlock(1,[1 1 1 .02 0 0])==0);
    [status,head]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    parent=pwd;prev_path=path;restore=onCleanup(@() restore_path(parent,prev_path));
    mkdir(folder);diary(fullfile(folder,'matlab_diary.log'));diary_cleanup=onCleanup(@() diary('off'));
    config=Simulink.fileGenControl('getConfig');
    restore_config=onCleanup(@() Simulink.fileGenControl('set', ...
        'CacheFolder',config.CacheFolder,'CodeGenFolder',config.CodeGenFolder));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_hash=file_hash(protected);
    model='heatdrive_ecc_coupled_se21';frozen=fullfile(plan.source_root,[model '.slx']);
    ssc=fullfile(v,'simscape_SE_compliant_piston','+ecc_se_compliance','compliant_piston.ssc');
    result=struct('schema','ecc_native_SE_passive_compliant_execution_v1','execution_commit',strtrim(head), ...
        'plan_sha256',plan_sha,'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'protected_model_sha256',protected_hash,'piston_sha256',file_hash(ssc), ...
        'valve_interlock_sha256',file_hash(fullfile(v,'HeatDriveECC_SEValveInterlock.m')), ...
        'cases',{{}},'collection_complete',false,'failure','','matlab_version',version, ...
        'private_OP_loaded',false,'operating_point_saved',false,'production_recovery_allowed',false, ...
        'continuous_cycle_executed',false,'outer_solve_eligible',false,'Table4_eligible',false);
    try
        verify(frozen,plan.source_model_sha256);
        verify(fullfile(plan.source_root,'common_expansion_execution.json'),plan.source_execution_sha256);
        verify(fullfile(plan.source_root,'CV_tl_topology.json'),plan.source_TL_sha256);
        verify(plan.source_runtime_path,plan.source_runtime_sha256);
        for row=plan.original_sources(:).',verify(row.path,row.sha256);end
        for row=plan.component_dependencies(:).'
            verify(row.path,row.sha256);verify(row.library_path,row.library_sha256);
            addpath(fileparts(row.library_path));load_system(row.library_path);
        end
        verify(plan.workspace_path,plan.workspace_sha256);base=load(plan.workspace_path);
        for name=fieldnames(base).'
            value=base.(name{1});
            assert(~isa(value,'Simulink.op.ModelOperatingPoint') && ~isa(value,'Simulink.SimulationOutput'));
            if isa(value,'simscape.op.OperatingPoint'),assert(~hasPrivateData(value));end
            assignin('base',name{1},value);
        end
        clear base value
        source_public=fullfile(plan.source_root,'cold_public_targets.json');verify(source_public,plan.source_targets_sha256);
        targets=jsondecode(fileread(source_public));assert(~targets.has_private_data && targets.source_time_s==0);
        options_path=fullfile(plan.source_root,'CV_options.mat');verify(options_path,plan.source_options_sha256);
        source=load(options_path,'options');options=source.options;
        assert(strcmp(options.model_name,model));
        build=fullfile(folder,'component_build');package=fullfile(build,'+ecc_se_compliance');mkdir(package);
        copyfile(ssc,package);cd(build);ssc_build('ecc_se_compliance');addpath(build);
        lib='ecc_se_compliance_lib';load_system(lib);library_cleanup=onCleanup(@() close_system(lib,0));
        lib_path=get_param(lib,'FileName');result.component_library_path=lib_path;
        result.component_library_sha256=file_hash(lib_path);
        b=setdiff(find_system(lib,'SearchDepth',1,'Type','Block'),{lib});
        selected=b(cellfun(@(p)strcmp(get_param(p,'SourceFile'),'ecc_se_compliance.compliant_piston'),b));
        assert(isscalar(selected));
        load_system('fl_lib');load_system('nesl_utility');
        for trial=plan.cases(:).'
            case_folder=fullfile(folder,sprintf('stage%d',trial.stage));mkdir(case_folder);
            row=run_case(model,frozen,case_folder,selected{1},targets.targets,options,plan,trial);
            result.cases{end+1}=row;
            if ~row.complete
                result.failure=row.failure;break
            end
        end
        verify(frozen,plan.source_model_sha256);verify(protected,protected_hash);
        result.collection_complete=numel(result.cases)==2 && all(cellfun(@(r)r.complete,result.cases));
        clear library_cleanup
    catch exception
        result.failure=getReport(exception,'extended','hyperlinks','off');
    end
    final=fullfile(folder,'compliant_blow_execution.json');write_json(final,result);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('complete',result.collection_complete,'file',final, ...
        'sha256',file_hash(final),'failure',result.failure)));
    assert(result.collection_complete,'HeatDriveECC:SECompliantBilateralBlowsIncomplete','%s',result.failure);
end

function row=run_case(model,frozen,folder,source_block,original_targets,options,plan,trial)
    row=struct('stage',trial.stage,'start_s',trial.start_s,'stop_s',trial.stop_s,'wall_s',0., ...
        'complete',false,'failure','','cold_public_initialization_not_restart',true);
    wall=tic;
    try
        file=fullfile(folder,[model '.slx']);copyfile(frozen,file);
        cd(folder);assert(~bdIsLoaded(model));load_system(file);
        cleanup=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(file).getCanonicalPath())));
        original_wires=Export_HeatDriveECC_TLConnectivity(model);
        scratch='ecc_SE_compliant_stage_map';assert(~bdIsLoaded(scratch));new_system(scratch);
        scratch_cleanup=onCleanup(@() close_system(scratch,0));
        x=[model '/SE_CompliantSharedPiston'];add_block(source_block,x,'Position',[520 420 645 505]);
        configure_inventory(x,plan,trial);
        change=replace_endpoint_actuators(model,x,scratch,plan,original_wires,folder);
        change.valve_signal_witness=install_drive(model,x,scratch);
        write_json(fullfile(folder,'native_wire_change.json'),change);
        row.wire_change_sha256=file_hash(fullfile(folder,'native_wire_change.json'));
        clear scratch_cleanup
        [point,kept]=cold_targets(original_targets,plan);
        write_json(fullfile(folder,'public_target_subset.json'),struct('kept',{kept}, ...
            'explicit_piston_start',trial,'no_private_simscape_state',true));
        row.targets_sha256=file_hash(fullfile(folder,'public_target_subset.json'));
        ts=motion(trial,plan);
        assignin('base','cold_public_targets',point);
        assignin('base','SE_compliant_requested_velocity',ts);
        options.model_path=file;options.outputs_dir=folder;
        options.report_path=fullfile(folder,'diagnostic_report.txt');
        assignin('base','EIGHTH_ROUND_OPTIONS',options);
        set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off', ...
            'SaveOperatingPoint','off','StartTime',number(trial.start_s),'StopTime',number(trial.stop_s), ...
            'ReturnWorkspaceOutputs','on','SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
        assert(strcmp(get_param(model,'Solver'),'ode3') && str2double(get_param(model,'FixedStep'))==plan.step_s);
        row.actual_execution_numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'local_tight');
        save_system(model,file);row.model_path=file;row.model_sha256=file_hash(file);
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point);
        input=input.setVariable('SE_compliant_requested_velocity',ts).setModelParameter('CaptureErrors','on');
        fprintf('SCIENTIFIC_SEGMENT_START stage=%d absolute_s=%.5g..%.5g\n',trial.stage,trial.start_s,trial.stop_s);
        t=tic;out=sim(input);row.wall_s=toc(t);
        row.stop_event=out.SimulationMetadata.ExecutionInfo.StopEvent;
        assert(isempty(out.ErrorMessage),'Native stage %d: %s',trial.stage,out.ErrorMessage);
        assert(strcmp(row.stop_event,'ReachedStopTime'));
        traces=read_measurements(out,model);
        packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
        row.packet_path=fullfile(folder,'bounded_actuator_observations.mat');
        save(row.packet_path,'packet','-v7');row.packet_sha256=file_hash(row.packet_path);
        row.signal_count=numel(traces);row.complete=true;
        clear out packet traces observer cleanup
    catch exception
        row.failure=getReport(exception,'extended','hyperlinks','off');
    end
    row.total_s=toc(wall);write_json(fullfile(folder,'stage_execution.json'),row);
end

function configure_inventory(path,plan,trial)
    parameters={'piston_area','dead_volume','stroke','port_area','x_start'};
    values=[plan.piston_area_m2,plan.cylinder_dead_volume_m3,plan.physical_maximum_stroke_m,plan.port_area_m2,trial.x_start_m];
    for k=1:numel(parameters),set_param(path,parameters{k},number(values(k)));end
    values=[plan.initial_pressure_Pa(:),plan.initial_temperature_K(:),trial.charged_compliance_volume_m3(:), ...
        plan.compliance_m3_Pa(:),plan.old_auxiliary_capacity_J_K(:),plan.initial_mass_kg(:)];
    names={'p_start_','T_start_','charge_volume_','compliance_','auxiliary_C_','reference_mass_'};
    for i=1:2
        side=char('A'+i-1);
        for j=1:numel(names),set_param(path,[names{j} side],number(values(i,j)));end
    end
end

function change=replace_endpoint_actuators(model,piston,scratch,plan,before,folder)
    [keys,labels]=nets(before);
    [~,hydraulic]=nets(before,true);
    expected=partition(keys,labels);new={};terminal=cell(1,2);sinks=cell(1,2);targets=zeros(1,2);
    for k=1:2
        [terminal{k},~,targets(k),sinks{k}]=converter_source(plan.old_wire_plan(k).old_ideal_pressure_source,scratch);
    end
    for k=1:2
        assert(isequal(sort(sinks{k}(:)),sort(targets(strcmp(terminal,terminal{k})).')), ...
            'Only converters dedicated to the two retired pressure sources can be removed.');
    end
    for k=1:2
        item=plan.old_wire_plan(k);port=char(item.new_piston_port);
        a=item.old_storage_port;source=item.old_ideal_pressure_source;
        old_keys={a,[source ':A'],[source ':B']};
        wire_groups=cell(1,3);
        for j=1:3
            idx=find(strcmp(keys,old_keys{j}));assert(isscalar(idx));
            wire_groups{j}=find(labels==labels(idx));
        end
        assert(numel(unique([wire_groups{:}]))==sum(cellfun(@numel,wire_groups)));
        old_buffer=setdiff(keys(wire_groups{1}),old_keys);
        joined=setdiff(keys([wire_groups{2:3}]),old_keys);
        id=arrayfun(@(j)find(strcmp(keys,old_keys{j})),1:3);
        bridge_survivors=setdiff(keys(hydraulic==hydraulic(id(1))),old_keys);
        bridge_inlets=setdiff(keys(ismember(hydraulic,hydraulic(id(2:3)))),old_keys);
        assert(isequal(sort(bridge_survivors(:)),sort(item.storage_wire_survivors(:))) && ...
            isequal(sort(bridge_inlets(:)),sort(item.inlet_and_junction_wires_to_join_if_pressure_source_removed(:))), ...
            'The sealed bridge differs from the live hierarchy-aware native graph: %s.',a);
        for group=wire_groups
            idx=group{1};expected=setdiff(expected,{strjoin(sort(keys(idx)),'|')});
            detach_net(before.vertices(idx));
        end
        buffer=a(1:end-2);
        delete_block(source);delete_block(buffer);
        p=named_port(piston,port,scratch);
        restore_net(model,before.vertices,keys,old_buffer,p);
        restore_net(model,before.vertices,keys,joined,[]);
        new{end+1}=strjoin(sort([old_buffer(:);{[piston ':' port]}]),'|'); %#ok<AGROW>
        new{end+1}=strjoin(sort(joined),'|'); %#ok<AGROW>
    end
    for block=unique(terminal),delete_block(block{1});end
    raw=Export_HeatDriveECC_TLConnectivity(model);
    [after_keys,after_labels]=nets(raw);
    expected=sort([expected(:);new(:)]);actual=partition(after_keys,after_labels);
    if ~isequal(expected,sort(actual))
        difference=struct('missing_expected_nets',{setdiff(expected,actual)}, ...
            'unexpected_native_nets',{setdiff(actual,expected)});
        write_json(fullfile(folder,'FAILED_TL_wiring_comparison.json'),difference);
        error('HeatDriveECC:UnexpectedNativeTLWiring','The original/candidate wire partitions differ; see terminal evidence.');
    end
    assert(isequal(hierarchy_pairs(before),hierarchy_pairs(raw)),'Do not rewire the internal subsystem bridge.');
    change=struct('unchanged_all_other_TL_groups',true,'unchanged_hierarchy_bridges',true,'replaced_nets',{new}, ...
        'retired_pressure_command_converters',{unique(terminal)},'actual_piston_geometry',piston, ...
        'no_ideal_SE_pressure_source_remaining_at_old_positions',true);
end

function [keys,labels]=nets(raw,hierarchy)
    if nargin<2,hierarchy=false;end
    keys=cellfun(@(x)x.key,raw.vertices,'UniformOutput',false);
    edges=raw.edges(cellfun(@(x)hierarchy || strcmp(x.kind,'physical_wire_net'),raw.edges));
    labels=conncomp(graph(cellfun(@(x)x.a,edges),cellfun(@(x)x.b,edges),[],numel(keys)));
end
function pairs=hierarchy_pairs(raw)
    edges=raw.edges(cellfun(@(e)strcmp(e.kind,'hierarchy_connector'),raw.edges));
    pairs=sort(cellfun(@(e)strjoin(sort({raw.vertices{e.a}.key,raw.vertices{e.b}.key}),'|'), ...
        edges,'UniformOutput',false));
end
function groups=partition(keys,labels)
    groups=arrayfun(@(i)strjoin(sort(keys(labels==i)),'|'),unique(labels),'UniformOutput',false);
    groups=groups(:);
end
function detach_net(vertices)
    for k=1:numel(vertices)
        live=cellfun(@(x)get_param(x.handle,'Line'),vertices);index=find(live>0,1);
        if isempty(index),break;end
        wire=live(index);parent=get_param(wire,'LineParent');
        while parent>0,wire=parent;parent=get_param(wire,'LineParent');end
        delete_line(wire);
    end
    assert(all(cellfun(@(x)get_param(x.handle,'Line')<0,vertices)));
end
function restore_net(model,vertices,keys,group,extra)
    handles=cellfun(@(n)vertices{find(strcmp(keys,n),1)}.handle,group);
    handles=[handles(:);extra(:)];
    assert(numel(handles)>=2 && all(arrayfun(@(h)get_param(h,'Line')<0,handles)));
    for k=2:numel(handles),add_line(model,handles(1),handles(k),'autorouting','on');end
end
function [block,source,target,sinks]=converter_source(destination,scratch)
    p=Map_HeatDriveECC_PhysicalPortHandles(destination,scratch);
    signal=p(~cellfun(@(x)strcmp(x.domain,'foundation.thermal_liquid.thermal_liquid'),p));
    assert(isscalar(signal),'Expected the unique physical-signal input of %s.',destination);
    r=signal{1};target=r.handle;
    % Physical-signal wires do not promise a conventional SrcPortHandle.
    candidates=peers(destination,[r.side num2str(r.index)]);
    is_converter=arrayfun(@(x)contains(get_param(get_param(x,'Parent'),'ReferenceBlock'), ...
        'Simulink-PS',IgnoreCase=true),candidates);
    source=candidates(is_converter);assert(isscalar(source),'Expected one typed PS converter: %s.',destination);
    block=get_param(source,'Parent');
    handles=get_param(block,'PortHandles');assert(isequal(handles.RConn,source));
    sinks=peers(block,'RConn1');
    assert(isequal(sort([source;sinks]),sort([target;candidates])), ...
        'Native physical-signal neighbors disagree on the connected net.');
end
function dst=peers(block,type)
    ports=get_param(block,'PortConnectivity');p=ports(strcmp({ports.Type},type));
    assert(isscalar(p));dst=p.DstPort(:);
    assert(all(dst>0) && numel(unique(dst))==numel(dst));
end

function taps=install_drive(model,piston,scratch)
    prefix=[model '/'];drive=[prefix 'SE_SharedMechanicalDrive'];reference=[prefix 'SE_MechanicalReference'];
    add_block(sprintf('fl_lib/Mechanical/Mechanical Sources/Ideal Translational\nVelocity Source'),drive);
    add_block(sprintf('fl_lib/Mechanical/Translational Elements/Mechanical\nTranslational\nReference'),reference);
    simscape.addConnection(piston,'R',drive,'R');simscape.addConnection(piston,'C',drive,'C');
    p=simscape.connectionPortProperties(reference);assert(isscalar(p));simscape.addConnection(piston,'C',reference,p.Name);
    request=[prefix 'SE_Request'];gate=[prefix 'SE_PhysicalValveInterlock'];
    add_block('simulink/Sources/From Workspace',request,'VariableName','SE_compliant_requested_velocity', ...
        'Interpolate','on','OutputAfterFinalValue','Holding final value');
    add_block('simulink/User-Defined Functions/MATLAB Function',gate);
    chart=find(sfroot,'-isa','Stateflow.EMChart','Path',gate);assert(isscalar(chart));
    chart.Script=sprintf(['function v=physical_gate(request,l1,l2,l3,l4,l5,l6)\n' ...
        'v=HeatDriveECC_SEValveInterlock(request,[l1,l2,l3,l4,l5,l6]);\nend\n']);
    mux=[prefix 'SE_ActualCommandWitness'];
    add_block('simulink/Signal Routing/Mux',mux,'Inputs','8');
    add_block('simulink/Sinks/To Workspace',[prefix 'SE_ActuationLog'],'VariableName','ecc_SE_actuation_actual', ...
        'SaveFormat','Structure With Time','MaxDataPoints','inf','Decimation','1');
    add_line(model,'SE_ActualCommandWitness/1','SE_ActuationLog/1');
    add_line(model,'SE_Request/1','SE_PhysicalValveInterlock/1');
    add_line(model,'SE_Request/1','SE_ActualCommandWitness/1');
    add_line(model,'SE_PhysicalValveInterlock/1','SE_ActualCommandWitness/2');
    valves={'V1_cold_inlet','V2_hot_return','V3_sma_to_hot','V4_hot_inlet','V5_cold_return','V6_sma_to_chip_cold'};
    taps=cell(1,6);
    for k=1:6
        leaf=sprintf('SE_PhysicalValve%d_PS',k);tap=[prefix leaf];
        witness=[prefix sprintf('SE_PhysicalValve%d_Unity',k)];
        [converter,port,actual_valve,consumers]=converter_source([prefix valves{k}],scratch);
        assert(strcmp(get_param(converter,'Unit'),'1') && isequal(actual_valve,consumers));
        % Simscape prohibits directly joining two converter blocks.
        add_block('fl_lib/Physical Signals/Functions/PS Gain',witness,'gain','1','gain_unit','1');
        assert(strcmp(get_param(witness,'SourceFile'),'foundation.signal.functions.gain'));
        add_line(model,port,named_port(witness,'I',scratch),'autorouting','on');
        add_block('nesl_utility/PS-Simulink Converter',tap,'Unit','1');
        p=get_param(tap,'PortHandles');assert(isscalar(p.LConn));
        add_line(model,named_port(witness,'O',scratch),p.LConn,'autorouting','on');
        add_line(model,[leaf '/1'],sprintf('SE_PhysicalValveInterlock/%d',k+1));
        add_line(model,[leaf '/1'],sprintf('SE_ActualCommandWitness/%d',k+2));
        taps{k}=struct('valve',valves{k},'physical_signal_from',converter,'unity_gain_block',witness,'observation_tap',tap);
    end
    add_block('nesl_utility/Simulink-PS Converter',[prefix 'SE_ActualVelocityPS'],'Unit','m/s','FilteringAndDerivatives','zero');
    add_line(model,'SE_PhysicalValveInterlock/1','SE_ActualVelocityPS/1');
    p=get_param([prefix 'SE_ActualVelocityPS'],'PortHandles');assert(isscalar(p.RConn));
    add_line(model,p.RConn,named_port(drive,'S',scratch),'autorouting','on');
end

function [point,kept]=cold_targets(original,plan)
    excluded=arrayfun(@(item)item.old_storage_port(1:end-2),plan.old_wire_plan,'UniformOutput',false);
    kept=original(~ismember({original.block_path},excluded));
    assert(numel(original)-numel(kept)==8 && all([kept.source_time_s]==0));
    point=simscape.op.OperatingPoint;
    for r=kept(:).',point=set(point,r.path,simscape.op.Target(r.value,r.unit,r.priority));end
    assert(~hasPrivateData(point));
end
function ts=motion(trial,plan)
    grid=(0:round(trial.stop_s/plan.step_s))'*plan.step_s;
    a=grid-trial.start_s-plan.request_window_in_stage_s(1);
    b=trial.start_s+plan.request_window_in_stage_s(2)-grid;
    velocity=trial.direction*plan.request_speed_m_s*max(0,min(1,min(a,b)/plan.request_ramp_s));
    r=grid>=trial.start_s;
    assert(abs(sum(velocity(r))*plan.step_s-trial.direction*plan.request_travel_m)<1e-12);
    ts=timeseries(velocity,grid);
end

function traces=read_measurements(out,model)
    p={'x','v','effort'};
    stems={'p_','T_','volume_','cylinder_','elastic_volume_','rho_','u_','stored_mass_', ...
        'mass_offset_','stored_energy_','mdot_','Phi_','Q_','work_','face_rho_', ...
        'elastic_energy_','fluid_energy_','auxiliary_energy_'};
    for side={'A','B'},p=[p,cellfun(@(x)[x side{1}],stems,'UniformOutput',false)];end %#ok<AGROW>
    traces={};groups={'SE_CompliantSharedPiston','SE_SharedMechanicalDrive'};fields={p,{'f','v'}};
    for k=1:2
        block=[model '/' groups{k}];node=simscape.logging.findNode(out.simlog,block);assert(~isempty(node));
        for name=fields{k}
            [t,y,unit]=Read_HeatDriveECC_NativeSeries(node.child(name{1}));
            traces{end+1}=row(block,name{1},unit,t,y); %#ok<AGROW>
        end
    end
    signals={'ecc_SE_actuation_actual','mass_flow_v1_cold_inlet_kgps','mass_flow_v3_sma_to_hot_kgps', ...
        'mass_flow_v4_hot_inlet_kgps','mass_flow_v6_sma_to_chip_cold_kgps','cv_chex_a_T_K','cv_chex_b_T_K'};
    units={'mixed','kg/s','kg/s','kg/s','kg/s','K','K'};
    for k=1:numel(signals)
        s=out.get(signals{k});assert(isstruct(s) && isfield(s,'time'));
        y=squeeze(s.signals.values);
        if isvector(y),y=y(:);elseif size(y,2)==numel(s.time) && size(y,1)~=numel(s.time),y=y.';end
        traces{end+1}=row(model,signals{k},units{k},s.time,y); %#ok<AGROW>
    end
end
function r=row(block,name,unit,t,y)
    assert(~isempty(t) && size(y,1)==numel(t) && all(isfinite(y),'all'));
    r=struct('block_path',block,'state_name',name,'unit',unit,'time_s',t(:),'values',y,'channel_count',size(y,2));
end
function h=named_port(path,name,scratch)
    m=Map_HeatDriveECC_PhysicalPortHandles(path,scratch);r=m(cellfun(@(x)strcmp(x.name,name),m));
    assert(isscalar(r));h=r{1}.handle;
end
function v=number(x),v=num2str(x,17);end
function verify(path,digest),assert(strcmp(file_hash(path),digest),'Changed input: %s',path);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);cleanup=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(path,value)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);cleanup=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function restore_path(directory,old),cd(directory);path(old);end
