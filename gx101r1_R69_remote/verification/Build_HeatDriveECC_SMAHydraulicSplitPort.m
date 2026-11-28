function record = Build_HeatDriveECC_SMAHydraulicSplitPort( ...
    target_model_path, target_model_sha256, selector_inputs_path, ...
    selector_inputs_sha256, output_root)
% Build a fresh diagnostic copy with four 3.8 mm local-resistance elements.
% This function edits only the copied model. It does not simulate, import an
% operating point, or authorize a seed, continuation, or recovery chain.

assert(nargin == 5, 'Five explicit port-build arguments are required.');
target_model_path = char(string(target_model_path));
target_model_sha256 = upper(char(string(target_model_sha256)));
selector_inputs_path = char(string(selector_inputs_path));
selector_inputs_sha256 = upper(char(string(selector_inputs_sha256)));
output_root = char(string(output_root));
assert(strcmp(file_sha256(target_model_path), target_model_sha256), ...
    'HeatDriveECC:HydraulicPortTargetChanged', ...
    'The target model does not match its declared SHA-256.');
assert(strcmp(file_sha256(selector_inputs_path), selector_inputs_sha256), ...
    'HeatDriveECC:HydraulicPortSelectorChanged', ...
    'The selector fixture contract does not match its declared SHA-256.');
selector = jsondecode(fileread(selector_inputs_path));
validate_selector(selector);
if ~isfolder(output_root), mkdir(output_root); end
[~, model_name, ext] = fileparts(target_model_path);
target_copy = fullfile(output_root, [model_name ext]);
assert(~isfile(target_copy), 'Fresh output copy already exists.');
copyfile(target_model_path, target_copy);
assert(strcmp(file_sha256(target_copy), target_model_sha256), ...
    'HeatDriveECC:HydraulicPortCopyChanged', ...
    'The target model changed while it was copied.');

load_system(target_copy);
cleanup_model = onCleanup(@() close_system(model_name, 0)); %#ok<NASGU>
load_system('SimscapeFluids_lib');
library = ['SimscapeFluids_lib/Thermal Liquid/Pipes & Fittings/', ...
    'Local Resistance (TL)'];
assert(getSimulinkBlockHandle(library) ~= -1, ...
    'The Thermal Liquid Local Resistance library block is unavailable.');

specs = { ...
    struct('private', 'SMA_PumpFeedSHEXPrivateConnector', ...
        'valve', 'SMA_V3_pump_to_heat_path', 'name', 'SMA_Split38_SuctionHotLoss'), ...
    struct('private', 'SMA_PumpFeedHHEXPrivateConnector', ...
        'valve', 'SMA_V4_pump_to_cool_path', 'name', 'SMA_Split38_SuctionColdLoss'), ...
    struct('private', 'SMA_PumpReturnSHEXPrivateConnector', ...
        'valve', 'SMA_V1_SHEX_to_pump', 'name', 'SMA_Split38_DischargeHotLoss'), ...
    struct('private', 'SMA_PumpReturnHHEXPrivateConnector', ...
        'valve', 'SMA_V2_HHEX_to_pump', 'name', 'SMA_Split38_DischargeColdLoss')};

topology = Export_HeatDriveECC_TLConnectivity(model_name);
verify_endpoint_inventory(model_name, selector.split.volume_per_side_m3);
scratch = 'ecc_hydraulic_split_port_map';
assert(~bdIsLoaded(scratch), 'Hydraulic split-port scratch model is already in use.');
new_system(scratch);
scratch_cleanup = onCleanup(@() close_system(scratch, 0)); %#ok<NASGU>
fittings = cell(1, numel(specs));
for k = 1:numel(specs)
    spec = specs{k};
    fit_path = [model_name '/' spec.name];
    assert(getSimulinkBlockHandle([model_name '/' spec.private]) ~= -1, ...
        'Missing private endpoint chamber: %s', spec.private);
    assert(getSimulinkBlockHandle([model_name '/' spec.valve]) ~= -1, ...
        'Missing valve: %s', spec.valve);
    assert(getSimulinkBlockHandle(fit_path) == -1, ...
        'Hydraulic fitting already exists: %s', spec.name);
    component = component_for_pair(topology, model_name, spec.private, spec.valve);
    connector = component_vertex(topology, component, [model_name '/' spec.private]);
    vertex_rows = normalize_cells(topology.vertices);
    other_indices = setdiff(component, connector.index);
    others = vertex_rows(other_indices);
    assert(~isempty(others), 'A private connector has no remaining hydraulic net.');
    detach_component(vertex_rows, component);
    add_block(library, fit_path, 'Position', [120*k 80 120*k+80 140], ...
        'loss_coeff_AB', scalar(selector.split.K_total/2), ...
        'loss_coeff_BA', scalar(selector.split.K_total/2), ...
        'flow_area', scalar(selector.split.area_m2), ...
        'flow_area_unit', 'm^2', 'Re_c', '150');
    fit_ports = Map_HeatDriveECC_PhysicalPortHandles(fit_path, scratch, ...
        'foundation.thermal_liquid.thermal_liquid');
    assert(numel(fit_ports) == 2, 'Local Resistance must expose exactly two ports.');
    reconnect_net(others);
    simscape.addConnection(connector.block_path, connector.name, ...
        fit_path, fit_ports{1}.name);
    simscape.addConnection(fit_path, fit_ports{2}.name, ...
        others{1}.block_path, others{1}.name);
    fittings{k} = struct('name', spec.name, 'path', fit_path, ...
        'private_connector', spec.private, 'valve', spec.valve, ...
        'loss_coeff_AB', selector.split.K_total/2, ...
        'loss_coeff_BA', selector.split.K_total/2, ...
        'flow_area_m2', selector.split.area_m2, ...
        'connector_port', connector.name, ...
        'fitting_port_1', fit_ports{1}.name, ...
        'fitting_port_2', fit_ports{2}.name, ...
        'anchor_port', others{1}.name);
    topology = Export_HeatDriveECC_TLConnectivity(model_name);
end

verify_fittings(model_name, fittings, selector.split.area_m2);
clear scratch_cleanup
save_system(model_name, target_copy);
record = struct( ...
    'schema', 'ecc_sma_hydraulic_split_port_build_v1', ...
    'scope', 'fresh_copy_only_no_simulation_no_state_import', ...
    'target_model_path', target_model_path, ...
    'target_model_sha256', target_model_sha256, ...
    'output_model_path', target_copy, ...
    'output_model_sha256', file_sha256(target_copy), ...
    'source_library_block', library, ...
    'selector_inputs_path', selector_inputs_path, ...
    'selector_inputs_sha256', selector_inputs_sha256, ...
    'split_geometry', selector.split, ...
    'endpoint_inventory_preserved', true, ...
    'fittings', {fittings}, ...
    'controller_modified', false, ...
    'thermal_topology_modified', false, ...
    'operating_point_imported', false, ...
    'simulation_calls', 0, ...
    'production_recovery_allowed', false, ...
    'seed_authorized', false, ...
    'continuation_authorized', false, ...
    'outer_solve_authorized', false, ...
    'table4_authorized', false);
write_json(fullfile(output_root, 'hydraulic_split_port_build.json'), record);
end

function validate_selector(selector)
assert(isfield(selector, 'active_arms') && isequal(selector.active_arms, {'split38'}), ...
    'Only the registered split38 fixture is admitted.');
assert(abs(selector.split.diameter_m - 0.0038) < 1e-15 && ...
    abs(selector.split.common_fraction - 0.5) < 1e-15 && ...
    abs(selector.split.K_total - 1.0) < 1e-15, ...
    'The selector geometry is not the admitted 3.8 mm/K=1 contract.');
assert(abs(selector.split.area_m2 - 1.1341149479459154e-5) < 1e-18, ...
    'The selector area is not the 3.8 mm area.');
end

function verify_endpoint_inventory(model, volume_per_side)
specs = { ...
    {'SMA_PumpInletConnectingPipeVolume', 0.5}, ...
    {'SMA_PumpOutletConnectingPipeVolume', 0.5}, ...
    {'SMA_PumpFeedSHEXPrivateConnector', 0.25}, ...
    {'SMA_PumpFeedHHEXPrivateConnector', 0.25}, ...
    {'SMA_PumpReturnSHEXPrivateConnector', 0.25}, ...
    {'SMA_PumpReturnHHEXPrivateConnector', 0.25}};
for k = 1:numel(specs)
    path = [model '/' specs{k}{1}];
    assert(getSimulinkBlockHandle(path) ~= -1, 'Missing endpoint chamber: %s', path);
    names = get_param(path, 'MaskNames');
    values = get_param(path, 'MaskValues');
    index = find(strcmp(names, 'volume'), 1);
    assert(~isempty(index) && abs(str2double(values{index}) - ...
        specs{k}{2}*volume_per_side) < 1e-15, ...
        'Endpoint chamber volume does not preserve the split38 charge: %s', path);
end
end

function component = component_for_pair(topology, model, private_name, valve_name)
vertices = normalize_cells(topology.vertices);
edges = normalize_cells(topology.edges);
private_path = [model '/' private_name];
valve_path = [model '/' valve_name];
private_index = find(cellfun(@(v) strcmp(v.block_path, private_path), vertices), 1);
valve_index = find(cellfun(@(v) strcmp(v.block_path, valve_path), vertices), 1);
assert(~isempty(private_index) && ~isempty(valve_index), ...
    'Could not find both hydraulic endpoints for %s/%s.', private_name, valve_name);
adjacency = cell(1, numel(vertices));
for k = 1:numel(edges)
    if isfield(edges{k}, 'kind') && ismember(edges{k}.kind, ...
            {'physical_wire_net', 'hierarchy_connector'})
        adjacency{edges{k}.a}(end+1) = edges{k}.b; %#ok<AGROW>
        adjacency{edges{k}.b}(end+1) = edges{k}.a; %#ok<AGROW>
    end
end
seen = false(1, numel(vertices));
queue = private_index;seen(private_index) = true;head = 1;
while head <= numel(queue)
    q = queue(head);head = head + 1;
    for neighbor = adjacency{q}
        if ~seen(neighbor),seen(neighbor) = true;queue(end+1) = neighbor;end %#ok<AGROW>
    end
end
assert(seen(valve_index), 'The private chamber and valve are not on one hydraulic net.');
component = find(seen);
assert(nnz(cellfun(@(v) strcmp(v.block_path, private_path), vertices(component))) == 1, ...
    'Private chamber must contribute one port to the target net.');
end

function row = component_vertex(topology, component, block_path)
vertices = normalize_cells(topology.vertices);
indices = component(cellfun(@(i) strcmp(vertices{i}.block_path, block_path), num2cell(component)));
assert(isscalar(indices), 'Expected one physical port for %s.', block_path);
row = vertices{indices};row.index = indices;
end

function detach_component(vertices, component)
% Re-read surviving port lines after each deletion; cached line handles stale.
while true
    live = [];
    for k = component
        line = get_param(vertices{k}.handle, 'Line');
        if isnumeric(line) && isscalar(line) && line > 0
            live(end+1) = root_line(line); %#ok<AGROW>
        end
    end
    live = unique(live);
    if isempty(live), break; end
    delete_line(live(1));
end
assert(all(cellfun(@(v) get_param(v.handle, 'Line') < 0, ...
    vertices(component))), 'Hydraulic component did not detach completely.');
end

function line = root_line(line)
    parent = get_param(line, 'LineParent');
    while parent > 0
        line = parent;
        parent = get_param(line, 'LineParent');
    end
end

function reconnect_net(rows)
for k = 2:numel(rows)
    simscape.addConnection(rows{1}.block_path, rows{1}.name, ...
        rows{k}.block_path, rows{k}.name);
end
end

function verify_fittings(model, fittings, area)
for k = 1:numel(fittings)
    path = [model '/' fittings{k}.name];
    assert(strcmp(get_param(path, 'SourceFile'), ...
        'fluids.thermal_liquid.pipes_fittings.local_resistance'), ...
        'Wrong fitting source at %s.', path);
    names = get_param(path, 'MaskNames');values = get_param(path, 'MaskValues');
    index = find(strcmp(names, 'flow_area'), 1);
    assert(~isempty(index) && abs(str2double(values{index}) - area) < 1e-18, ...
        'Wrong fitting area at %s.', path);
end
end

function values = normalize_cells(values)
if isstruct(values),values = num2cell(values);end
end

function text = scalar(value)
text = num2str(value, '%.17g');
end

function write_json(path_name, value)
fid = fopen(path_name, 'w', 'n', 'UTF-8');assert(fid >= 0);
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
fprintf(fid, '%s', [jsonencode(value) char(10)]);
end

function digest = file_sha256(path_name)
fid = fopen(path_name, 'rb');assert(fid >= 0, 'Cannot open %s.', path_name);
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
md = java.security.MessageDigest.getInstance('SHA-256');
while ~feof(fid),md.update(fread(fid, 1048576, '*uint8'));end
digest = upper(reshape(dec2hex(typecast(md.digest(), 'uint8'), 2).', 1, []));
end
