function result=Run_HeatDriveECC_SharedInventoryAblation(repo,epoch,folder,duration,smoke_review)
% A new cold physical experiment. Reuse a hash-bound construction, never its OP.
    if nargin<5,smoke_review='';end
    assert(ismember(duration,[.2 20]) && ~isfolder(folder));
    runtime_file=fullfile(epoch,'state_interface_roundtrip.json');
    runtime=jsondecode(fileread(runtime_file));
    assert(runtime.execution_complete && runtime.bounded_observation_from_cold_start && ...
        runtime.fixed_command_horizon_s==1000 && ~runtime.production_recovery_allowed);
    sources=struct('runner',file_hash([mfilename('fullpath') '.m']), ...
        'pressure_only_component',file_hash(fullfile(repo,'verification','simscape_inventory_pressure_only', ...
            '+ecc_inventory_pressure_only','conservative_chamber.ssc')), ...
        'density_map',file_hash(fullfile(repo,'verification','Configure_HeatDriveECC_PressureOnlyInventoryMap.m')));
    if duration==20
        proof=jsondecode(fileread(smoke_review));
        assert(proof.smoke_initialization_and_local_equations_pass && ...
            ~proof.production_recovery_allowed && isequal(proof.runner_source_sha256,sources), ...
            'Require a completed, source-matched two-arm cold smoke review.');
    end
    mkdir(folder);old=pwd;oldpath=path;
    restore=onCleanup(@() restore_environment(old,oldpath));addpath(repo,fullfile(repo,'verification'));
    generation=Simulink.fileGenControl('getConfig');
    restore_generation=onCleanup(@() Simulink.fileGenControl('setConfig','config',generation));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_sha=file_hash(protected);
    result=struct('schema','heatdrive_ecc_shared_inventory_ablation_execution_v1', ...
        'execution_complete',false,'execution_commit',strtrim(commit),'stop_time_s',duration, ...
        'runtime_recipe_path',runtime_file,'runtime_recipe_sha256',file_hash(runtime_file), ...
        'runner_source_sha256',sources,'full_operating_point_loaded',false, ...
        'checkpoint_saved',false,'public_cold_target_time_s',0, ...
        'production_recovery_allowed',false,'table4_reproduction_claim',false,'cases',{{}});
    if duration==20,result.smoke_review_sha256=file_hash(smoke_review);end
    try
        verify(runtime.saved_runtime_model_path,runtime.saved_runtime_model_sha256);
        verify(runtime.base_workspace.path,runtime.base_workspace.sha256);
        verify(runtime.interface_contract_path,runtime.interface_contract_sha256);
        for k=1:numel(runtime.loaded_project_sources)
            p=runtime.loaded_project_sources(k);verify(p.path,p.sha256);
        end
        construction_path=fullfile(epoch,'endpoint_inventory_construction.json');
        construction=jsondecode(fileread(construction_path));
        result.initialization_construction_path=construction_path;
        result.initialization_construction_sha256=file_hash(construction_path);
        for k=1:numel(construction.source_components)
            row=construction.source_components(k);verify(row.path,row.sha256);verify(row.library_path,row.library_sha256);
            addpath(fileparts(row.library_path));load_system(row.library_path);
        end
        configured=load(runtime.interface_contract_path,'contract','options');
        reference=fullfile(construction.reference_root,'shared','native_CV_observations.mat');
        verify(reference,construction.reference_cold_native_sha256);
        observed=load(reference,'packet');native=observed.packet.rows;
        for k=1:numel(native)
            row=native{k};grid=observed.packet.time_grids{row.grid_index};
            assert(grid.time_s(1)==0);row=rmfield(row,'grid_index');
            row.time_s=0;row.values=row.values(1,:);native{k}=row;
        end
        clear observed
        build=fullfile(folder,'pressure_only_component_build');mkdir(build);
        target=fullfile(build,'+ecc_inventory_pressure_only');mkdir(target);
        component=fullfile(repo,'verification','simscape_inventory_pressure_only', ...
            '+ecc_inventory_pressure_only','conservative_chamber.ssc');
        copyfile(component,fullfile(target,'conservative_chamber.ssc'));cd(build);addpath(build);
        ssc_build('ecc_inventory_pressure_only');
        library_path=fullfile(build,'ecc_inventory_pressure_only_lib.slx');load_system(library_path);
        libraries=onCleanup(@() close_libraries());
        leaf=find_system('ecc_inventory_pressure_only_lib','SearchDepth',1,'Type','Block');
        leaf=setdiff(leaf,{'ecc_inventory_pressure_only_lib'});assert(isscalar(leaf));
        result.pressure_only_library_path=library_path;result.pressure_only_library_sha256=file_hash(library_path);
        result.cold_reference_native_path=reference;result.cold_reference_native_sha256=file_hash(reference);
        for law={'full_EOS','pressure_only'}
            name=law{1};arm=fullfile(folder,name);mkdir(arm);
            base=load(runtime.base_workspace.path);names=fieldnames(base);
            for k=1:numel(names)
                v=base.(names{k});
                assert(~isa(v,'Simulink.op.ModelOperatingPoint') && ~isa(v,'Simulink.SimulationOutput'));
                if isa(v,'simscape.op.OperatingPoint'),assert(~hasPrivateData(v));end
                assignin('base',names{k},v);
            end
            clear base v
            options=configured.options;contract=configured.contract;
            isolated=fullfile(arm,'heatdrive_ecc_coupled_se21.slx');
            copyfile(runtime.saved_runtime_model_path,isolated);cd(arm);
            model=options.model_name;assert(~bdIsLoaded(model));load_system(isolated);
            model_cleanup=onCleanup(@() close_system(model,0));
            assert(strcmpi(char(java.io.File(get_param(model,'FileName')).getCanonicalPath()), ...
                char(java.io.File(isolated).getCanonicalPath())));
            set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off', ...
                'SaveOperatingPoint','off','StartTime','0','StopTime',num2str(duration,17), ...
                'ReturnWorkspaceOutputs','on');
            maps={};chamber_source='ecc_inventory_endpoint.conservative_chamber';
            if strcmp(name,'pressure_only')
                chamber_source='ecc_inventory_pressure_only.conservative_chamber';
                scratch='ecc_inventory_ablation_port_map';assert(~bdIsLoaded(scratch));new_system(scratch);
                scratch_cleanup=onCleanup(@() close_system(scratch,0));
                common={'volume','volume_unit','area','area_unit','p_I','p_I_unit', ...
                    'p_I_specify','p_I_priority','T_I','T_I_unit','T_I_specify','T_I_priority'};
                for k=1:numel(contract.endpoint_chamber_paths)
                    chamber=contract.endpoint_chamber_paths{k};position=get_param(chamber,'Position');
                    before=Map_HeatDriveECC_PhysicalPortHandles(chamber,scratch);
                    assert(numel(before)==3);settings=cellfun(@(n)get_param(chamber,n),common,'UniformOutput',false);
                    for j=1:3,before{j}.connected=get_param(before{j}.handle,'Line')>=0;end
                    hit=replace_block(model,'Name',get_param(chamber,'Name'),leaf{1},'noprompt');assert(isscalar(hit));
                    set_param(chamber,'Position',position);
                    for j=1:numel(common),set_param(chamber,common{j},settings{j});end
                    after=Map_HeatDriveECC_PhysicalPortHandles(chamber,scratch);
                    for j=1:3
                        a=before{j};b=after(cellfun(@(r)strcmp(r.name,a.name),after));assert(isscalar(b));b=b{1};
                        assert(strcmp(a.domain,b.domain) && strcmp(a.side,b.side) && a.index==b.index && ...
                            a.connected==(get_param(b.handle,'Line')>=0));
                    end
                    row=native(cellfun(@(r)strcmp(r.block_path,chamber) && strcmp(r.state_name,'T_I'),native));assert(isscalar(row));
                    T0=value(simscape.Value(row{1}.values(1),row{1}.unit),'K');
                    maps{end+1}=Configure_HeatDriveECC_PressureOnlyInventoryMap(chamber,options,T0); %#ok<AGROW>
                end
                clear scratch_cleanup
            end
            pseudo=contract;pseudo.schema='heatdrive_ecc_coupled_CV_inventory_v1';
            buffers=num2cell(construction.buffers);
            [cold_public_targets,targets]=Build_HeatDriveECC_ColdInventoryTargets(model,native, ...
                options.branch.sma_pump_manifold_volume_m3,buffers,chamber_source,pseudo);
            assert(numel(targets)==162 && ~hasPrivateData(cold_public_targets));
            assignin('base','cold_public_targets',cold_public_targets);
            set_param(model,'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
            contract.inventory_density_ablation=struct('law',name,'pressure_only_maps',{maps}, ...
                'real_fluid_EOS_claim',strcmp(name,'full_EOS'),'source_time_s',0, ...
                'private_initial_state_imported',false,'only_two_chamber_inventory_laws_changed',true);
            for k=1:numel(contract.storage_blocks)
                row=contract.storage_blocks{k};
                if ~ismember(row.block_path,contract.endpoint_chamber_paths),continue;end
                row.source_file=get_param(row.block_path,'SourceFile');
                row.reference_block=get_param(row.block_path,'ReferenceBlock');
                if strcmp(name,'pressure_only')
                    for n={'inventory_reference_temperature','inventory_pressure_grid','inventory_density_grid'}
                        p=n{1};expr=get_param(row.block_path,p);
                        row.mask_parameters.(p)=struct('expression',expr,'value',slResolve(expr,row.block_path), ...
                            'unit',get_param(row.block_path,[p '_unit']));
                    end
                end
                contract.storage_blocks{k}=row;
            end
            contract.tl_topology=Export_HeatDriveECC_TLConnectivity(model);
            contract.thermal_topology=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
            options.model_path=isolated;options.outputs_dir=arm;options.report_path=fullfile(arm,'diagnostic_report.txt');
            assignin('base','EIGHTH_ROUND_OPTIONS',options);
            write_json(fullfile(arm,'CV_tl_topology.json'),contract.tl_topology);
            write_json(fullfile(arm,'CV_thermal_topology.json'),contract.thermal_topology);
            write_json(fullfile(arm,'CV_contract.json'),rmfield(contract,{'tl_topology','thermal_topology'}));
            contract.capture_file_sha256=struct('contract',file_hash(fullfile(arm,'CV_contract.json')), ...
                'tl_topology',file_hash(fullfile(arm,'CV_tl_topology.json')), ...
                'thermal_topology',file_hash(fullfile(arm,'CV_thermal_topology.json')));
            write_json(fullfile(arm,'cold_public_targets.json'),struct('targets',{targets}, ...
                'source_time_s',0,'has_private_data',hasPrivateData(cold_public_targets)));
            save(fullfile(arm,'cold_public_targets.mat'),'cold_public_targets','-v7.3');
            save_system(model,isolated);
            command_rows=command_hashes(model);write_json(fullfile(arm,'commands.json'),command_rows);
            write_json(fullfile(arm,'case_start.json'),struct('law',name,'start_s',0,'stop_s',duration, ...
                'full_operating_point_loaded',false,'checkpoint_saved',false,'production_recovery_allowed',false));
            HeatDriveECC_ObserverContext('register',model,fullfile(arm,'solver_time.json'));
            wall=tic;cpu=cputime;
            input=Simulink.SimulationInput(model).setVariable('cold_public_targets',cold_public_targets);
            output=sim(input.setModelParameter('CaptureErrors','on'));
            wall_seconds=toc(wall);cpu_seconds=cputime-cpu;
            assert(isempty(output.ErrorMessage),'Cold ablation failed: %s',output.ErrorMessage);
            captured=Capture_HeatDriveECC_CoupledCVPacket(output,model,options,contract,arm);
            row=struct('law',name,'wall_seconds',wall_seconds,'cpu_seconds',cpu_seconds, ...
                'model_path',isolated,'model_sha256',file_hash(isolated),'CV_packet',captured, ...
                'target_sha256',file_hash(fullfile(arm,'cold_public_targets.json')), ...
                'commands_sha256',file_hash(fullfile(arm,'commands.json')));
            result.cases{end+1}=row;write_json(fullfile(arm,'case_complete.json'),row);
            clear output model_cleanup
            HeatDriveECC_ObserverContext('clear',model);
        end
        verify(runtime.saved_runtime_model_path,runtime.saved_runtime_model_sha256);
        verify(protected,protected_sha);
        result.execution_complete=true;result.protected_model_sha256=protected_sha;
        write_json(fullfile(folder,'inventory_ablation_execution.json'),result);
        disp(jsonencode(struct('execution_complete',true,'stop_time_s',duration,'folder',folder, ...
            'full_operating_point_loaded',false,'production_recovery_allowed',false)));
    catch e
        result.error_identifier=e.identifier;result.error_report=getReport(e,'extended','hyperlinks','off');
        write_json(fullfile(folder,'FAILED_DO_NOT_RESUME.json'),result);rethrow(e);
    end
end

function records=command_hashes(model)
    paths=find_system(model,'LookUnderMasks','all','FollowLinks','on','Type','Block','BlockType','FromWorkspace');
    names=unique(cellfun(@(p)get_param(p,'VariableName'),paths,'UniformOutput',false));records=cell(size(names));
    for k=1:numel(names)
        p=paths{find(cellfun(@(p)strcmp(get_param(p,'VariableName'),names{k}),paths),1)};
        row=slResolve(names{k},p);assert(isa(row,'timeseries'));
        d=java.security.MessageDigest.getInstance('SHA-256');
        d.update(typecast(double(row.Time(:)),'uint8'));d.update(typecast(double(row.Data(:)),'uint8'));
        records{k}=struct('variable',names{k},'samples',numel(row.Time), ...
            'sha256',upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[])));
    end
end
function verify(path,expected),assert(strcmp(file_hash(path),expected),'Changed source: %s',path);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);c=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(path,value)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function restore_environment(old,oldpath),cd(old);path(oldpath);end
function close_libraries()
    for name={'ecc_inventory_pressure_only_lib','ecc_inventory_endpoint_lib','ecc_buffer_coupled_offset_lib'}
        if bdIsLoaded(name{1}),close_system(name{1},0);end
    end
end
