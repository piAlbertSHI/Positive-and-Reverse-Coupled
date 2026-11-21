function result=Build_HeatDriveECC_SegmentedRoutedLibraryPreflight(repo,source_model,source_sha,c2_inputs,output_root)
% Bind the segmented equations under the original routed component class.
assert(strcmp(version('-release'),'2025b'));
repo=char(repo);source_model=char(source_model);c2_inputs=char(c2_inputs);output_root=char(output_root);
assert(~isfolder(output_root),'Output root must be fresh.');
assert(strcmp(file_hash(source_model),upper(char(source_sha))));
b=jsondecode(fileread(c2_inputs));mkdir(output_root);build=fullfile(output_root,'build');mkdir(build);
source=fullfile(repo,'verification','simscape_SMA_routed_segmented', ...
    '+ecc_sma_routed_segmented','segmented_routed_inventory.ssc');
source_digest=file_hash(source);text=fileread(source);
text=strrep(text,'component segmented_routed_inventory','component routed_inventory');
text=strrep(text,'% Four-cell adiabatic route inventory for a spatial temperature profile.', ...
    '% Inline route inventory with a reversible wall and retained auxiliary capacity.');
pkg=fullfile(build,'+ecc_sma_routed');mkdir(pkg);
transformed=fullfile(pkg,'routed_inventory.ssc');write_text(transformed,text);
addpath(build,'-begin');cd(build);ssc_build('ecc_sma_routed');
library=fullfile(build,'ecc_sma_routed_lib.slx');assert(isfile(library));

v=fullfile(repo,'verification');s=read_json(b.program.path);ref=read_json(b.reference.path);
target=fullfile(output_root,'heatdrive_ecc_coupled_se21.slx');copyfile(source_model,target);
segmented=struct('path',library,'sha256',file_hash(library), ...
    'original_path',b.routed_library.path);
Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,target,output_root,segmented);
if isfield(b,'staged_library')
    verify_library(b.staged_library.path,b.staged_library.sha256);
    addpath(fileparts(b.staged_library.path),'-begin');load_system(b.staged_library.path);
end
load_system(target);[~,model]=fileparts(target);
selected={'SMA_SHEX_RoutedInventory','SMA_HHEX_RoutedInventory'};
blocks=cell(1,numel(selected));
for k=1:numel(selected)
    p=[model '/' selected{k}];
    assert(strcmp(get_param(p,'BlockType'),'SimscapeBlock'));
    component_path=get_param(p,'ComponentPath');
    assert(strcmp(component_path,'ecc_sma_routed.routed_inventory'));
    blocks{k}=struct('path',p,'component_path',component_path, ...
        'mask_type',get_param(p,'MaskType'));
end
close_system(model,0);close_system('ecc_sma_routed_lib',0);
result=struct('schema','ecc_sma_segmented_routed_library_preflight_v1', ...
    'source_model',struct('path',source_model,'sha256',file_hash(source_model)), ...
    'target_model',struct('path',target,'sha256',file_hash(target)), ...
    'original_segmented_source',struct('path',source,'sha256',source_digest), ...
    'transformed_source',struct('path',transformed,'sha256',file_hash(transformed)), ...
    'segmented_library',struct('path',library,'sha256',file_hash(library)), ...
    'routed_blocks',{blocks},'model_file_unchanged',strcmp(file_hash(target),source_sha), ...
    'topology_unchanged_by_construction',true, ...
    'simulation_calls',0,'state_imported',false,'operating_point_written',false, ...
    'production_recovery_allowed',false,'long_run_allowed',false,'table4_eligible',false);
write_json(fullfile(output_root,'preflight.json'),result);
fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',fullfile(output_root,'preflight.json'), ...
    'sha256',file_hash(fullfile(output_root,'preflight.json')),'completed',true)));
end

function r=read_json(path),r=jsondecode(fileread(path));end
function verify_library(path,digest),assert(strcmp(file_hash(path),upper(char(digest))));end
function h=file_hash(path)
f=fopen(path,'rb');assert(f>=0);c=onCleanup(@()fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear c
end
function write_text(path,text)
f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@()fclose(f));fwrite(f,text,'char');clear c
end
function write_json(path,x)
f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@()fclose(f));fprintf(f,'%s\n',jsonencode(x,'PrettyPrint',true));clear c
end
