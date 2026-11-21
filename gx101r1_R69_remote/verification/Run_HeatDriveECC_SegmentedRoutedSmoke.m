function result=Run_HeatDriveECC_SegmentedRoutedSmoke(repo,c2_input,c2_input_sha,segmented_library,segmented_sha,output_root,stop_s)
% Short real-model smoke run for the runner-bound segmented routed library.
assert(strcmp(version('-release'),'2025b'));
repo=char(repo);c2_input=char(c2_input);output_root=char(output_root);
assert(isfolder(fullfile(repo,'verification')), ...
    'repo must be the gx101r1_R69_remote repository root.');
assert(~isfolder(output_root) && stop_s>0 && stop_s<=0.5, ...
    'The smoke output root must not exist and stop time must be in (0, 0.5].');
verify(c2_input,c2_input_sha);b=jsondecode(fileread(c2_input));
result=struct('schema','ecc_sma_segmented_routed_smoke_execution_v1', ...
    'input_sha256',upper(char(c2_input_sha)),'simulation_calls',0, ...
    'state_imported',false,'operating_point_written',false,'complete',false, ...
    'production_recovery_allowed',false,'long_run_allowed',false,'table4_eligible',false, ...
    'stop_time_s',stop_s,'failure','');
mkdir(output_root);v=fullfile(repo,'verification');cd(output_root);
try
    template=b.source_model;if isfield(b,'staged_model'),template=b.staged_model;end
    verify(template.path,template.sha256);target=fullfile(output_root,'heatdrive_ecc_coupled_se21.slx');
    copyfile(template.path,target);verify(target,template.sha256);
    s=read_json(b.program.path);ref=read_json(b.reference.path);
    override=struct('path',segmented_library,'sha256',upper(char(segmented_sha)), ...
        'original_path',b.routed_library.path);
    verify(segmented_library,segmented_sha);
    Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,target,output_root,override);
    if isfield(b,'staged_library')
        verify(b.staged_library.path,b.staged_library.sha256);
        addpath(fileparts(b.staged_library.path),'-begin');load_system(b.staged_library.path);
    end
    load_system(target);[~,model]=fileparts(target);
    for name={'SMA_SHEX_RoutedInventory','SMA_HHEX_RoutedInventory'}
        p=[model '/' name{1}];assert(strcmp(get_param(p,'BlockType'),'SimscapeBlock'));
        assert(strcmp(get_param(p,'ComponentPath'),'ecc_sma_routed.routed_inventory'));
    end
    Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
    src=read_verified(b.source_execution.path,b.source_execution.sha256);
    point=simscape.op.OperatingPoint;
    targets=src.retained_public_targets;
    if isstruct(targets),targets=num2cell(targets);end
    assert(numel(targets)==162);
    for q=targets(:).'
        point=set(point,q{1}.path,simscape.op.Target(q{1}.value,q{1}.unit,q{1}.priority));
    end
    assert(~hasPrivateData(point));assignin('base','cold_public_targets',point);
    in=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
        .setModelParameter('StopTime',num2str(stop_s,'%.17g'),'CaptureErrors','on', ...
        'LoadInitialState','off','SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
    result.simulation_calls=1;timer=tic;out=sim(in);result.sim_wall_s=toc(timer);
    result.solver_event=out.SimulationMetadata.ExecutionInfo.StopEvent;result.sim_error=out.ErrorMessage;
    result.physics_completed=strcmp(result.solver_event,'ReachedStopTime') && isempty(result.sim_error);
    assert(result.physics_completed,'%s',result.sim_error);
    assert(ismember('simlog',out.who));
    traces={};selected={
        [model '/SMA_SHEX_RoutedInventory'],{'p_I','T_I','stored_mass','stored_energy','mass_offset','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'};
        [model '/SMA_HHEX_RoutedInventory'],{'p_I','T_I','stored_mass','stored_energy','mass_offset','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'}};
    summary=cell(1,size(selected,1));
    for k=1:size(selected,1)
        node=simscape.logging.findNode(out.simlog,selected{k,1});assert(~isempty(node));
        rows={};
        for leaf=selected{k,2}
            [t,y,u]=Read_HeatDriveECC_NativeSeries(node.child(leaf{1}));
            rows{end+1}=trace(selected{k,1},leaf{1},u,t,y); %#ok<AGROW>
            if strcmp(leaf{1},'stored_mass'),m=y(:);end
            if strcmp(leaf{1},'stored_energy'),e=y(:);end
            if strcmp(leaf{1},'mdot_A'),qA=y(:);end
            if strcmp(leaf{1},'mdot_B'),qB=y(:);end
        end
        traces=[traces,rows]; %#ok<AGROW>
        summary{k}=struct('path',selected{k,1},'samples',numel(t), ...
            'time_s',[double(t(1)),double(t(end))], ...
            'mass_change_kg',double(m(end)-m(1)),'energy_change_J',double(e(end)-e(1)), ...
            'max_abs_mdot_A_kg_s',max(abs(qA)),'max_abs_mdot_B_kg_s',max(abs(qB)));
    end
    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
    observation=fullfile(output_root,'segmented_routed_smoke_observations.mat');save(observation,'packet','-v7');
    result.observation=artifact(observation);result.routed_summary={summary};
    result.component_library=artifact(segmented_library);result.target_model=artifact(target);
    result.complete=true;
    close_system(model,0);if bdIsLoaded('ecc_sma_routed_lib'),close_system('ecc_sma_routed_lib',0);end
catch err
    result.failure=getReport(err,'extended','hyperlinks','off');
end
write_json(fullfile(output_root,'execution.json'),result);
fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',fullfile(output_root,'execution.json'), ...
    'sha256',file_hash(fullfile(output_root,'execution.json')),'completed',result.complete)));
assert(result.complete,'%s',result.failure);
end

function r=read_json(path),r=jsondecode(fileread(path));end
function r=read_verified(path,digest),verify(path,digest);r=jsondecode(fileread(path));end
function verify(path,digest),assert(strcmp(file_hash(path),upper(char(digest))));end
function r=trace(path,key,unit,t,y)
r=struct('block_path',path,'state_name',key,'unit',unit,'time_s',t(:),'values',y(:), ...
    'channel_count',1);
end
function r=artifact(path),r=struct('path',path,'sha256',file_hash(path));end
function h=file_hash(path)
f=fopen(path,'rb');assert(f>=0);c=onCleanup(@()fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear c
end
function write_json(path,x)
f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@()fclose(f));fprintf(f,'%s\n',jsonencode(x,'PrettyPrint',true));clear c
end
