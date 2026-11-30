function [model_name, point, context] = Build_HeatDriveECC_SpatialRoutedOperatingPoint(contract_path, output_root)
% Rebuild the split38 cold target contract on a prepared model copy.
% This helper does not simulate, import C200 state, or write a checkpoint.
    contract_path = char(string(contract_path));
    output_root = char(string(output_root));
    contract = read_json(contract_path);
    root_dir = fileparts(fileparts(mfilename('fullpath')));
    seed_path = fullfile(root_dir, contract.seed_contract_relative_path);
    seed = read_json(seed_path);
    assert(strcmp(seed.schema, ...
        'ecc_sma_spatial_routed_continuation_seed_contract_v1'), ...
        'Invalid split38 seed contract schema.');
    verify_file(contract_path, file_hash(contract_path));
    assert(strcmpi(file_hash(seed_path), contract.seed_contract_sha256), ...
        'Split38 seed contract SHA-256 changed.');

    prepared_source = char(string(seed.prepared_model_path));
    verify_file(prepared_source, contract.prepared_model_sha256);
    if ~exist(output_root, 'dir'), mkdir(output_root); end
    prepared_target = fullfile(output_root, 'heatdrive_ecc_coupled_se21.slx');
    assert(~isfile(prepared_target), 'Prepared model output must be fresh.');
    copyfile(prepared_source, prepared_target);
    assert(strcmpi(file_hash(prepared_target), contract.prepared_model_sha256), ...
        'Prepared model copy changed during staging.');

    c2_inputs_path = char(string(seed.public_target_contract.c2_inputs_path));
    verify_file(c2_inputs_path, seed.public_target_contract.c2_inputs_sha256);
    c2 = read_json(c2_inputs_path);
    runtime_path = c2_inputs_path;
    assert(strcmpi(file_hash(runtime_path), contract.runtime_inputs.sha256), ...
        'Runtime input contract SHA-256 changed.');
    adapter = seed.adapter_target_package;
    adapter_path = char(string(adapter.path));
    verify_file(adapter_path, adapter.sha256);
    adapter_json = read_json(adapter_path);
    assert(adapter_json.source_model_identity_match && ...
        ~adapter_json.model_operating_point_imported && ...
        ~adapter_json.production_recovery_allowed && ...
        adapter_json.simulation_calls == 0, ...
        'Adapter target package is not a public cold-target contract.');
    inventory = seed.private_endpoint_inventory_json;
    inventory_path = char(string(inventory.path));
    verify_file(inventory_path, inventory.sha256);

    load_library(c2.routed_library.path, c2.routed_library.sha256);
    load_library(c2.staged_library.path, c2.staged_library.sha256);
    candidate = seed.candidate_library;
    load_library(candidate.path, candidate.sha256);
    addpath(fileparts(candidate.path), '-begin');

    [~, model_name] = fileparts(prepared_target);
    runtime_program = read_json(c2.program.path);
    verify_file(c2.program.path, c2.program.sha256);
    runtime_reference = read_json(c2.reference.path);
    verify_file(c2.reference.path, c2.reference.sha256);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(root_dir, 'verification'), ...
        runtime_program, runtime_reference, prepared_target, output_root);
    load_system(prepared_target);
    assert(strcmpi(get_param(model_name, 'FileName'), ...
        char(java.io.File(prepared_target).getCanonicalPath())));

    selected_paths = { ...
        [model_name '/SMA_SHEX_RoutedInventory'], ...
        [model_name '/SMA_HHEX_RoutedInventory']};
    point = simscape.op.OperatingPoint;
    targets = adapter_json.targets;
    targets = as_struct_array(targets);
    skipped = seed.public_target_contract.skipped_replaced_block_targets;
    skipped = cellstr(string(skipped));
    for idx = 1:numel(targets)
        q = targets(idx);
        block_path = char(string(q.block_path));
        if any(strcmp(block_path, selected_paths)) || ...
                any(strcmp(char(string(q.path)), skipped))
            continue;
        end
        point = set(point, char(string(q.path)), ...
            simscape.op.Target(double(q.value), char(string(q.unit)), ...
            char(string(q.priority))));
    end
    for idx = 1:numel(selected_paths)
        block = selected_paths{idx};
        p_reference = numeric_mask(block, 'p_reference', 850911);
        cold_temperature = numeric_mask(block, 'cold_temperature', 300);
        for cell_index = 1:4
            point = set(point, sprintf('%s/cell_%d/p_I', block, cell_index), ...
                simscape.op.Target(p_reference, 'Pa', 'Low'));
            point = set(point, sprintf('%s/cell_%d/T_I', block, cell_index), ...
                simscape.op.Target(cold_temperature, 'K', 'High'));
        end
    end
    private_targets = as_struct_array(seed.private_endpoint_targets);
    for idx = 1:numel(private_targets)
        q = private_targets(idx);
        point = set(point, char(string(q.path)), ...
            simscape.op.Target(double(q.value), char(string(q.unit)), ...
            char(string(q.priority))));
    end
    private_inventory_targets = ...
        as_struct_array(seed.private_endpoint_inventory_targets);
    for idx = 1:numel(private_inventory_targets)
        q = private_inventory_targets(idx);
        point = set(point, char(string(q.path)), ...
            simscape.op.Target(double(q.value), char(string(q.unit)), ...
            char(string(q.priority))));
    end
    assert(~hasPrivateData(point), ...
        'Split38 cold target point must not contain private state.');
    assignin('base', 'cold_public_targets', point);
    context = struct( ...
        'schema', 'ecc_sma_spatial_routed_operating_point_context_v1', ...
        'contract_path', contract_path, ...
        'contract_sha256', file_hash(contract_path), ...
        'seed_contract_path', seed_path, ...
        'seed_contract_sha256', file_hash(seed_path), ...
        'prepared_model_path', prepared_target, ...
        'prepared_model_sha256', file_hash(prepared_target), ...
        'c2_inputs_path', c2_inputs_path, ...
        'adapter_targets_path', adapter_path, ...
        'private_inventory_path', inventory_path, ...
        'state_imported', false, ...
        'operating_point_imported', false, ...
        'simulation_calls', 0, ...
        'production_recovery_allowed', false, ...
        'long_continuation_authorized', false, ...
        'outer_solve_allowed', false, ...
        'table4_eligible', false);
end

function value = read_json(path)
    value = jsondecode(fileread(path));
end

function load_library(path, expected_sha)
    verify_file(path, expected_sha);
    load_system(path);
end

function verify_file(path, expected_sha)
    assert(isfile(path), 'Missing bound input: %s', path);
    assert(strcmpi(file_hash(path), expected_sha), ...
        'Bound input SHA-256 changed: %s', path);
end

function digest = file_hash(path)
    fid = fopen(path, 'rb');
    assert(fid >= 0, 'Cannot open file for hashing: %s', path);
    cleanup = onCleanup(@() fclose(fid));
    md = java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(fid), md.update(fread(fid, 1048576, '*uint8')); end
    digest = upper(reshape(dec2hex(typecast(md.digest(), 'uint8'), 2).', 1, []));
    clear cleanup
end

function values = as_struct_array(value)
    if isempty(value)
        values = struct([]);
    elseif iscell(value)
        values = [value{:}];
    else
        values = value;
    end
end

function value = numeric_mask(block, name, fallback)
    names = get_param(block, 'MaskNames');
    if ismember(name, names)
        value = str2double(get_param(block, name));
    else
        value = fallback;
    end
    assert(isfinite(value), 'Nonfinite mask value: %s/%s', block, name);
end
