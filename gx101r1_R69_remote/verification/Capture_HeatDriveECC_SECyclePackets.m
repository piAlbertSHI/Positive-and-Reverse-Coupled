function [packets,boundary,errors]=Capture_HeatDriveECC_SECyclePackets(out,model,spec,inventory,tl,thermal,folder,writer)
% Use the same named native channels for continuous and restored trajectories.
    if nargin<8,writer=@save_packet;end
    packets=struct();boundary=struct();errors={};
    if ~ismember('simlog',out.who),return;end
    for name={'drive','workspace','sources','storage'}
        try
            switch name{1}
                case 'drive',traces=drive_traces(out.simlog,model,isfield(inventory,'rate_limited'));
                case 'workspace',traces=public_outputs(out,model,spec.workspace_signals);
                case 'sources'
                    [traces,registry]=source_traces(out.simlog,tl,thermal);
                    path=fullfile(folder,'boundary_registry.json');
                    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);cl=onCleanup(@() fclose(f));
                    fprintf(f,'%s\n',jsonencode(registry,'PrettyPrint',true));clear cl
                    boundary=struct('path',path,'sha256',file_hash(path));
                case 'storage',traces=storage_traces(out.simlog,model,inventory.control_volumes,inventory.retained_public_targets);
            end
            path=fullfile(folder,[name{1} '_observations.mat']);
            packets.(name{1})=writer(path,traces,name{1});clear traces
        catch failure
            errors{end+1}=struct('group',name{1},'error',getReport(failure,'extended','hyperlinks','off')); %#ok<AGROW>
        end
    end
end

function receipt=save_packet(path,traces,~)
    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
    assert(~isfile(path));save(path,'packet','-v7');
    receipt=struct('path',path,'sha256',file_hash(path),'columns',numel(traces));
end

function traces=storage_traces(log,model,c,targets)
    % jsondecode returns column vectors; the unchanged inventory audit expects rows.
    c.type_names=c.type_names(:).';c.type_counts=c.type_counts(:).';
    raw=Extract_HeatDriveECC_NativeStorageTraces(log,model,false,c.endpoint_chamber_paths,c.endpoint_buffer_paths,c);
    leaves={'T','Q','T_I','p_I','rho_I','u_I','h_I','stored_mass','stored_energy','volume','mass','Q_H'};
    target_fields=unique({targets.state_name});
    extra_paths={};if isfield(c,'routed_stock_paths'),extra_paths=c.routed_stock_paths;end
    extra_leaves={'wall_offset','wall_load_energy','fluid_energy','auxiliary_energy'};
    traces=raw(cellfun(@(r)ismember(r.state_name,leaves) || ismember(r.state_name,target_fields) || ...
        (ismember(r.block_path,extra_paths) && ismember(r.state_name,extra_leaves)) || ...
        startsWith(r.state_name,{'Phi_','mdot_'}),raw));
end
function [traces,registry]=source_traces(log,tl,thermal)
    a=tl.blocks(:);b=thermal.blocks(:);
    if isstruct(a),a=num2cell(a);end
    if isstruct(b),b=num2cell(b);end
    blocks=[a;b];seen={};items={};traces={};
    types={'foundation.thermal_liquid.sources.pressure_source', ...
        'foundation.thermal.sources.temperature','foundation.thermal.sources.controlled_heat_flow'};
    for i=1:numel(blocks)
        b=blocks{i};path=b.block_path;
        if ~ismember(b.source_file,types) || ismember(path,seen),continue;end
        seen{end+1}=path; %#ok<AGROW>
        params=struct();names={'Q'};
        if strcmp(b.source_file,types{1})
            params.power_spec=get_param(path,'power_spec');names={'power','q_A','Phi_A','Phi_B','mdot_A','mdot_B'};
        end
        items{end+1}=struct('block_path',path,'source_file',b.source_file,'parameters',params); %#ok<AGROW>
        traces=[traces,node_traces(log,path,names)]; %#ok<AGROW>
    end
    assert(numel(items)==47 && sum(cellfun(@(b)strcmp(b.source_file,types{1}),items))==1);
    registry=struct('source_count',numel(items),'blocks',{items});
end
function traces=drive_traces(log,model,rate_limited)
    piston={'x','v','effort'};
    names={'p_','T_','volume_','cylinder_','elastic_volume_','rho_','u_','stored_mass_', ...
        'mass_offset_','stored_energy_','mdot_','Phi_','Q_','work_','face_rho_','elastic_energy_','fluid_energy_','auxiliary_energy_'};
    if rate_limited,names=[names,{'wall_offset_','spring_pressure_','wall_rate_','damping_power_'}];end
    for side={'A','B'},piston=[piston,cellfun(@(n)[n side{1}],names,'UniformOutput',false)];end %#ok<AGROW>
    openings=arrayfun(@(k)sprintf('opening%d',k),1:6,'UniformOutput',false);
    traces=[node_traces(log,[model '/SE_CompliantSharedPiston'],piston), ...
        node_traces(log,[model '/SE_SharedMechanicalDrive'],[{'f','v','requested_speed'},openings])];
end
function r=node_traces(log,path,names)
    node=simscape.logging.findNode(log,path);assert(~isempty(node),'Missing native node: %s',path);
    r=cell(1,numel(names));
    for k=1:numel(names)
        name=names{k};[t,y,unit]=Read_HeatDriveECC_NativeSeries(node.child(name));
        r{k}=trace(path,name,unit,t,y);
    end
end
function traces=public_outputs(out,model,names)
    traces=cell(1,numel(names));
    for k=1:numel(names)
        name=names{k};x=out.get(name);
        if isa(x,'timeseries'),t=x.Time;y=x.Data;else,t=x.time;y=x.signals.values;end
        y=squeeze(double(y));
        if isvector(y),y=y(:);elseif size(y,1)~=numel(t) && size(y,2)==numel(t),y=y.';end
        traces{k}=trace(model,name,'model-signal',t,y);
    end
end
function r=trace(path,name,unit,t,y)
    assert(~isempty(t) && size(y,1)==numel(t) && all(isfinite(y),'all'),'Missing or malformed %s/%s',path,name);
    r=struct('block_path',path,'state_name',name,'unit',unit,'time_s',t(:),'values',y,'channel_count',size(y,2));
end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);cl=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
