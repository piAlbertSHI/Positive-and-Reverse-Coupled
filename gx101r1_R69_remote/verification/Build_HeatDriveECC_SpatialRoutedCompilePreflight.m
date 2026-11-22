function result = Build_HeatDriveECC_SpatialRoutedCompilePreflight( ...
    repo, c2_inputs, c2_inputs_sha256, bound_model, bound_model_sha256, ...
    candidate_library, candidate_library_sha256, output_root)
% Compile the bound candidate model without advancing physical simulation time.
assert(strcmp(version('-release'), '2025b'));
repo = char(repo); c2_inputs = char(c2_inputs); output_root = char(output_root);
bound_model = char(bound_model); candidate_library = char(candidate_library);
assert(~isfolder(output_root), 'Output root must be fresh.');
verify(c2_inputs, c2_inputs_sha256);
verify(bound_model, bound_model_sha256);
verify(candidate_library, candidate_library_sha256);
b = jsondecode(fileread(c2_inputs));
mkdir(output_root);

target = fullfile(output_root, 'heatdrive_ecc_coupled_se21.slx');
copyfile(bound_model, target);
verify(target, bound_model_sha256);
result = struct('schema', 'ecc_sma_spatial_routed_compile_preflight_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'bound_model', struct('path', bound_model, 'sha256', bound_model_sha256), ...
    'target_model', struct('path', target, 'sha256', file_hash(target)), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'simulation_calls', 0, 'compile_requested', true, 'compile_completed', false, ...
    'state_imported', false, 'operating_point_written', false, ...
    'equation_squareness_verified', false, 'public_initial_targets_verified', false, ...
    'production_recovery_allowed', false, 'long_run_allowed', false, ...
    'outer_solve_allowed', false, 'sensitivity_allowed', false, ...
    'table4_eligible', false, 'failure', '');

old = pwd; oldpath = path;
cleanup_path = onCleanup(@() restore(old, oldpath)); %#ok<NASGU>
addpath(repo, fullfile(repo, 'verification'));
gen = Simulink.fileGenControl('getConfig');
cleanup_gen = onCleanup(@() Simulink.fileGenControl('setConfig', 'config', gen)); %#ok<NASGU>
Simulink.fileGenControl('set', 'CacheFolder', fullfile(output_root, 'cache'), ...
    'CodeGenFolder', fullfile(output_root, 'codegen'), 'createDir', true);

try
    s = read_json(b.program.path); ref = read_json(b.reference.path);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(repo, 'verification'), s, ref, target, output_root);
    load_library(b.routed_library);
    load_library(b.staged_library);
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    addpath(output_root, '-begin');
    load_system(target); [~, model] = fileparts(target);
    blocks = {[model '/SMA_SHEX_RoutedInventory'], [model '/SMA_HHEX_RoutedInventory']};
    for k = 1:numel(blocks)
        assert(strcmp(get_param(blocks{k}, 'SourceFile'), ...
            'ecc_sma_routed_spatial.spatial_routed_inventory'));
    end
    set_param(model, 'SimulationCommand', 'update');
    result.compile_completed = true;
    result.equation_squareness_verified = true;
    result.target_model.sha256 = file_hash(target);
    close_system(model, 0); close_system('ecc_sma_routed_spatial_lib', 0);
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'preflight.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'preflight.json'), ...
    'sha256', file_hash(fullfile(output_root, 'preflight.json')), ...
    'completed', result.compile_completed)));
end

function r = read_json(path), r = jsondecode(fileread(path)); end
function restore(old, oldpath), cd(old); path(oldpath); end
function load_library(ref), verify(ref.path, ref.sha256); addpath(fileparts(ref.path), '-begin'); load_system(ref.path); end
function verify(path, digest), assert(strcmp(file_hash(path), upper(char(digest)))); end
function h = file_hash(path)
f = fopen(path, 'rb'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
d = java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f), d.update(fread(f, 1048576, '*uint8')); end
h = upper(reshape(dec2hex(typecast(d.digest(), 'uint8'), 2).', 1, [])); clear cleanup
end
function write_json(path, value)
f = fopen(path, 'w', 'n', 'UTF-8'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
fprintf(f, '%s\n', jsonencode(value, 'PrettyPrint', true)); clear cleanup
end
