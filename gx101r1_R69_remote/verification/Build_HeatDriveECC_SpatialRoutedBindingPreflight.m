function result = Build_HeatDriveECC_SpatialRoutedBindingPreflight( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root)
% Try a topology-preserving block binding on a fresh C2 model copy.
assert(strcmp(version('-release'), '2025b'));
repo = char(repo); c2_inputs = char(c2_inputs); output_root = char(output_root);
candidate_library = char(candidate_library);
assert(~isfolder(output_root), 'Output root must be fresh.');
verify(c2_inputs, c2_inputs_sha256);
verify(candidate_library, candidate_library_sha256);
b = jsondecode(fileread(c2_inputs));
mkdir(output_root);

template = b.source_model;
if isfield(b, 'staged_model'), template = b.staged_model; end
verify(template.path, template.sha256);
target = fullfile(output_root, 'heatdrive_ecc_coupled_se21.slx');
copyfile(template.path, target);
verify(target, template.sha256);

result = struct('schema', 'ecc_sma_spatial_routed_binding_preflight_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'source_model', struct('path', template.path, 'sha256', template.sha256), ...
    'target_model', struct('path', target, 'sha256', ''), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'simulation_calls', 0, 'state_imported', false, 'operating_point_written', false, ...
    'complete', false, 'liquid_topology_preserved', false, ...
    'thermal_topology_preserved', false, 'production_recovery_allowed', false, ...
    'long_run_allowed', false, 'table4_eligible', false, 'failure', '');

try
    v = fullfile(repo, 'verification');
    s = read_json(b.program.path); ref = read_json(b.reference.path);
    Load_HeatDriveECC_SMARoutedRuntime(v, s, ref, target, output_root);
    if isfield(b, 'routed_library'), load_library(b.routed_library); end
    if isfield(b, 'staged_library'), load_library(b.staged_library); end
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    load_system(target); [~, model] = fileparts(target);
    candidate = find_system('ecc_sma_routed_spatial_lib', 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', 'ecc_sma_routed_spatial.spatial_routed_inventory');
    assert(isscalar(candidate), 'Candidate library block was not found.');
    candidate_reference = candidate{1};

    before = Export_HeatDriveECC_TLConnectivity(model);
    thermal_before = Export_HeatDriveECC_TLConnectivity(model, 'foundation.thermal.thermal');
    selected = {'SMA_SHEX_RoutedInventory', 'SMA_HHEX_RoutedInventory'};
    records = cell(1, numel(selected));
    for k = 1:numel(selected)
        old = [model '/' selected{k}];
        old_names = get_param(old, 'MaskNames');
        old_values = get_param(old, 'MaskValues');
        replace_block(model, 'Name', selected{k}, candidate_reference, 'noprompt');
        new = [model '/' selected{k}];
        [copied, missing] = copy_common_mask_values(old_names, old_values, new);
        records{k} = struct('path', new, 'copied_mask_names', {copied}, ...
            'missing_old_mask_names', {missing}, ...
            'new_source_file', get_param(new, 'SourceFile'));
    end

    after = Export_HeatDriveECC_TLConnectivity(model);
    thermal_after = Export_HeatDriveECC_TLConnectivity(model, 'foundation.thermal.thermal');
    result.replaced_blocks = records;
    result.liquid_topology_preserved = same_network(before, after);
    result.thermal_topology_preserved = same_network(thermal_before, thermal_after);
    write_json(fullfile(output_root, 'liquid_topology_before.json'), before);
    write_json(fullfile(output_root, 'liquid_topology_after.json'), after);
    write_json(fullfile(output_root, 'thermal_topology_before.json'), thermal_before);
    write_json(fullfile(output_root, 'thermal_topology_after.json'), thermal_after);
    assert(result.liquid_topology_preserved, 'Liquid topology changed during binding.');
    assert(result.thermal_topology_preserved, 'Thermal topology changed during binding.');
    save_system(model, target);
    result.complete = true;
    result.target_model.sha256 = file_hash(target);
    close_system(model, 0); close_system('ecc_sma_routed_spatial_lib', 0);
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'preflight.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'preflight.json'), ...
    'sha256', file_hash(fullfile(output_root, 'preflight.json')), 'completed', result.complete)));
end

function [copied, missing] = copy_common_mask_values(old_names, old_values, new)
old = containers.Map(old_names, old_values); new_names = get_param(new, 'MaskNames');
copied = {}; missing = {};
for k = 1:numel(old_names)
    name = old_names{k};
    if ismember(name, {'ComponentPath','ComponentVariants','ComponentVariantNames','ClassName','SchemaVersion'}), continue; end
    if ~ismember(name, new_names)
        missing{end+1} = name; %#ok<AGROW>
        continue
    end
    try, set_param(new, name, old(name)); copied{end+1} = name; %#ok<AGROW>
    catch, missing{end+1} = name; %#ok<AGROW>
    end
end
end

function yes = same_network(a, b)
yes = isequal(sort(cellfun(@(x)x.key, a.vertices, 'UniformOutput', false)), ...
    sort(cellfun(@(x)x.key, b.vertices, 'UniformOutput', false))) && ...
    isequal(edge_strings(a), edge_strings(b));
end

function out = edge_strings(topology)
out = cell(1, numel(topology.edges));
for k = 1:numel(topology.edges)
    e = topology.edges{k}; q = sort({topology.vertices{e.a}.key, topology.vertices{e.b}.key});
    out{k} = [q{1} '|' q{2} '|' e.kind];
end
out = sort(out);
end

function r = read_json(path), r = jsondecode(fileread(path)); end
function load_library(ref)
verify(ref.path, ref.sha256);
addpath(fileparts(ref.path), '-begin');
load_system(ref.path);
end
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
