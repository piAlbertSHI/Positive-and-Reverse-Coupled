function result = Build_HeatDriveECC_RoutedEndpointAdapterTargets(storage_mat, public_targets_json, output_json, storage_execution_json, c2_inputs_json)
% Build a public cold-target mapping from fresh C1 observations; no simulation or OP import.
assert(~isfile(output_json), 'Output must be fresh.');
s = load(storage_mat, 'packet');
packet = s.packet;
assert(packet.not_an_OP_or_restart_state && ~packet.state_values_modified, ...
    'Only an untouched diagnostic observation packet is admissible.');
execution = jsondecode(fileread(public_targets_json));
storage_execution = jsondecode(fileread(storage_execution_json));
c2_inputs = jsondecode(fileread(c2_inputs_json));
assert(isfield(storage_execution, 'model') && isfield(c2_inputs, 'source_model'));
source_model_identity_match = strcmp(char(storage_execution.model.sha256), char(c2_inputs.source_model.sha256));
assert(source_model_identity_match, 'Storage model SHA does not match the current source model.');
targets = execution.retained_public_targets;
if iscell(targets), targets = [targets{:}]; end

route_blocks = { ...
    'heatdrive_ecc_coupled_se21/SMA_SHEX_RoutedInventory', ...
    'heatdrive_ecc_coupled_se21/SMA_HHEX_RoutedInventory'};
primary_states = {'p_I','T_I','stored_mass','stored_energy'};
critical_suffixes = {'/HotSinkMass','/SMA_PumpInletConnectingPipeVolume', ...
    '/SMA_PumpOutletConnectingPipeVolume'};
adapter = targets;
records = {};
added = {};
replaced = {};

for k = 1:numel(packet.rows)
    row = packet.rows{k};
    block = char(row.block_path); state = char(row.state_name);
    use_route = any(strcmp(block, route_blocks)) && any(strcmp(state, primary_states));
    use_critical = any(cellfun(@(s) endsWith(block, s), critical_suffixes)) && ...
        any(strcmp(state, {'p_I','T_I','stored_mass','stored_energy'}));
    existing_idx = find_target(adapter, block, state);
    use_existing = ~isempty(existing_idx);
    if ~(use_route || use_critical || use_existing), continue; end
    value = double(row.values(1)); unit = char(row.unit);
    idx = existing_idx;
    if isempty(idx)
        priority = default_priority(state, use_route, block);
        adapter(end+1) = struct('path', relative_path(block, state), ...
            'block_path', block, 'state_name', state, 'unit', unit, ...
            'value', value, 'priority', priority, 'source_time_s', 0); %#ok<AGROW>
        action = 'added_from_fresh_c1_observation';
        added{end+1} = struct('block_path', block, 'state_name', state, ...
            'unit', unit, 'value', value, 'priority', priority); %#ok<AGROW>
    else
        old = adapter(idx);
        priority = promoted_priority(block, state, char(old.priority));
        adapter(idx).value = value;
        adapter(idx).unit = unit;
        adapter(idx).priority = priority;
        adapter(idx).source_time_s = 0;
        action = 'replaced_with_fresh_c1_observation';
        replaced{end+1} = struct('block_path', block, 'state_name', state, ...
            'old_value', old.value, 'old_unit', char(old.unit), ...
            'new_value', value, 'new_unit', unit, 'priority', priority); %#ok<AGROW>
    end
    records{end+1} = struct('block_path', block, 'state_name', state, ...
        'source_unit', unit, 'source_value', value, 'action', action); %#ok<AGROW>
end

result = struct('schema', 'ecc_sma_routed_endpoint_adapter_targets_v1', ...
    'storage_mat', storage_mat, 'public_targets_json', public_targets_json, ...
    'storage_execution_json', storage_execution_json, 'c2_inputs_json', c2_inputs_json, ...
    'source_model_identity_match', source_model_identity_match, ...
    'source_time_s', 0, 'simulation_calls', 0, 'state_imported', false, ...
    'model_operating_point_imported', false, 'not_an_OP_or_restart_state', true, ...
    'source_packet_state_values_modified', packet.state_values_modified, ...
    'base_target_count', numel(targets), 'adapter_target_count', numel(adapter), ...
    'route_primary_target_count', count_route_targets(adapter, route_blocks, primary_states), ...
    'full_existing_target_refresh', true, ...
    'added_count', numel(added), 'replaced_count', numel(replaced), ...
    'records', {records}, 'added', {added}, 'replaced', {replaced}, ...
    'targets', adapter, 'production_recovery_allowed', false, ...
    'restart_eligible', false, 'long_run_allowed', false, ...
    'outer_solve_allowed', false, 'table4_eligible', false, ...
    'next_gate', 'Use this public mapping only in a fresh adapter preflight; do not treat it as a recovery source.');
write_json(output_json, result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', output_json, ...
    'sha256', file_hash(output_json), 'completed', true)));
end

function idx = find_target(targets, block, state)
idx = [];
for k = 1:numel(targets)
    if strcmp(char(targets(k).block_path), block) && strcmp(char(targets(k).state_name), state)
        idx = k; return
    end
end
end

function priority = default_priority(state, route, block)
if route && strcmp(state, 'stored_mass'), priority = 'High'; return; end
if route && strcmp(state, 'stored_energy'), priority = 'None'; return; end
if contains(block, 'SMA_Pump') && ismember(state, {'stored_mass','stored_energy'}), priority = 'High'; return; end
if strcmp(state, 'T_I'), priority = 'Low'; return; end
priority = 'Low';
end

function priority = promoted_priority(block, state, old_priority)
priority = old_priority;
if contains(block, 'SMA_Pump') && ismember(state, {'stored_mass','stored_energy'})
    priority = 'High';
end
end

function n = count_route_targets(targets, route_blocks, states)
n = 0;
for k = 1:numel(targets)
    n = n + any(strcmp(char(targets(k).block_path), route_blocks)) && ...
        any(strcmp(char(targets(k).state_name), states));
end
end

function p = relative_path(block, state)
prefix = 'heatdrive_ecc_coupled_se21/';
assert(startsWith(block, prefix));
p = [extractAfter(block, prefix) '/' state];
end

function write_json(path, value)
f = fopen(path, 'w', 'n', 'UTF-8'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
fprintf(f, '%s\n', jsonencode(value, 'PrettyPrint', true)); clear cleanup
end
function h = file_hash(path)
f = fopen(path, 'rb'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
d = java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f), d.update(fread(f, 1048576, '*uint8')); end
h = upper(reshape(dec2hex(typecast(d.digest(), 'uint8'), 2).', 1, [])); clear cleanup
end
