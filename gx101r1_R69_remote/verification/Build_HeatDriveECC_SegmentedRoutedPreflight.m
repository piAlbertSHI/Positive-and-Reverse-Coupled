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
liquid_groups=touching_groups(before,model,selected);
thermal_groups=touching_groups(thermal_before,model,selected);
detach_groups(before,liquid_groups);
detach_groups(thermal_before,thermal_groups);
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
after_unconnected=Export_HeatDriveECC_TLConnectivity(model);
thermal_after_unconnected=Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal');
scratch='segmented_preflight_port_scratch';new_system(scratch);
scratch_cleanup=onCleanup(@()close_system(scratch,0)); %#ok<NASGU>
reconnect_groups(model,liquid_groups,before,scratch, ...
    'foundation.thermal_liquid.thermal_liquid');
reconnect_groups(model,thermal_groups,thermal_before,scratch, ...
    'foundation.thermal.thermal');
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
function groups=touching_groups(topology,model,selected)
n=numel(topology.vertices);adj=cell(1,n);
for k=1:numel(topology.edges)
    e=topology.edges{k};adj{e.a}(end+1)=e.b;adj{e.b}(end+1)=e.a;
end
selected_mask=false(1,n);
for k=1:numel(selected)
    path=[model '/' selected{k}];
    selected_mask=selected_mask|cellfun(@(v)strcmp(v.block_path,path),topology.vertices);
end
labels=zeros(1,n);next=0;
for start=find(selected_mask)
    if labels(start),continue;end
    next=next+1;queue=start;labels(start)=next;
    while ~isempty(queue)
        v=queue(1);queue(1)=[];
        for w=adj{v}
            if labels(w)==0,labels(w)=next;queue(end+1)=w;end %#ok<AGROW>
        end
    end
end
groups={};
for label=1:next
    idx=find(labels==label);groups{end+1}=cellfun(@(v)v.key,topology.vertices(idx),'UniformOutput',false); %#ok<AGROW>
end
end
function detach_groups(topology,groups)
for k=1:numel(groups)
    keys=groups{k};handles=zeros(1,numel(keys));
    for j=1:numel(keys)
        idx=find(cellfun(@(v)strcmp(v.key,keys{j}),topology.vertices));assert(isscalar(idx));
        handles(j)=topology.vertices{idx}.handle;
    end
    detach(handles);
end
end
function reconnect_groups(model,groups,topology,scratch,domain)
for k=1:numel(groups)
    keys=groups{k};handles=zeros(1,numel(keys));
    for j=1:numel(keys)
        handles(j)=handle_for_key(model,keys{j},topology,scratch,domain);
    end
    for j=2:numel(handles)
        try
            [block1,port1]=split_port(keys{1});[block2,port2]=split_port(keys{j});
            simscape.addConnection(block1,port1,block2,port2);
        catch err
            error('Reconnect failed for %s and %s: %s',keys{1},keys{j},err.message);
        end
    end
end
end
function h=handle_for_key(model,key,topology,scratch,domain)
[block,port]=split_port(key);
is_new=false;try,is_new=strcmp(get_param(block,'SourceFile'), ...
    'ecc_sma_routed_segmented.segmented_routed_inventory');catch,end
if is_new
    rows=Map_HeatDriveECC_PhysicalPortHandles(block,scratch,domain);
    idx=find(cellfun(@(r)strcmp(r.name,port),rows));
    if ~isscalar(idx)
        available=strjoin(cellfun(@(r)r.name,rows,'UniformOutput',false),',');
        error('Port map mismatch for %s: requested %s; available %s',block,port,available);
    end
    h=rows{idx}.handle;return;
end
idx=find(cellfun(@(v)strcmp(v.key,key),topology.vertices));assert(isscalar(idx));h=topology.vertices{idx}.handle;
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
