function result=Profile_HeatDriveECC_CommonExpansionCost(repo,source_root,review_file,folder,mode)
% Factorial numerical cost probe of one cold physical model; never resume OP.
    if nargin<5,mode='factorial';end
    assert(ismember(mode,{'factorial','block_profile','accelerator_check','classic_accelerator_check'}));
    duration=.2;if ~strcmp(mode,'factorial'),duration=.35;end
    classic=strcmp(mode,'classic_accelerator_check');
    execution_mode='normal';if ismember(mode,{'accelerator_check','classic_accelerator_check'}),execution_mode='accelerator';end
    assert(~isfolder(folder));mkdir(folder);
    old=pwd;old_path=path;restore=onCleanup(@() restore_environment(old,old_path));
    addpath(repo,fullfile(repo,'verification'));
    review=jsondecode(fileread(review_file));
    verify(review_file,'30301CD300024BF769ACEF96C6D7E3E4C6F579E71DE5AC7D32B33572B9783671');
    assert(review.bounded_diagnostic_C2_pass && ~review.long_chain_seed_eligible && ...
        ~review.production_recovery_allowed && review.stop_time_s==20);
    execution_file=fullfile(source_root,'common_expansion_execution.json');
    execution=jsondecode(fileread(execution_file));
    assert(execution.execution_complete && ~execution.checkpoint_saved && ~execution.complete_OP_imported);
    verify(execution_file,'8397468C165A9B1BF74AC9AC3F4787CE12CF029605FF103B705D8F18C3439051');
    verify(execution.model_path,execution.model_sha256);
    verify(execution.design_file,execution.design_sha256);
    design=jsondecode(fileread(execution.design_file));
    runtime_file=fullfile(design.source_epoch,'state_interface_roundtrip.json');
    verify(runtime_file,design.source_runtime_sha256);runtime=jsondecode(fileread(runtime_file));
    verify(runtime.base_workspace.path,runtime.base_workspace.sha256);
    for k=1:numel(runtime.loaded_project_sources)
        row=runtime.loaded_project_sources(k);verify(row.path,row.sha256);
    end
    verify(design.construction_path,design.construction_sha256);
    construction=jsondecode(fileread(design.construction_path));
    for k=1:numel(construction.source_components)
        row=construction.source_components(k);verify(row.path,row.sha256);
        verify(row.library_path,row.library_sha256);addpath(fileparts(row.library_path));load_system(row.library_path);
    end
    cleanup_libraries=onCleanup(@() close_libraries());
    for entry={'contract','tl_topology','thermal_topology'}
        role=entry{1};name=['CV_' role '.json'];if strcmp(role,'contract'),name='CV_contract.json';end
        verify(fullfile(source_root,name),execution.CV_packet.contract_file_sha256.(role));
    end
    verify(fullfile(source_root,'CV_options.mat'),execution.CV_packet.options_sha256);
    verify(fullfile(source_root,'cold_public_targets.json'),execution.cold_targets_sha256);
    Test_HeatDriveECC_CostPhysicalContract(fullfile(source_root,'CV_contract.json'));
    raw_contract=Read_HeatDriveECC_CostPhysicalContract(fullfile(source_root,'CV_contract.json'));
    target_spec=jsondecode(fileread(fullfile(source_root,'cold_public_targets.json')));
    assert(~target_spec.has_private_data && target_spec.source_time_s==0 && numel(target_spec.targets)==158);
    numerical_source=jsondecode(fileread(fullfile(source_root,'numerical_solver_contract.json')));
    verify(fullfile(source_root,'numerical_solver_contract.json'),execution.numerical_solver_contract_sha256);
    config=load(fullfile(source_root,'CV_options.mat'),'options');
    settings=struct('name',{'ode3_tight','ode3_inherited','ode23t_inherited','ode23t_tight'}, ...
        'solver',{'ode3','ode3','ode23t','ode23t'},'consistency',{'local_tight','inherited','inherited','local_tight'});
    if ~strcmp(mode,'factorial'),settings=settings(2);end
    generation=Simulink.fileGenControl('getConfig');
    cleanup_generation=onCleanup(@() Simulink.fileGenControl('setConfig','config',generation));
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');protected_sha=file_hash(protected);
    result=struct('schema','heatdrive_ecc_common_expansion_factorial_cost_v1', ...
        'execution_complete',false,'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'source_execution_path',execution_file,'source_execution_sha256',file_hash(execution_file), ...
        'source_review_path',review_file,'source_review_sha256',file_hash(review_file), ...
        'source_runtime_path',runtime_file,'source_runtime_sha256',file_hash(runtime_file), ...
        'mode',mode,'stop_time_s',duration,'start_time_s',0,'profiles',settings,'cases',{{}}, ...
        'physical_or_controller_parameters_changed',false,'old_complete_OP_loaded',false, ...
        'checkpoint_or_full_state_history_saved',false,'production_recovery_allowed',false, ...
        'all_mechanism_gates_evaluated',false,'outer_solve_eligible',false,'Table4_reproduction_claim',false);
    if classic
        prior_classic=get_param(0,'GlobalUseClassicAccelMode');
        cleanup_classic=onCleanup(@() set_param(0,'GlobalUseClassicAccelMode',prior_classic));
        set_param(0,'GlobalUseClassicAccelMode','on');
        assert(strcmp(get_param(0,'GlobalUseClassicAccelMode'),'on'));
        result.classic_environment=struct('process_pid',feature('getpid'), ...
            'GlobalUseClassicAccelMode_before',prior_classic,'GlobalUseClassicAccelMode_during','on', ...
            'only_this_fresh_MATLAB_process_affected',true,'compiler_optimization_requested','on');
    end
    write_json(fullfile(folder,'cost_probe_plan.json'),result);
    try
        for k=1:numel(settings)
            study=settings(k);arm=fullfile(folder,study.name);mkdir(arm);
            Simulink.fileGenControl('set','CacheFolder',fullfile(arm,'cache'), ...
                'CodeGenFolder',fullfile(arm,'codegen'),'createDir',true);
            base=load(runtime.base_workspace.path);names=fieldnames(base);
            for j=1:numel(names)
                v=base.(names{j});assert(~isa(v,'Simulink.op.ModelOperatingPoint') && ~isa(v,'Simulink.SimulationOutput'));
                if isa(v,'simscape.op.OperatingPoint'),assert(~hasPrivateData(v));end
                assignin('base',names{j},v);
            end
            clear base v
            options=config.options;model=options.model_name;
            isolated=fullfile(arm,'heatdrive_ecc_coupled_se21.slx');copyfile(execution.model_path,isolated);
            assert(~bdIsLoaded(model));cd(arm);load_system(isolated);cleanup_model=onCleanup(@() close_system(model,0));
            assert(strcmpi(char(java.io.File(get_param(model,'FileName')).getCanonicalPath()), ...
                char(java.io.File(isolated).getCanonicalPath())));
            set_param(model,'LoadInitialState','off','SaveState','off','SaveFinalState','off','SaveOperatingPoint','off', ...
                'StartTime','0','StopTime',num2str(duration,17),'Solver',study.solver,'FixedStep','0.001', ...
                'SimulationMode',execution_mode,'FastRestart','off','ReturnWorkspaceOutputs','on');
            if strcmp(mode,'block_profile'),set_param(model,'Profile','on');end
            if classic,set_param(model,'SimCompilerOptimization','on');end
            solver=find_system(model,'LookUnderMasks','all','FollowLinks','on','MaskType','Solver Configuration');
            assert(isscalar(solver));solver=solver{1};
            changed={'ConsistencyTolSource','ConsistencyAbsTol','ConsistencyRelTol','ResidualTolerance'};
            requested=numerical_source.after;if strcmp(study.consistency,'inherited'),requested=numerical_source.before;end
            for j=1:numel(changed),set_param(solver,changed{j},requested.(changed{j}));end
            point=simscape.op.OperatingPoint;
            for j=1:numel(target_spec.targets)
                t=target_spec.targets(j);assert(t.source_time_s==0);
                point=set(point,t.path,simscape.op.Target(t.value,t.unit,t.priority));
            end
            assert(~hasPrivateData(point));assignin('base','cold_public_targets',point);
            set_param(model,'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
            before=snapshot(model,solver);
            assert(strcmp(before.UseLocalSolver,'on') && ...
                strcmp(before.LocalSolverChoice,'NE_BACKWARD_EULER_ADVANCER') && ...
                str2double(before.LocalSolverSampleTime)==.001 && strcmp(before.DoFixedCost,'off'));
            assert(strcmp(before.global_Solver,study.solver) && strcmp(before.global_SimulationMode,execution_mode));
            options.simulation.solver=study.solver;options.simulation.mode=execution_mode;
            options.simulation.stop_time_s=duration;
            options.model_path=isolated;options.outputs_dir=arm;options.report_path=fullfile(arm,'diagnostic_report.txt');
            assignin('base','EIGHTH_ROUND_OPTIONS',options);
            contract=raw_contract;
            observed_counts=[numel(find_system(model,'LookUnderMasks','all','FollowLinks','on','MaskType','Pipe (TL)')), ...
                numel(contract.endpoint_buffer_paths),numel(contract.endpoint_chamber_paths), ...
                numel(find_system(model,'LookUnderMasks','all','FollowLinks','on','MaskType','Thermal Mass'))];
            assert(isequal(observed_counts,contract.type_counts) && ...
                all(cellfun(@(p)getSimulinkBlockHandle(p)>0,contract.storage_paths)), ...
                'The declared physical storage coverage must match before simulation.');
            contract.tl_topology=Export_HeatDriveECC_TLConnectivity(model);
            contract.thermal_topology=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
            contract.actual_execution_numerics=before;contract.numerical_solver_contract=struct('profile',study,'actual',before);
            contract.cost_probe_is_not_source_C2_numerical_qualification=true;
            write_json(fullfile(arm,'CV_contract.json'),rmfield(contract,{'tl_topology','thermal_topology'}));
            write_json(fullfile(arm,'CV_tl_topology.json'),contract.tl_topology);
            write_json(fullfile(arm,'CV_thermal_topology.json'),contract.thermal_topology);
            contract.capture_file_sha256=struct('contract',file_hash(fullfile(arm,'CV_contract.json')), ...
                'tl_topology',file_hash(fullfile(arm,'CV_tl_topology.json')), ...
                'thermal_topology',file_hash(fullfile(arm,'CV_thermal_topology.json')));
            write_json(fullfile(arm,'public_cold_targets.json'),target_spec);
            save_system(model,isolated);
            HeatDriveECC_ObserverContext('register',model,fullfile(arm,'solver_time.json'));
            input=Simulink.SimulationInput(model).setVariable('cold_public_targets',point);
            wall=tic;cpu=cputime;output=sim(input.setModelParameter('CaptureErrors','on'));
            elapsed=toc(wall);elapsed_cpu=cputime-cpu;
            assert(isempty(output.ErrorMessage),'Numerical cost probe failed: %s',output.ErrorMessage);
            after=snapshot(model,solver);assert(isequal(before,after));
            metadata=output.SimulationMetadata;timing=metadata.TimingInfo;
            assert(strcmp(metadata.ExecutionInfo.StopEvent,'ReachedStopTime'));
            timings=struct('initialization_wall_s',timing.InitializationElapsedWallTime, ...
                'execution_wall_s',timing.ExecutionElapsedWallTime,'termination_wall_s',timing.TerminationElapsedWallTime, ...
                'total_wall_s',timing.TotalElapsedWallTime,'sim_call_wall_s',elapsed,'sim_call_cpu_s',elapsed_cpu);
            write_json(fullfile(arm,'simulation_timing_before_capture.json'),struct('timing',timings, ...
                'actual_numerics_before',before,'actual_numerics_after',after,'capture_complete',false, ...
                'stop_event',metadata.ExecutionInfo.StopEvent,'production_recovery_allowed',false));
            if strcmp(mode,'block_profile')
                block_profile=Export_HeatDriveECC_BlockCostProfile(output);
                write_json(fullfile(arm,'block_cost_profile.json'),block_profile);
            end
            if classic
                assert(strcmp(get_param(0,'GlobalUseClassicAccelMode'),'on'));
                binaries=dir(fullfile(arm,'**','*.mexw64'));assert(~isempty(binaries),'No classic accelerator MEX generated.');
                assert(any(contains({binaries.name},[model '_acc'])),'No compiled model accelerator engine found.');
                generated={};
                for j=1:numel(binaries)
                    binary=fullfile(binaries(j).folder,binaries(j).name);
                    generated{end+1}=struct('path',binary,'bytes',binaries(j).bytes,'sha256',file_hash(binary)); %#ok<AGROW>
                end
                write_json(fullfile(arm,'classic_generated_artifacts.json'),struct('compiled_MEX_artifacts',{generated}));
            end
            capture=Capture_HeatDriveECC_CoupledCVPacket(output,model,options,contract,arm);
            row=struct('profile',study,'model_path',isolated,'model_sha256',file_hash(isolated), ...
                'actual_numerics_before',before,'actual_numerics_after',after,'timing',timings, ...
                'simulation_metadata_solver',metadata.ModelInfo.SolverInfo,'CV_packet',capture, ...
                'public_cold_targets_sha256',file_hash(fullfile(arm,'public_cold_targets.json')), ...
                'no_physical_state_imported',true,'production_recovery_allowed',false);
            if classic,row.compiled_MEX_artifacts=generated;end
            if strcmp(mode,'block_profile')
                row.block_cost_profile_sha256=file_hash(fullfile(arm,'block_cost_profile.json'));
                row.block_profile_exporter_sha256=file_hash(fullfile(repo,'verification','Export_HeatDriveECC_BlockCostProfile.m'));
            end
            result.cases{end+1}=row;write_json(fullfile(arm,'case_complete.json'),row);
            write_json(fullfile(folder,'cost_probe_progress.json'),result);
            clear output cleanup_model
            HeatDriveECC_ObserverContext('clear',model);
        end
        verify(execution.model_path,execution.model_sha256);verify(protected,protected_sha);
        if classic
            clear cleanup_classic
            result.classic_environment.GlobalUseClassicAccelMode_after=get_param(0,'GlobalUseClassicAccelMode');
            assert(strcmp(result.classic_environment.GlobalUseClassicAccelMode_after,prior_classic));
        end
        result.execution_complete=true;result.protected_root_model_sha256=protected_sha;
        write_json(fullfile(folder,'cost_probe_execution.json'),result);
        disp(jsonencode(struct('execution_complete',true,'completed_cases',numel(result.cases),'folder',folder, ...
            'checkpoint_saved',false,'production_recovery_allowed',false)));
    catch exception
        result.error_identifier=exception.identifier;result.error_report=getReport(exception,'extended','hyperlinks','off');
        write_json(fullfile(folder,'FAILED_DO_NOT_RESUME.json'),result);rethrow(exception);
    end
end
function value=snapshot(model,solver)
    fields={'UseLocalSolver','LocalSolverChoice','LocalSolverSampleTime','DoFixedCost','ConsistencySolver', ...
        'ConsistencyTolSource','ConsistencyAbsTol','ConsistencyRelTol','ResidualTolerance','ConsistencyTolFactor','DoDC'};
    value=struct();for k=1:numel(fields),value.(fields{k})=get_param(solver,fields{k});end
    fields={'Solver','SolverType','FixedStep','RelTol','AbsTol','MaxStep','SimulationMode','SimCompilerOptimization'};
    for k=1:numel(fields),value.(['global_' fields{k}])=get_param(model,fields{k});end
end
function verify(file,expected),assert(strcmp(file_hash(file),expected),'Frozen input changed: %s',file);end
function hash=file_hash(file)
    d=java.security.MessageDigest.getInstance('SHA-256');fid=fopen(file,'rb');assert(fid>=0);
    close_file=onCleanup(@() fclose(fid));while ~feof(fid),d.update(fread(fid,8*1024*1024,'*uint8'));end
    hash=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(file,value)
    fid=fopen(file,'w','n','UTF-8');assert(fid>=0);close_file=onCleanup(@() fclose(fid));
    fprintf(fid,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function restore_environment(old,old_path),cd(old);path(old_path);end
function close_libraries()
    for name={'ecc_inventory_endpoint_lib','ecc_buffer_coupled_offset_lib'}
        if bdIsLoaded(name{1}),close_system(name{1},0);end
    end
end
