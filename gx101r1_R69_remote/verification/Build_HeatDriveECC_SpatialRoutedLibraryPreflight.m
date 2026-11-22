function result = Build_HeatDriveECC_SpatialRoutedLibraryPreflight(repo, output_root)
% Compile-only preflight for the standard-pipe spatial routed candidate.
assert(strcmp(version('-release'), '2025b'));
repo = char(repo);
output_root = char(output_root);
assert(~isfolder(output_root), 'Output root must be fresh.');

source = fullfile(repo, 'verification', 'simscape_SMA_routed_spatial', ...
    '+ecc_sma_routed_spatial', 'spatial_routed_inventory.ssc');
assert(isfile(source), 'Missing spatial routed source.');
mkdir(output_root);
build = fullfile(output_root, 'build');
mkdir(build);
pkg = fullfile(build, '+ecc_sma_routed_spatial');
mkdir(pkg);
copyfile(source, fullfile(pkg, 'spatial_routed_inventory.ssc'));
source_sha = file_hash(source);
assert(strcmp(file_hash(fullfile(pkg, 'spatial_routed_inventory.ssc')), source_sha));

addpath(build, '-begin');
cd(build);
ssc_build('ecc_sma_routed_spatial');
library = fullfile(build, 'ecc_sma_routed_spatial_lib.slx');
assert(isfile(library), 'Simscape library was not built.');
load_system(library);
candidate = find_system('ecc_sma_routed_spatial_lib', 'SearchDepth', 1, ...
    'BlockType', 'SimscapeBlock', ...
    'SourceFile', 'ecc_sma_routed_spatial.spatial_routed_inventory');
assert(isscalar(candidate), 'Expected exactly one spatial routed block.');
close_system('ecc_sma_routed_spatial_lib', 0);

result = struct('schema', 'ecc_sma_spatial_routed_library_preflight_v1', ...
    'source', struct('path', source, 'sha256', source_sha), ...
    'library', struct('path', library, 'sha256', file_hash(library)), ...
    'standard_pipe_cells', 4, ...
    'separate_pressure_temperature_states', true, ...
    'arbitrary_heat_source_added', false, ...
    'simulation_calls', 0, ...
    'state_imported', false, ...
    'operating_point_written', false, ...
    'production_recovery_allowed', false, ...
    'long_run_allowed', false, ...
    'table4_eligible', false);
write_json(fullfile(output_root, 'preflight.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'preflight.json'), ...
    'sha256', file_hash(fullfile(output_root, 'preflight.json')), 'completed', true)));
end

function h = file_hash(path)
f = fopen(path, 'rb'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
d = java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f), d.update(fread(f, 1048576, '*uint8')); end
h = upper(reshape(dec2hex(typecast(d.digest(), 'uint8'), 2).', 1, []));
clear cleanup
end

function write_json(path, value)
f = fopen(path, 'w', 'n', 'UTF-8'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
fprintf(f, '%s\n', jsonencode(value, 'PrettyPrint', true));
clear cleanup
end
