function result=Build_HeatDriveECC_SegmentedRoutedPreflight(repo,source_model,source_sha,c2_inputs,output_root)
% Build an isolated routed-inventory replacement without running Simulink.
assert(strcmp(version('-release'),'2025b'));
repo=char(repo);source_model=char(source_model);c2_inputs=char(c2_inputs);output_root=char(output_root);
assert(~isfolder(output_root),'Output root must be fresh.');
assert(strcmp(file_hash(source_model),upper(char(source_sha))));
assert(isfile(c2_inputs));b=jsondecode(fileread(c2_inputs));
mkdir(output_root);build=fullfile(output_root,'build');mkdir(build);
pkg=fullfile(build,'+ecc_sma_routed_segmented');mkdir(pkg);
source=fullfile(repo,'verification','simscape_SMA_routed_segmented', ...
    '+ecc_sma_routed_segmented','segmented_routed_inventory.ssc');
source_digest=file_hash(source);copyfile(source,fullfile(pkg,'segmented_routed_inventory.ssc'));
assert(strcmp(file_hash(fullfile(pkg,'segmented_routed_inventory.ssc')),source_digest));
v=fullfile(repo,'verification');addpath(v);cd(build);ssc_build('ecc_sma_routed_segmented');
library=fullfile(build,'ecc_sma_routed_segmented_lib.slx');assert(isfile(library));
addpath(build,'-begin');
load_system(library);
candidate=find_system('ecc_sma_routed_segmented_lib','SearchDepth',1, ...
    'BlockType','SimscapeBlock','SourceFile','ecc_sma_routed_segmented.segmented_routed_inventory');
assert(isscalar(candidate));
replacement_reference=candidate{1};

target=fullfile(output_root,'heatdrive_ecc_coupled_se21.slx');copyfile(source_model,target);
assert(strcmp(file_hash(target),file_hash(source_model)));
% Recreate the exact runtime library/workspace context used by the C2 runner.
s=read_json(b.program.path);ref=read_json(b.reference.path);
Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,target,output_root);
verify_library(b.routed_library.path,b.routed_library.sha256);
addpath(fileparts(b.routed_library.path));
load_system(b.routed_library.path);
if isfield(b,'staged_library')
    verify_library(b.staged_library.path,b.staged_library.sha256);
    addpath(fileparts(b.staged_library.path),'-begin');
    load_system(b.staged_library.path);
end
load_system(target);[~,model]=fileparts(target);
before=Export_HeatDriveECC_TLConnectivity(model);
thermal_before=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
selected={'SMA_SHEX_RoutedInventory','SMA_HHEX_RoutedInventory'};
detach_selected_ports(before,thermal_before,model,selected);
records=cell(1,numel(selected));
for k=1:numel(selected)
    old=[model '/' selected{k}];assert(strcmp(get_param(old,'SourceFile'),'ecc_sma_routed.routed_inventory'));
    old_names=get_param(old,'MaskNames');old_values=get_param(old,'MaskValues');
    position=get_param(old,'Position');orientation=get_param(old,'Orientation');
    delete_block(old);
    add_block(replacement_reference,old,'Position',position,'MakeNameUnique','off');
    set_param(old,'Orientation',orientation);new=old;
    copied=copy_common_mask_values(old_names,old_values,new);
    set_segment_temperatures(new,old_names,old_values);
    records{k}=struct('path',new,'old_source_file','ecc_sma_routed.routed_inventory', ...
        'new_source_file',get_param(new,'SourceFile'),'copied_mask_names',{copied});
end
restore_all_connections(model,before,thermal_before,selected);
after=Export_HeatDriveECC_TLConnectivity(model);
thermal_after=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
write_json(fullfile(output_root,'liquid_topology_before.json'),before);
write_json(fullfile(output_root,'liquid_topology_after.json'),after);
write_json(fullfile(output_root,'thermal_topology_before.json'),thermal_before);
write_json(fullfile(output_root,'thermal_topology_after.json'),thermal_after);
assert(same_network(before,after),'Liquid topology changed during replacement.');
assert(same_network(thermal_before,thermal_after),'Thermal topology changed during replacement.');
save_system(model,target);close_system(model,0);close_system('ecc_sma_routed_segmented_lib',0);
result=struct('schema','ecc_sma_segmented_routed_preflight_v1', ...
    'source_model',struct('path',source_model,'sha256',file_hash(source_model)), ...
    'target_model',struct('path',target,'sha256',file_hash(target)), ...
    'segmented_source',struct('path',source,'sha256',source_digest), ...
    'segmented_library',struct('path',library,'sha256',file_hash(library)), ...
    'replaced_blocks',{records},'liquid_topology_preserved',true, ...
    'thermal_topology_preserved',true,'simulation_calls',0, ...
    'state_imported',false,'operating_point_written',false, ...
    'production_recovery_allowed',false,'long_run_allowed',false, ...
    'table4_eligible',false);
write_json(fullfile(output_root,'preflight.json'),result);
fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',fullfile(output_root,'preflight.json'), ...
    'sha256',file_hash(fullfile(output_root,'preflight.json')),'completed',true)));
end

function copied=copy_common_mask_values(old_names,old_values,new)
old=containers.Map(old_names,old_values);new_names=get_param(new,'MaskNames');
skip={'ComponentPath','ComponentVariants','ComponentVariantNames','ClassName','SchemaVersion'};
copied={};
for k=1:numel(new_names)
    name=new_names{k};
    if ismember(name,skip) || ~isKey(old,name),continue;end
    try,set_param(new,name,old(name));copied{end+1}=name;catch,end %#ok<AGROW>
end
end

function set_segment_temperatures(new,old_names,old_values)
old=containers.Map(old_names,old_values);
if ~isKey(old,'T_I'),return;end
for k=1:4
    name=sprintf('T_%d',k);spec=[name '_specify'];unit=[name '_unit'];priority=[name '_priority'];
    if all(cellfun(@(x)ismember(x,get_param(new,'MaskNames')),{name,spec,unit,priority}))
        set_param(new,spec,'on',name,old('T_I'),unit,'K',priority,'High');
    end
end
end

function yes=same_network(a,b)
yes=strcmp(a.domain,b.domain) && same_keys(a.vertices,b.vertices) && same_edges(a);
yes=yes && same_keys(a.vertices,b.vertices) && same_edges(b) && ...
    same_edge_keys(a,b);
end
function detach_selected_ports(before,thermal_before,model,selected)
handles=[];
for k=1:numel(selected)
    path=[model '/' selected{k}];
    for top={before,thermal_before}
        verts=top{1}.vertices;
        for j=1:numel(verts)
            if strcmp(verts{j}.block_path,path),handles(end+1)=verts{j}.handle;end %#ok<AGROW>
        end
    end
end
handles=unique(handles);detach(handles);
end
function detach(handles)
for k=1:numel(handles)
    line=get_param(handles(k),'Line');
    if line<0,continue;end
    parent=get_param(line,'LineParent');
    while parent>0,line=parent;parent=get_param(line,'LineParent');end
    delete_line(line);
end
end
function restore_all_connections(model,before,thermal_before,selected)
current=Export_HeatDriveECC_TLConnectivity(model);
current_thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
detach_selected_ports(current,current_thermal,model,selected);
current=Export_HeatDriveECC_TLConnectivity(model);
current_thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
for k=1:numel(selected)
    block=[model '/' selected{k}];
    for port={'A','B'}
        key=[block ':' port{1}];
        if ~has_edge(current,key)
            for neighbor=topology_neighbors(before,key)
                [other,face]=split_port(neighbor);
                simscape.addConnection(block,port{1},other,face);
            end
            current=Export_HeatDriveECC_TLConnectivity(model);
        end
    end
    key=[block ':H'];
    if ~has_edge(current_thermal,key)
        for neighbor=topology_neighbors(thermal_before,key)
            [other,face]=split_port(neighbor);
            simscape.addConnection(block,'H',other,face);
        end
        current_thermal=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
    end
end
end
function yes=has_edge(topology,key)
idx=find(cellfun(@(v)strcmp(v.key,key),topology.vertices));assert(isscalar(idx));yes=false;
for k=1:numel(topology.edges)
    e=topology.edges{k};yes=yes || e.a==idx || e.b==idx;
end
end
function neighbors=topology_neighbors(topology,key)
idx=find(cellfun(@(v)strcmp(v.key,key),topology.vertices));assert(isscalar(idx));neighbors={};
for k=1:numel(topology.edges)
    e=topology.edges{k};
    if e.a==idx,neighbors{end+1}=topology.vertices{e.b}.key; %#ok<AGROW>
    elseif e.b==idx,neighbors{end+1}=topology.vertices{e.a}.key; %#ok<AGROW>
    end
end
end
function [block,port]=split_port(key)
key=char(key);idx=find(key==':',1,'last');assert(~isempty(idx));block=key(1:idx-1);port=key(idx+1:end);
end
function yes=same_keys(a,b)
yes=isequal(sort(cellfun(@(x)x.key,a,'UniformOutput',false)), ...
    sort(cellfun(@(x)x.key,b,'UniformOutput',false)));
end
function yes=same_edges(a)
yes=~isempty(a.edges);
end
function yes=same_edge_keys(a,b)
f=@(x)edge_strings(x);
% Compare the endpoint sets; edge ordering and generated handles are irrelevant.
ea=f(a);eb=f(b);yes=isequal(ea,eb);
end
function out=edge_strings(x)
out=cell(1,numel(x.edges));
for k=1:numel(x.edges)
    e=x.edges{k};u=x.vertices{e.a}.key;v=x.vertices{e.b}.key;
    q=sort(string({u,v}));out{k}=char(strjoin(q,'|'));
end
out=sort(string(out));
end
function r=read_json(path)
r=jsondecode(fileread(path));
end
function verify_library(path,digest)
assert(strcmp(file_hash(path),upper(char(digest))));
end
function h=file_hash(path)
f=fopen(path,'rb');assert(f>=0);c=onCleanup(@()fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear c
end
function write_json(path,x)
f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@()fclose(f));fprintf(f,'%s\n',jsonencode(x,'PrettyPrint',true));clear c
end
