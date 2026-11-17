function record=Inspect_HeatDriveECC_CommonColdTargets(repo,experiment,folder,correct_numerics)
% Inspect public target mapping/configuration only; do not integrate or save SLX.
    if nargin<4,correct_numerics=false;end
    assert(~isfolder(folder));mkdir(folder);old=pwd;oldpath=path;
    restore=onCleanup(@() restore_environment(old,oldpath));addpath(repo,fullfile(repo,'verification'));
    execution=jsondecode(fileread(fullfile(experiment,'common_expansion_execution.json')));
    design=jsondecode(fileread(execution.design_file));
    runtime=jsondecode(fileread(fullfile(design.source_epoch,'state_interface_roundtrip.json')));
    construction=jsondecode(fileread(design.construction_path));
    for k=1:numel(construction.source_components)
        c=construction.source_components(k);addpath(fileparts(c.library_path));load_system(c.library_path);
    end
    cleanup_libraries=onCleanup(@() close_libraries());
    base=load(runtime.base_workspace.path);names=fieldnames(base);
    for k=1:numel(names),assignin('base',names{k},base.(names{k}));end
    clear base
    target=load(fullfile(experiment,'cold_public_targets.mat'),'cold_public_targets');
    assignin('base','cold_public_targets',target.cold_public_targets);
    [~,model]=fileparts(execution.model_path);assert(~bdIsLoaded(model));
    cd(fileparts(execution.model_path));load_system(execution.model_path);
    cleanup_model=onCleanup(@() close_system(model,0));
    record=struct('model_path',get_param(model,'FileName'),'simulation_performed',false, ...
        'model_saved',false,'global_solver',get_param(model,'Solver'), ...
        'solver_type',get_param(model,'SolverType'),'global_fixed_step',get_param(model,'FixedStep'), ...
        'simulation_mode',get_param(model,'SimulationMode'), ...
        'operating_point_enabled',get_param(model,'SimscapeUseOperatingPoints'), ...
        'operating_point_variable',get_param(model,'SimscapeOperatingPoint'));
    if correct_numerics
        config=load(runtime.interface_contract_path,'options');
        record.actual_execution_correction=Configure_HeatDriveECC_ActualExecutionNumerics(model,config.options);
    end
    expected={'SMA/HoldPipe_001/T_I','SMA/HoldPipe_001/u_I', ...
        'SMA_PumpInletConnectingPipeVolume/T_I','SMACommonCompensator/stored_mass'};
    record.declared={};
    for k=1:numel(expected)
        r=get(target.cold_public_targets,expected{k});
        record.declared{k}=struct('path',expected{k},'class',class(r),'value',value(r.Value), ...
            'unit',char(unit(r.Value)),'priority',char(r.Priority));
    end
    declared=simscape.op.targetTable(target.cold_public_targets);
    record.declared_table_columns=declared.Properties.VariableNames;
    record.declared_table_rows=height(declared);
    record.declared_nonempty_block_paths=sum(strlength(declared.BlockPath)>0);
    node=simscape.op.OperatingPoint;node=set(node,'T_I',simscape.op.Target(303.15,'K','High'));
    parent=simscape.op.OperatingPoint;parent=set(parent,'HoldPipe_001',node);
    explicit=simscape.op.OperatingPoint;explicit=set(explicit,'SMA',parent);
    explicit_table=simscape.op.targetTable(explicit);
    record.explicit_node_example_block_paths=cellstr(explicit_table.BlockPath);
    record.explicit_node_example_variables=cellstr(explicit_table.Variable);
    f=fopen(fullfile(folder,'declared_target_tree_inspection.json'),'w','n','UTF-8');assert(f>=0);
    fprintf(f,'%s\n',jsonencode(record,'PrettyPrint',true));fclose(f);
    fprintf('DECLARED_TARGET_TABLE\n');disp(declared(1:min(6,height(declared)),:));
    if correct_numerics
        HeatDriveECC_ObserverContext('register',model,fullfile(folder,'zero_time_solver.json'));
        actual=simscape.op.create(model,'Start');
        record.inspection_phase='Start';record.zero_time_initialization_only=true;
        record.simulation_performed=true;record.dynamic_time_integrated_s=0;
    else
        actual=simscape.op.create(model,'Prestart');record.inspection_phase='Prestart';
    end
    actual_table=simscape.op.targetTable(actual);
    record.compiled_target_table_columns=actual_table.Properties.VariableNames;
    record.compiled_target_table_rows=height(actual_table);
    record.compiled={};
    for k=1:numel(expected)
        present=hasPath(actual,expected{k});row=struct('path',expected{k},'has_path',present);
        if present
            r=get(actual,expected{k});row.class=class(r);row.value=value(r.Value);
            row.unit=char(unit(r.Value));row.priority=char(r.Priority);
        end
        record.compiled{k}=row;
    end
    fprintf('MODEL_TARGET_TABLE\n');disp(actual_table(1:min(10,height(actual_table)),:));
    f=fopen(fullfile(folder,'public_target_mapping_inspection.json'),'w','n','UTF-8');assert(f>=0);
    c=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(record,'PrettyPrint',true));
    disp(jsonencode(record));
end
function restore_environment(old,oldpath),cd(old);path(oldpath);end
function close_libraries()
    for name={'ecc_inventory_endpoint_lib','ecc_buffer_coupled_offset_lib'}
        if bdIsLoaded(name{1}),close_system(name{1},0);end
    end
end
