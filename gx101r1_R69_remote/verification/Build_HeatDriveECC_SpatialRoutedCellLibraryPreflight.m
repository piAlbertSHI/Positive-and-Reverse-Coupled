function result = Build_HeatDriveECC_SpatialRoutedCellLibraryPreflight(repo, output_root)
assert(strcmp(version('-release'),'2025b'));
repo=char(java.io.File(repo).getCanonicalPath()); output_root=char(java.io.File(output_root).getCanonicalPath()); assert(~isfolder(output_root)); mkdir(output_root);
build=fullfile(output_root,'build'); mkdir(build);
cell_src=fullfile(repo,'verification','simscape_SMA_routed_cell','+ecc_sma_routed_cell','spatial_chamber_cell.ssc');
route_src=fullfile(repo,'verification','simscape_SMA_routed_cell','+ecc_sma_routed_cell','spatial_routed_inventory.ssc');
pkg=fullfile(build,'+ecc_sma_routed_cell'); mkdir(pkg);
copyfile(cell_src,fullfile(pkg,'spatial_chamber_cell.ssc')); copyfile(route_src,fullfile(pkg,'spatial_routed_inventory.ssc'));
assert(strcmp(file_hash(cell_src),file_hash(fullfile(pkg,'spatial_chamber_cell.ssc'))));
assert(strcmp(file_hash(route_src),file_hash(fullfile(pkg,'spatial_routed_inventory.ssc'))));
addpath(build,'-begin'); cd(build); ssc_build('ecc_sma_routed_cell');
library=fullfile(build,'ecc_sma_routed_cell_lib.slx'); assert(isfile(library));
load_system(library);
candidate=find_system('ecc_sma_routed_cell_lib','SearchDepth',1,'BlockType','SimscapeBlock', ...
    'SourceFile','ecc_sma_routed_cell.spatial_routed_inventory');
assert(isscalar(candidate)); close_system('ecc_sma_routed_cell_lib',0);
result=struct('schema','ecc_sma_spatial_routed_cell_library_preflight_v1', ...
    'cell_source_sha256',file_hash(cell_src),'route_source_sha256',file_hash(route_src), ...
    'library_path',library,'library_sha256',file_hash(library),'cell_count',4, ...
    'finite_H_interface',true,'simulation_calls',0,'state_imported',false, ...
    'operating_point_written',false,'production_recovery_allowed',false, ...
    'long_run_allowed',false,'table4_eligible',false);
write_json(fullfile(output_root,'preflight.json'),result);
fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',fullfile(output_root,'preflight.json'), ...
    'sha256',file_hash(fullfile(output_root,'preflight.json')),'completed',true)));
end
function h=file_hash(path)
f=fopen(path,'rb'); assert(f>=0); c=onCleanup(@()fclose(f)); d=java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f), d.update(fread(f,1048576,'*uint8')); end
h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[])); clear c
end
function write_json(path,x)
f=fopen(path,'w','n','UTF-8'); assert(f>=0); c=onCleanup(@()fclose(f)); fprintf(f,'%s\n',jsonencode(x,'PrettyPrint',true)); clear c
end
