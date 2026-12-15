function record = Run_HeatDriveECC_SpatialRoutedAcceleratorSeed(authority_path, output_root, initial_state_priority_policy)
% Run one fully observed 10 s seed using accelerator mode.
% All paths and hashes come from the promoted authority; no hash is copied
% into a launcher command by hand.
    if nargin < 3 || isempty(initial_state_priority_policy)
        initial_state_priority_policy = 'authority';
    end
    initial_state_priority_policy = char(string(initial_state_priority_policy));
    assert(ismember(initial_state_priority_policy, ...
        {'authority', 'derived_private_state_low'}), ...
        'Unsupported initial-state priority policy.');
    authority = read_json(authority_path);
    execution = read_json(authority.created_from_execution.path);
    c2 = execution.c2_inputs;
    candidate = execution.candidate_library;
    adapter = execution.adapter_target_package;
    template = authority.model;
    private_inventory = execution.private_endpoint_inventory_json;
    repo = fileparts(fileparts(mfilename('fullpath')));
    record = Run_HeatDriveECC_SpatialRoutedFullShort( ...
        repo, c2.path, c2.sha256, candidate.path, candidate.sha256, ...
        output_root, 'template_override', [], false, {}, true, [], ...
        adapter.path, true, 'route_cold_temperature', private_inventory, ...
        10, [], template.path, template.sha256, '', '', true, 'accelerator', ...
        initial_state_priority_policy);
end

function value = read_json(path)
    value = jsondecode(fileread(path));
end
