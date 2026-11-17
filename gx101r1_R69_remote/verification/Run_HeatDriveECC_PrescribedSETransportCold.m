function result=Run_HeatDriveECC_PrescribedSETransportCold(repo,source_root,review_file,folder)
% A bounded first-active-blow test, never a continuation or performance seed.
    assert(~isfolder(folder));duration=5.2;
    execution_file=fullfile(source_root,'common_expansion_execution.json');
    verify(execution_file,'8397468C165A9B1BF74AC9AC3F4787CE12CF029605FF103B705D8F18C3439051');
    verify(review_file,'30301CD300024BF769ACEF96C6D7E3E4C6F579E71DE5AC7D32B33572B9783671');
    source=jsondecode(fileread(execution_file));review=jsondecode(fileread(review_file));
    assert(source.execution_complete && review.bounded_diagnostic_C2_pass && ~source.production_recovery_allowed);
    verify(source.model_path,source.model_sha256);design=jsondecode(fileread(source.design_file));
    verify(source.design_file,source.design_sha256);
    runtime_file=fullfile(design.source_epoch,'state_interface_roundtrip.json');
    verify(runtime_file,design.source_runtime_sha256);runtime=jsondecode(fileread(runtime_file));
    verify(runtime.base_workspace.path,runtime.base_workspace.sha256);
    for k=1:numel(runtime.loaded_project_sources)
        row=runtime.loaded_project_sources(k);verify(row.path,row.sha256);
    end
    for role={'native','workspace','source','options'}
        key=role{1};verify(source.CV_packet.([key '_file']),source.CV_packet.([key '_sha256']));
    end
    old=pwd;oldpath=path;restore=onCleanup(@() restore_environment(old,oldpath));
    mkdir(folder);addpath(repo,fullfile(repo,'verification'));
    generation=Simulink.fileGenControl('getConfig');
    restore_generation=onCleanup(@() Simulink.fileGenControl('setConfig','config',generation));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    construction=jsondecode(fileread(design.construction_path));verify(design.construction_path,design.construction_sha256);
    for k=1:numel(construction.source_components)
        row=construction.source_components(k);verify(row.path,row.sha256);
        verify(row.library_path,row.library_sha256);addpath(fileparts(row.library_path));load_system(row.library_path);
    end
    cleanup_libraries=onCleanup(@() close_libraries());
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_sha=file_hash(protected);
    result=struct('schema','heatdrive_ecc_prescribed_SE_cold_execution_v1', ...
        'execution_complete',false,'execution_commit',strtrim(commit), ...
        'source_execution_path',execution_file,'source_execution_sha256',file_hash(execution_file), ...
        'source_review_path',review_file,'source_review_sha256',file_hash(review_file), ...
        'source_runtime_path',runtime_file,'source_runtime_sha256',file_hash(runtime_file), ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'applicator_sha256',file_hash(fullfile(repo,'verification','Apply_HeatDriveECC_PrescribedSETransport.m')), ...
        'command_builder_sha256',file_hash(fullfile(repo,'verification','Build_HeatDriveECC_PrescribedSETransport.m')), ...
        'capture_sha256',file_hash(fullfile(repo,'verification','Capture_HeatDriveECC_CoupledCVPacket.m')), ...
        'boundary_reader_sha256',file_hash(fullfile(repo,'verification','Extract_HeatDriveECC_TransportBoundaryTraces.m')), ...
        'stop_time_s',duration,'full_OP_loaded_or_saved',false,'physical_state_history_saved',false, ...
        'only_SE_actuator_boundary_changed',true,'all_mechanism_gates_evaluated',false, ...
        'long_chain_seed_eligible',false,'production_recovery_allowed',false,'Table4_reproduction_claim',false);
    write_json(fullfile(folder,'prescribed_transport_plan.json'),result);
    try
        base=load(runtime.base_workspace.path);names=fieldnames(base);
        for k=1:numel(names)
            value=base.(names{k});assert(~isa(value,'Simulink.op.ModelOperatingPoint') && ~isa(value,'Simulink.SimulationOutput'));
            if isa(value,'simscape.op.OperatingPoint'),assert(~hasPrivateData(value));end
            assignin('base',names{k},value);
        end
        clear base value
        configured=load(fullfile(source_root,'CV_options.mat'),'options');options=configured.options;model=options.model_name;
        isolated=fullfile(folder,'heatdrive_ecc_coupled_se21.slx');copyfile(source.model_path,isolated);
        assert(~bdIsLoaded(model));cd(folder);load_system(isolated);cleanup_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(char(java.io.File(get_param(model,'FileName')).getCanonicalPath()), ...
            char(java.io.File(isolated).getCanonicalPath())));
        set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off', ...
            'SaveOperatingPoint','off','StartTime','0','StopTime',num2str(duration,17),'ReturnWorkspaceOutputs','on');
        actual_numerics=Configure_HeatDriveECC_ActualExecutionNumerics(model,options);
        numerical=jsondecode(fileread(fullfile(source_root,'numerical_solver_contract.json')));
        verify(fullfile(source_root,'numerical_solver_contract.json'),source.numerical_solver_contract_sha256);
        solver=find_system(model,'LookUnderMasks','all','FollowLinks','on','MaskType','Solver Configuration');assert(isscalar(solver));
        fields={'UseLocalSolver','LocalSolverChoice','LocalSolverSampleTime','DoFixedCost', ...
            'ConsistencyTolSource','ConsistencyAbsTol','ConsistencyRelTol','ResidualTolerance'};
        for k=1:numel(fields),assert(strcmp(get_param(solver{1},fields{k}),numerical.after.(fields{k})));end
        change=Apply_HeatDriveECC_PrescribedSETransport(model,options);
        contract=Read_HeatDriveECC_CostPhysicalContract(fullfile(source_root,'CV_contract.json'));
        verify(fullfile(source_root,'CV_contract.json'),source.CV_packet.contract_file_sha256.contract);
        spec=jsondecode(fileread(fullfile(source_root,'cold_public_targets.json')));
        verify(fullfile(source_root,'cold_public_targets.json'),source.cold_targets_sha256);
        assert(~spec.has_private_data && spec.source_time_s==0 && numel(spec.targets)==158);
        point=simscape.op.OperatingPoint;
        for k=1:numel(spec.targets)
            row=spec.targets(k);assert(row.source_time_s==0);
            point=set(point,row.path,simscape.op.Target(row.value,row.unit,row.priority));
        end
        assert(~hasPrivateData(point));assignin('base','cold_public_targets',point);
        set_param(model,'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
        options.model_path=isolated;options.outputs_dir=folder;options.report_path=fullfile(folder,'diagnostic_report.txt');
        options.simulation.solver='ode3';options.simulation.mode='normal';options.simulation.stop_time_s=duration;
        assignin('base','EIGHTH_ROUND_OPTIONS',options);
        contract.tl_topology=Export_HeatDriveECC_TLConnectivity(model);
        contract.thermal_topology=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
        contract.prescribed_SE_transport=change;contract.actual_execution_numerics=actual_numerics;
        write_json(fullfile(folder,'boundary_change.json'),change);
        write_json(fullfile(folder,'public_cold_targets.json'),spec);
        write_json(fullfile(folder,'CV_contract.json'),rmfield(contract,{'tl_topology','thermal_topology'}));
        write_json(fullfile(folder,'CV_tl_topology.json'),contract.tl_topology);
        write_json(fullfile(folder,'CV_thermal_topology.json'),contract.thermal_topology);
        contract.capture_file_sha256=struct('contract',file_hash(fullfile(folder,'CV_contract.json')), ...
            'tl_topology',file_hash(fullfile(folder,'CV_tl_topology.json')), ...
            'thermal_topology',file_hash(fullfile(folder,'CV_thermal_topology.json')));
        save_system(model,isolated);result.model_path=isolated;result.model_sha256=file_hash(isolated);
        result.boundary_change_sha256=file_hash(fullfile(folder,'boundary_change.json'));
        result.public_cold_targets_sha256=file_hash(fullfile(folder,'public_cold_targets.json'));
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'solver_time.json'));
        input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point);
        wall=tic;cpu=cputime;output=sim(input.setModelParameter('CaptureErrors','on'));
        result.wall_seconds=toc(wall);result.cpu_seconds=cputime-cpu;
        info=output.SimulationMetadata.TimingInfo;
        result.timing=struct('initialization_wall_s',info.InitializationElapsedWallTime, ...
            'execution_wall_s',info.ExecutionElapsedWallTime,'termination_wall_s',info.TerminationElapsedWallTime, ...
            'total_wall_s',info.TotalElapsedWallTime);
        write_json(fullfile(folder,'simulation_timing_before_capture.json'),result);
        assert(isempty(output.ErrorMessage),'Prescribed transport failed: %s',output.ErrorMessage);
        assert(strcmp(output.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'));
        result.actual_numerics_after=struct('Solver',get_param(model,'Solver'),'SolverType',get_param(model,'SolverType'), ...
            'FixedStep',get_param(model,'FixedStep'),'SimulationMode',get_param(model,'SimulationMode'), ...
            'RelTol',get_param(model,'RelTol'),'AbsTol',get_param(model,'AbsTol'));
        assert(isequal(actual_numerics.after,result.actual_numerics_after));
        result.CV_packet=Capture_HeatDriveECC_CoupledCVPacket(output,model,options,contract,folder, ...
            @Extract_HeatDriveECC_TransportBoundaryTraces);
        verify(protected,protected_sha);verify(source.model_path,source.model_sha256);
        result.protected_root_model_sha256=protected_sha;result.execution_complete=true;
        write_json(fullfile(folder,'prescribed_transport_execution.json'),result);
        clear output cleanup_model
        HeatDriveECC_ObserverContext('clear',model);
        disp(jsonencode(struct('execution_complete',true,'stop_time_s',duration,'wall_seconds',result.wall_seconds, ...
            'folder',folder,'checkpoint_saved',false,'production_recovery_allowed',false)));
    catch exception
        result.error_identifier=exception.identifier;result.error_report=getReport(exception,'extended','hyperlinks','off');
        write_json(fullfile(folder,'FAILED_DO_NOT_RESUME.json'),result);rethrow(exception);
    end
end
function verify(file,expected),assert(strcmp(file_hash(file),expected),'Changed source: %s',file);end
function hash=file_hash(file)
    f=fopen(file,'rb');assert(f>=0);cleanup=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    hash=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(file,value)
    assert(~isfile(file));f=fopen(file,'w','n','UTF-8');assert(f>=0);cleanup=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function close_libraries()
    for name={'ecc_inventory_endpoint_lib','ecc_buffer_coupled_offset_lib'}
        if bdIsLoaded(name{1}),close_system(name{1},0);end
    end
end
function restore_environment(old,oldpath),cd(old);path(oldpath);end
