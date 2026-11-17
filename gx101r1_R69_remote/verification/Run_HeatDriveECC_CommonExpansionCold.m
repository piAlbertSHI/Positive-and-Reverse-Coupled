function result=Run_HeatDriveECC_CommonExpansionCold(repo,design_file,folder,duration,smoke_review)
% New physical topology from cold construction; never import a complete OP.
    if nargin<5,smoke_review='';end
    assert(ismember(duration,[.2 20]) && ~isfolder(folder));
    design=jsondecode(fileread(design_file));design_sha=file_hash(design_file);
    assert(strcmp(design.schema,'heatdrive_ecc_common_expansion_cold_design_v1') && ...
        design.expected_storage_count==97 && strcmp(design.common_connection_face,'B') && ...
        strcmp(design.initialization_protocol,'temperature_primary_SMA_full_EOS') && ...
        strcmp(design.numerical_consistency_profile,'local_tight') && ...
        design.compensator.auxiliary_reference_conserves_initial_wall_energy && ...
        ~design.complete_OP_imported && ~design.production_recovery_allowed);
    runner_sha=file_hash([mfilename('fullpath') '.m']);
    if duration==20
        proof=jsondecode(fileread(smoke_review));
        assert(proof.cold_short_scope_pass && strcmp(proof.runner_source_sha256,runner_sha) && ...
            strcmp(proof.design_sha256,design_sha) && ~proof.production_recovery_allowed, ...
            'Require the source-matched physical-topology cold smoke review.');
    end
    old=pwd;oldpath=path;restore=onCleanup(@() restore_environment(old,oldpath));
    mkdir(folder);addpath(repo,fullfile(repo,'verification'));
    generation=Simulink.fileGenControl('getConfig');
    restore_generation=onCleanup(@() Simulink.fileGenControl('setConfig','config',generation));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_sha=file_hash(protected);
    result=struct('schema','heatdrive_ecc_common_expansion_cold_execution_v1', ...
        'execution_complete',false,'execution_commit',strtrim(commit),'runner_source_sha256',runner_sha, ...
        'design_file',design_file,'design_sha256',design_sha,'stop_time_s',duration, ...
        'complete_OP_imported',false,'checkpoint_saved',false,'controls_modified',false, ...
        'real_fluid_chamber_EOS_changed',false,'production_recovery_allowed',false, ...
        'outer_solve_eligible',false,'Table4_reproduction_claim',false);
    try
        epoch=design.source_epoch;runtime_file=fullfile(epoch,'state_interface_roundtrip.json');
        verify(runtime_file,design.source_runtime_sha256);runtime=jsondecode(fileread(runtime_file));
        assert(runtime.execution_complete && runtime.bounded_observation_from_cold_start && ...
            runtime.fixed_command_horizon_s==1000 && ~runtime.production_recovery_allowed);
        verify(runtime.saved_runtime_model_path,runtime.saved_runtime_model_sha256);
        verify(runtime.base_workspace.path,runtime.base_workspace.sha256);
        verify(runtime.interface_contract_path,runtime.interface_contract_sha256);
        for k=1:numel(runtime.loaded_project_sources)
            row=runtime.loaded_project_sources(k);verify(row.path,row.sha256);
        end
        verify(design.construction_path,design.construction_sha256);
        construction=jsondecode(fileread(design.construction_path));
        for k=1:numel(construction.source_components)
            row=construction.source_components(k);verify(row.path,row.sha256);
            verify(row.library_path,row.library_sha256);addpath(fileparts(row.library_path));load_system(row.library_path);
        end
        library_cleanup=onCleanup(@() close_libraries());
        base=load(runtime.base_workspace.path);names=fieldnames(base);
        for k=1:numel(names)
            v=base.(names{k});
            assert(~isa(v,'Simulink.op.ModelOperatingPoint') && ~isa(v,'Simulink.SimulationOutput'));
            if isa(v,'simscape.op.OperatingPoint'),assert(~hasPrivateData(v));end
            assignin('base',names{k},v);
        end
        clear base v
        configured=load(runtime.interface_contract_path,'contract','options');
        contract=configured.contract;options=configured.options;model=options.model_name;
        isolated=fullfile(folder,'heatdrive_ecc_coupled_se21.slx');
        copyfile(runtime.saved_runtime_model_path,isolated);cd(folder);
        assert(~bdIsLoaded(model));load_system(isolated);model_cleanup=onCleanup(@() close_system(model,0));
        assert(strcmpi(char(java.io.File(get_param(model,'FileName')).getCanonicalPath()), ...
            char(java.io.File(isolated).getCanonicalPath())));
        set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off', ...
            'SaveOperatingPoint','off','StartTime','0','StopTime',num2str(duration,17),'ReturnWorkspaceOutputs','on');
        if duration==20
            set_param(model,'SaveState','on','StateSaveName','common_interface_states','SaveFormat','Dataset', ...
                'LimitDataPoints','on','MaxDataPoints','40002','Decimation','1', ...
                'SaveFinalState','on','FinalStateName','common_complete_op','SaveOperatingPoint','on', ...
                'OperatingPointContentsChecksumMismatchMsg','error','OperatingPointInterfaceChecksumMismatchMsg','error');
        end
        before=Export_HeatDriveECC_TLConnectivity(model);
        [contract,change]=apply_boundary(model,contract,design,before);
        [cold_public_targets,targets]=cold_targets(model,construction,design);
        assert(numel(targets)==158 && sum(cellfun(@(r)strcmp(r.priority,'High'),targets))==100 && ...
            ~hasPrivateData(cold_public_targets));
        assignin('base','cold_public_targets',cold_public_targets);
        set_param(model,'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
        contract.numerical_solver_contract=Configure_HeatDriveECC_NativeConsistencyProbe(model,design.numerical_consistency_profile);
        write_json(fullfile(folder,'numerical_solver_contract.json'),contract.numerical_solver_contract);
        result.numerical_solver_contract_sha256=file_hash(fullfile(folder,'numerical_solver_contract.json'));
        contract.original_initialization_construction_sha256=contract.initialization_construction_sha256;
        contract.initialization_construction_sha256=design_sha;
        contract.common_SMA_compensator=struct('design_sha256',design_sha,'change',change, ...
            'constant_external_load_not_sealed_gas',true,'legacy_sensor_names_not_compensator_state_measurements',true);
        contract.cold_initialization_protocol=design.initialization_protocol;
        contract.tl_topology=Export_HeatDriveECC_TLConnectivity(model);
        contract.thermal_topology=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
        options.model_path=isolated;options.outputs_dir=folder;options.report_path=fullfile(folder,'diagnostic_report.txt');
        assignin('base','EIGHTH_ROUND_OPTIONS',options);
        write_json(fullfile(folder,'CV_tl_topology.json'),contract.tl_topology);
        write_json(fullfile(folder,'CV_thermal_topology.json'),contract.thermal_topology);
        write_json(fullfile(folder,'CV_contract.json'),rmfield(contract,{'tl_topology','thermal_topology'}));
        contract.capture_file_sha256=struct('contract',file_hash(fullfile(folder,'CV_contract.json')), ...
            'tl_topology',file_hash(fullfile(folder,'CV_tl_topology.json')), ...
            'thermal_topology',file_hash(fullfile(folder,'CV_thermal_topology.json')));
        write_json(fullfile(folder,'cold_public_targets.json'),struct('targets',{targets}, ...
            'source_time_s',0,'has_private_data',hasPrivateData(cold_public_targets), ...
            'new_mixed_body_not_spatial_state_equivalence',true));
        save(fullfile(folder,'cold_public_targets.mat'),'cold_public_targets','-v7.3');
        write_json(fullfile(folder,'boundary_change.json'),change);
        commands=command_hashes(model);write_json(fullfile(folder,'commands.json'),commands);
        save_system(model,isolated);
        if duration==20
            context=struct('contract',contract,'options',options,'cold_public_targets',cold_public_targets, ...
                'source_runtime_file',runtime_file,'source_runtime_sha256',file_hash(runtime_file), ...
                'new_model_path',isolated,'design_path',design_file,'design_sha256',design_sha);
            context_file=fullfile(folder,'common_cold_context.mat');save(context_file,'context','-v7.3');
            result.context_path=context_file;result.context_sha256=file_hash(context_file);
        end
        result.model_path=isolated;result.model_sha256=file_hash(isolated);
        result.cold_targets_sha256=file_hash(fullfile(folder,'cold_public_targets.json'));
        result.commands_sha256=file_hash(fullfile(folder,'commands.json'));
        result.boundary_change_sha256=file_hash(fullfile(folder,'boundary_change.json'));
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',cold_public_targets);
        wall=tic;cpu=cputime;output=sim(input.setModelParameter('CaptureErrors','on'));
        result.wall_seconds=toc(wall);result.cpu_seconds=cputime-cpu;
        assert(isempty(output.ErrorMessage),'Physical boundary cold run failed: %s',output.ErrorMessage);
        if duration==20
            diagnostic_operating_point=output.common_complete_op;
            assert(isa(diagnostic_operating_point,'Simulink.op.ModelOperatingPoint') && ...
                diagnostic_operating_point.snapshotTime==20);
            production_recovery_allowed=false; %#ok<NASGU>
            point_file=fullfile(folder,'latest_complete_operating_point.mat');
            save(point_file,'diagnostic_operating_point','production_recovery_allowed','-v7.3');
            result.checkpoint_saved=true;result.OP_path=point_file;result.OP_sha256=file_hash(point_file);
            result.OP_logged_state_group_count=diagnostic_operating_point.loggedStates.numElements;
            result.OP_strict_checksum_policy='error/error';result.OP_not_yet_qualified_for_continuation=true;
            clear diagnostic_operating_point
        end
        result.CV_packet=Capture_HeatDriveECC_CoupledCVPacket(output,model,options,contract,folder);
        verify(protected,protected_sha);verify(runtime.saved_runtime_model_path,runtime.saved_runtime_model_sha256);
        result.protected_model_sha256=protected_sha;result.execution_complete=true;
        write_json(fullfile(folder,'common_expansion_execution.json'),result);
        clear output model_cleanup
        HeatDriveECC_ObserverContext('clear',model);
        disp(jsonencode(struct('execution_complete',true,'folder',folder,'stop_time_s',duration, ...
            'wall_seconds',result.wall_seconds,'checkpoint_saved',false,'production_recovery_allowed',false)));
    catch exception
        result.error_identifier=exception.identifier;
        result.error_report=getReport(exception,'extended','hyperlinks','off');
        write_json(fullfile(folder,'FAILED_DO_NOT_RESUME.json'),result);rethrow(exception);
    end
end

function [contract,change]=apply_boundary(model,contract,design,topology)
    assert(isequal(contract.type_counts,[46 4 2 46]) && numel(contract.storage_paths)==98);
    scratch='ecc_common_compensator_map';assert(~bdIsLoaded(scratch));new_system(scratch);
    clean_scratch=onCleanup(@() close_system(scratch,0));retired=cellstr(string(design.original_SMA_buffer_paths(:)));
    assert(numel(retired)==2 && all(ismember(retired,contract.endpoint_buffer_paths)));
    original_rows={};detached={};position=get_param(retired{1},'Position');
    for k=1:2
        block=retired{k};ports=Map_HeatDriveECC_PhysicalPortHandles(block,scratch);
        H=ports(cellfun(@(r)strcmp(r.name,'H'),ports));assert(isscalar(H) && get_param(H{1}.handle,'Line')<0);
        assert(strcmp(get_param(block,'SourceFile'),'ecc_buffer_coupled_offset.conservative_buffer'));
        detached{k}=detach_leaf(model,block,topology);
        hit=contract.storage_blocks(cellfun(@(r)strcmp(r.block_path,block),contract.storage_blocks));
        assert(isscalar(hit));original_rows{k}=hit{1};delete_block(block);
    end
    library='ecc_buffer_coupled_offset_lib';leaf=find_system(library,'SearchDepth',1,'Type','Block');
    leaf=setdiff(leaf,{library});assert(isscalar(leaf));
    p=design.compensator;block=[model '/' p.block_name];assert(getSimulinkBlockHandle(block)<0);
    add_block(leaf{1},block,'Position',position);
    fields={'tank_area','port_area','p_environment','gravity','reference_temperature','auxiliary_depth','initial_stored_mass'};
    values=[p.tank_area_m2,p.port_area_m2,p.p_environment_Pa,p.gravity_m_s2,p.reference_temperature_K, ...
        p.auxiliary_depth_m,p.initial_mass_kg];units={'m^2','m^2','Pa','m/s^2','K','m','kg'};
    for k=1:numel(fields),set_param(block,fields{k},num2str(values(k),17),[fields{k} '_unit'],units{k});end
    set_param(block,'stored_energy_specify','on','stored_energy_priority','None', ...
        'stored_energy',num2str(p.initial_extended_energy_J,17),'stored_energy_unit','J', ...
        'mass_offset_specify','on','mass_offset_priority','High','mass_offset','0','mass_offset_unit','kg', ...
        'T_I_specify','on','T_I_priority','High','T_I',num2str(p.initial_temperature_K,17),'T_I_unit','K');
    pump=[model '/' design.common_connection_block];ports=Map_HeatDriveECC_PhysicalPortHandles(pump,scratch);
    suction=ports(cellfun(@(r)strcmp(r.name,design.common_connection_face),ports));assert(isscalar(suction));
    ports=Map_HeatDriveECC_PhysicalPortHandles(block,scratch);A=ports(cellfun(@(r)strcmp(r.name,'A'),ports));assert(isscalar(A));
    add_line(model,suction{1}.handle,A{1}.handle,'autorouting','on');
    row=original_rows{1};row.block_path=block;row.actual_mask_type=get_param(block,'MaskType');
    row.reference_block=get_param(block,'ReferenceBlock');row.mask_parameters=struct();
    for k=1:numel(fields)
        key=fields{k};expression=get_param(block,key);
        row.mask_parameters.(key)=struct('expression',expression,'value',slResolve(expression,block),'unit',get_param(block,[key '_unit']));
    end
    contract.storage_blocks=contract.storage_blocks(~cellfun(@(r)ismember(r.block_path,retired),contract.storage_blocks));
    contract.storage_blocks{end+1}=row;
    contract.storage_paths=sort([contract.storage_paths(~ismember(contract.storage_paths,retired)),{block}]);
    contract.endpoint_buffer_paths=[contract.endpoint_buffer_paths(~ismember(contract.endpoint_buffer_paths,retired)),{block}];
    contract.type_counts=[46 3 2 46];contract.storage_formulation='endpoint_inventory_common_SMA_compensator';
    assert(numel(contract.storage_paths)==97 && numel(contract.endpoint_buffer_paths)==3);
    change=struct('retired_buffer_paths',{retired},'original_buffer_metadata',{original_rows}, ...
        'restored_wire_neighbors',{detached},'new_compensator_path',block, ...
        'connection_key',[pump ':' design.common_connection_face],'geometry_and_cold_state',p, ...
        'two_original_expanded_energies_and_masses_consolidated',true, ...
        'old_heat_ports_all_adiabatic',true,'hidden_balance_flow_added',false, ...
        'chamber_density_EOS_modified',false,'production_recovery_allowed',false);
end

function record=detach_leaf(model,block,topology)
    vertices=topology.vertices;index=find(cellfun(@(r)strcmp(r.key,[block ':A']),vertices));assert(isscalar(index));
    e=topology.edges;keep=cellfun(@(r)strcmp(r.kind,'physical_wire_net'),e);
    labels=conncomp(graph(cellfun(@(r)r.a,e(keep)),cellfun(@(r)r.b,e(keep)),[],numel(vertices)));
    indices=find(labels==labels(index));neighbors=vertices(setdiff(indices,index));
    assert(numel(neighbors)>=2 && all(cellfun(@(r)strcmp(get_param(r.block_path,'Parent'),model),neighbors)));
    % One undirected conserving net may contain several independent line
    % objects. Re-query live ports after every deletion; cached lines expire.
    for attempt=1:numel(indices)
        live=cellfun(@(r)get_param(r.handle,'Line'),vertices(indices));
        first=find(live>0,1);if isempty(first),break;end
        line=live(first);parent=get_param(line,'LineParent');
        while parent>0,line=parent;parent=get_param(line,'LineParent');end
        delete_line(line);
    end
    assert(all(cellfun(@(r)get_param(r.handle,'Line')<0,vertices(indices))), ...
        'The complete old conserving wire net must be detached before rebuilding.');
    for k=2:numel(neighbors),add_line(model,neighbors{1}.handle,neighbors{k}.handle,'autorouting','on');end
    record=struct('retired_leaf_key',[block ':A'],'remaining_wire_keys',{cellfun(@(r)r.key,neighbors,'UniformOutput',false)});
end

function [point,records]=cold_targets(model,construction,design)
    source=construction.public_targets;
    if isstruct(source),source=num2cell(source);end
    records=source(~cellfun(@(r)ismember(r.block_path,design.original_SMA_buffer_paths),source));
    for k=1:numel(records)
        r=records{k};
        if ismember(r.block_path,design.temperature_primary_pipe_paths)
            if strcmp(r.state_name,'u_I'),r.priority='None';
            else,assert(strcmp(r.state_name,'T_I'));r.priority='High';end
        elseif ismember(r.block_path,design.temperature_primary_chamber_paths)
            if strcmp(r.state_name,'T_I'),r.priority='High';
            elseif ismember(r.state_name,{'stored_mass','stored_energy'}),r.priority='None';
            else,assert(strcmp(r.state_name,'p_I') && strcmp(r.priority,'Low'));end
        end
        records{k}=r;
    end
    p=design.compensator;block=[model '/' p.block_name];
    names={'stored_mass','stored_energy','T_I','level'};units={'kg','J','K','m'};
    values=[p.initial_mass_kg,p.initial_extended_energy_J,p.initial_temperature_K,p.initial_level_m];
    priorities={'High','None','High','Low'};
    for k=1:4
        records{end+1}=struct('path',[p.block_name '/' names{k}],'block_path',block,'state_name',names{k}, ...
            'unit',units{k},'value',values(k),'priority',priorities{k},'source_time_s',0); %#ok<AGROW>
    end
    point=simscape.op.OperatingPoint;
    for k=1:numel(records)
        r=records{k};assert(r.source_time_s==0);point=set(point,r.path,simscape.op.Target(r.value,r.unit,r.priority));
    end
end

function records=command_hashes(model)
    paths=find_system(model,'LookUnderMasks','all','FollowLinks','on','Type','Block','BlockType','FromWorkspace');
    names=unique(cellfun(@(p)get_param(p,'VariableName'),paths,'UniformOutput',false));records=cell(size(names));
    for k=1:numel(names)
        block=paths{find(cellfun(@(p)strcmp(get_param(p,'VariableName'),names{k}),paths),1)};
        row=slResolve(names{k},block);assert(isa(row,'timeseries'));d=java.security.MessageDigest.getInstance('SHA-256');
        d.update(typecast(double(row.Time(:)),'uint8'));d.update(typecast(double(row.Data(:)),'uint8'));
        records{k}=struct('variable',names{k},'samples',numel(row.Time), ...
            'sha256',upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[])));
    end
end
function verify(file,expected),assert(strcmp(file_hash(file),expected),'Changed source: %s',file);end
function h=file_hash(file)
    f=fopen(file,'rb');assert(f>=0);c=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(file,value)
    assert(~isfile(file));f=fopen(file,'w','n','UTF-8');assert(f>=0);c=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function restore_environment(old,oldpath),cd(old);path(oldpath);end
function close_libraries()
    for name={'ecc_inventory_endpoint_lib','ecc_buffer_coupled_offset_lib'}
        if bdIsLoaded(name{1}),close_system(name{1},0);end
    end
end
