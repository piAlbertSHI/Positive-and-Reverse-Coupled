function r=Run_HeatDriveECC_SMAPlacementNative(repo,input_file,digest,python)
% One native cold cycle on an isolated, volume-matched connector layout.
    b=read_verified(input_file,digest);
    root=fileparts(input_file);assert(~isfile(fullfile(root,'execution.json')));
    v=fullfile(repo,'verification');addpath(repo,v);cd(root);
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    gen=Simulink.fileGenControl('getConfig');
    clean_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
        'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
    r=struct('schema','ecc_sma_connector_native_execution_v1','input_sha256',digest, ...
        'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'collector_sha256',file_hash(fullfile(v,'Capture_HeatDriveECC_SECyclePackets.m')), ...
        'pid',feature('getpid'),'window_s',[0 10],'simulation_calls',0, ...
        'collection_complete',false,'physics_completed',false,'complete_state_imported_or_saved',false, ...
        'restart_eligible',false,'table4_eligible',false,'failure','');
    try
        assert(strcmp(version('-release'),'2025b') && strcmp(b.schema,'ecc_sma_connector_native_inputs_v1'));
        e=read_verified(b.original_execution.path,b.original_execution.sha256);
        p=read_verified(b.plan.path,b.plan.sha256);
        ref=read_verified(b.reference.path,b.reference.sha256);
        s=read_verified(b.program.path,b.program.sha256);
        verify(b.chamber_source.path,b.chamber_source.sha256);
        verify(p.original_model.path,p.original_model.sha256);
        [~,model]=fileparts(p.original_model.path);assert(~bdIsLoaded(model));
        copy=fullfile(root,[model '.slx']);assert(~isfile(copy));
        r.reused_unintegrated_model=isfield(b,'unintegrated_model');
        template=p.original_model;if r.reused_unintegrated_model,template=b.unintegrated_model;end
        verify(template.path,template.sha256);copyfile(template.path,copy);verify(copy,template.sha256);
        library=e.sealed_component_library;
        verify(library.path,library.sha256);addpath(fileparts(library.path));load_system(library.path);
        Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,copy,root);
        load_system(copy);clean_model=onCleanup(@() close_system(model,0));
        assert(strcmpi(get_param(model,'FileName'),char(java.io.File(copy).getCanonicalPath())));
        r.commands=Read_HeatDriveECC_SMARoutedCommands(model,ref.two_cycle_program.existing_input_horizons_s);
        r.numerics=Configure_HeatDriveECC_NativeConsistencyProbe(model,'inherited');
        r.pump_power_spec=get_param([model '/SMA Pressure Source (TL)'],'power_spec');
        assert(isequaln(r.commands,e.commands) && isequaln(r.numerics.after,e.numerics.after) && ...
            isequaln(r.numerics.before,e.numerics.before) && isempty(r.numerics.changed_parameters) && ...
            strcmp(r.pump_power_spec,e.pump_power_spec) && strcmp(get_param(model,'StartTime'),'0') && ...
            strcmp(get_param(model,'SimscapeOperatingPoint'),'cold_public_targets'));
        for key={'LoadInitialState','SaveState','SaveFinalState','SaveOperatingPoint'}
            assert(strcmp(get_param(model,key{1}),'off'),'The cold discriminator may not transfer a state.');
        end
        if ~r.reused_unintegrated_model
            apply_root_wires(model,b);
            for k=1:numel(b.chambers)
                row=b.chambers(k);assert(strcmp(get_param(row.path,'SourceFile'),b.chamber_source_name));
                set_param(row.path,'volume',row.volume_expression,'volume_unit','m^3');
            end
            save_system(model,copy);
        end
        t=Export_HeatDriveECC_TLConnectivity(model);
        h=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
        r.topology=write_record(fullfile(root,'liquid_topology.json'),t);
        r.thermal_topology=write_record(fullfile(root,'thermal_topology.json'),h);
        r.model=struct('path',copy,'sha256',file_hash(copy));
        [r.control_volumes,r.retained_public_targets]=inventory(e,b);
        r.rate_limited=e.rate_limited;
        s.workspace_signals=[s.workspace_signals(:);{e.return_observation};{b.taps.signal}.'];
        point=simscape.op.OperatingPoint;
        for target=r.retained_public_targets(:).'
            point=set(point,target.path,simscape.op.Target(target.value,target.unit,target.priority));
        end
        assert(~hasPrivateData(point));
        assignin('base','cold_public_targets',point);
        m=write_record(fullfile(root,'preintegration_registry.json'),r);
        args={python,fullfile(v,'Run_HeatDriveECC_SMAPlacementNative.py'),input_file,digest,m.path,m.sha256};
        assert(~any(cellfun(@(x)any(contains(x,{'"','%','!',newline,char(13)})),args)));
        command=sprintf('"%s" "%s" --native-inputs "%s" "%s" --preflight "%s" "%s"',args{:});
        [code,message]=system(command);
        assert(code==0 && contains(message,'NATIVE_PLACEMENT_PREFLIGHT_PASSED'),'%s',message);
        r.independent_preflight_pass=true;
        HeatDriveECC_ObserverContext('register',model,fullfile(root,'solver_time.json'));
        obs=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
        in=Simulink.SimulationInput(model).setVariable('cold_public_targets',point) ...
            .setModelParameter('StopTime','10','CaptureErrors','on');
        r.simulation_calls=1;
        fprintf('SCIENTIFIC_SEGMENT_START native_connector_placement=0..10 s\n');
        timer=tic;out=sim(in);r.sim_wall_s=toc(timer);
        r.solver_event=out.SimulationMetadata.ExecutionInfo.StopEvent;r.sim_error=out.ErrorMessage;
        r.physics_completed=strcmp(r.solver_event,'ReachedStopTime') && isempty(r.sim_error);
        if ismember('simlog',out.who)
            [r.packets,r.boundary,r.capture_issues]=Capture_HeatDriveECC_SECyclePackets(out,model,s,r,t,h,root);
        end
        r.collection_complete=r.physics_completed && isfield(r,'packets') && ...
            numel(fieldnames(r.packets))==4 && isempty(r.capture_issues);
        verify(copy,r.model.sha256);verify(p.original_model.path,p.original_model.sha256);
        clear obs out
        assert(r.collection_complete,'Incomplete integration or observation collection.');
    catch problem
        r.failure=getReport(problem,'extended','hyperlinks','off');
    end
    a=write_record(fullfile(root,'execution.json'),r);
    fprintf('FINAL_JSON=%s\n',jsonencode(a));
    assert(r.collection_complete && isempty(r.failure),'HeatDriveECC:PlacementIncomplete','%s',r.failure);
end

function apply_root_wires(model,b)
    before=Export_HeatDriveECC_TLConnectivity(model);
    vertices=before.vertices;if isstruct(vertices),vertices=num2cell(vertices);end
    keys=cellfun(@(x)x.key,vertices,'UniformOutput',false);
    values=cellfun(@(x)x.handle,vertices);
    handles=containers.Map(keys,values);
    scratch='ecc_placement_port_map';assert(~bdIsLoaded(scratch));new_system(scratch);
    clean=onCleanup(@() close_system(scratch,0));
    for k=1:numel(b.chambers)
        row=b.chambers(k);
        if strcmp(row.path,row.parent),continue;end
        pos=get_param(row.parent,'Position')+[160*k 220 160*k 220];
        add_block(row.parent,row.path,'Position',pos);
        map_ports(handles,row.path,scratch);
    end
    base=[model '/Diagnostic_sma_Pressure_a'];
    for k=1:numel(b.taps)
        row=b.taps(k);pos=[210*k 1160 210*k+70 1210];
        add_block([base 'Sensor'],row.sensor_path,'Position',pos);
        add_block([base 'PS'],row.converter_path,'Position',pos+[0 105 0 105]);
        add_block([model '/ToWorkspace_Diagnostic_sma_Pressure_a'],row.sink_path, ...
            'Position',pos+[0 195 0 195],'VariableName',row.signal);
        map_ports(handles,row.sensor_path,scratch);
        x=get_param(row.sensor_path,'PortHandles');y=get_param(row.converter_path,'PortHandles');
        z=get_param(row.sink_path,'PortHandles');assert(isscalar(x.RConn) && isscalar(y.LConn));
        add_line(model,x.RConn,y.LConn,'autorouting','on');
        add_line(model,y.Outport,z.Inport,'autorouting','on');
    end
    for k=1:numel(b.previous_root_nets)
        terminals=ports(handles,b.previous_root_nets(k).ports);
        for port=terminals
            line=get_param(port,'Line');if line<0,continue;end
            parent=get_param(line,'LineParent');
            while parent>0,line=parent;parent=get_param(line,'LineParent');end
            delete_line(line);
        end
        assert(all(arrayfun(@(x)get_param(x,'Line')<0,terminals)));
    end
    for k=1:numel(b.target_root_nets)
        terminals=ports(handles,b.target_root_nets(k).ports);
        for j=2:numel(terminals),add_line(model,terminals(1),terminals(j),'autorouting','on');end
    end
end

function h=ports(mapping,keys)
    h=cellfun(@(s)mapping(s),keys);h=h(:).';
end

function map_ports(mapping,path,scratch)
    rows=Map_HeatDriveECC_PhysicalPortHandles(path,scratch,'foundation.thermal_liquid.thermal_liquid');
    for k=1:numel(rows),mapping([path ':' rows{k}.name])=rows{k}.handle;end
end

function [c,targets]=inventory(e,b)
    c=e.control_volumes;x=c.storage_blocks;if isstruct(x),x=num2cell(x);end
    x=x(:);prior=x;
    targets=e.retained_public_targets;
    for k=1:numel(b.chambers)
        spec=b.chambers(k);
        j=find(cellfun(@(x)strcmp(x.block_path,spec.parent),prior));assert(isscalar(j));
        row=prior{j};row.block_path=spec.path;
        row.mask_parameters.volume.expression=spec.volume_expression;
        row.mask_parameters.volume.value=spec.volume_m3;
        q=e.retained_public_targets(strcmp({e.retained_public_targets.block_path},spec.parent));
        assert(numel(q)==4 && all([q.source_time_s]==0));
        for t=1:numel(q)
            q(t).path=[extractAfter(spec.path,'/') '/' q(t).state_name];
            q(t).block_path=spec.path;
            if ismember(q(t).state_name,{'stored_mass','stored_energy'})
                q(t).value=spec.fraction*q(t).value;
            end
        end
        if strcmp(spec.path,spec.parent)
            x{j}=row;
            targets(strcmp({targets.block_path},spec.parent))=q;
        else
            x{end+1}=row; %#ok<AGROW>
            targets=[targets(:);q(:)]; %#ok<AGROW>
            c.endpoint_chamber_paths=[c.endpoint_chamber_paths(:);{spec.path}];
            c.type_counts(3)=c.type_counts(3)+1;
        end
    end
    c.storage_blocks=x;c.storage_paths=sort(cellfun(@(z)z.block_path,x,'UniformOutput',false));
    assert(numel(x)==100 && numel(targets)==162 && numel(c.endpoint_chamber_paths)==8);
end

function a=write_record(path,row)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);
    cl=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(row,'PrettyPrint',true));clear cl
    a=struct('path',path,'sha256',file_hash(path));
end

function r=read_verified(path,digest),verify(path,digest);r=jsondecode(fileread(path));end
function verify(path,digest),assert(strcmp(file_hash(path),digest),'Changed input: %s',path);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0,'Cannot open %s',path);cl=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
