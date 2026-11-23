function result = Extract_HeatDriveECC_SpatialRoutedInternalLedger( ...
    log, routed_path, nominal_volume, auxiliary_capacity, ...
    auxiliary_reference_temperature, frozen_preload_datum, aggregate)
% Extract exact observed cell inventories without importing private state.
assert(isa(log, 'simscape.logging.Node'));
cell_volume = nominal_volume / 4;
rho = []; u = []; temp = []; q_h = []; mass_leaf = []; energy_leaf = []; time = [];
for k = 1:4
    node = simscape.logging.findNode(log, sprintf('%s/cell_%d', routed_path, k));
    assert(~isempty(node), 'Missing internal routed cell node: %s/cell_%d', routed_path, k);
    [t_rho, v_rho] = read_numeric(node, 'rho_I');
    [t_u, v_u] = read_numeric(node, 'u_I');
    [~, v_t] = read_numeric(node, 'T_I');
    [~, v_q] = read_numeric(node, 'Q_H');
    [t_mass, v_mass] = read_numeric(node, 'stored_mass');
    [t_energy, v_energy] = read_numeric(node, 'stored_energy');
    if isempty(time), time = t_rho(:); end
    assert(numel(t_rho) == numel(time) && max(abs(t_rho(:)-time)) < 1e-12);
    assert(numel(t_u) == numel(time) && numel(t_mass) == numel(time) && ...
        numel(t_energy) == numel(time) && max(abs(t_mass(:)-time)) < 1e-12 && ...
        max(abs(t_energy(:)-time)) < 1e-12);
    rho(:, k) = v_rho(:); %#ok<AGROW>
    u(:, k) = v_u(:); %#ok<AGROW>
    temp(:, k) = v_t(:); %#ok<AGROW>
    q_h(:, k) = v_q(:); %#ok<AGROW>
    mass_leaf(:, k) = v_mass(:); %#ok<AGROW>
    energy_leaf(:, k) = v_energy(:); %#ok<AGROW>
end
mass = sum(mass_leaf, 2);
fluid_energy_J = sum(energy_leaf, 2);
eos_mass_reconstruction = sum(rho, 2) * cell_volume;
eos_energy_reconstruction_J = sum(rho .* (u * 1000), 2) * cell_volume;
auxiliary_energy_J = auxiliary_capacity * (mean(temp, 2) - auxiliary_reference_temperature);
stored_energy = fluid_energy_J + auxiliary_energy_J + frozen_preload_datum;
heat_flow_W = sum(q_h, 2) * 1000;
result = struct('available', true, 'routed_path', routed_path, ...
    'cell_volume_m3', cell_volume, 'time_s', time, ...
    'mass_kg', mass, 'stored_energy_J', stored_energy, ...
    'eos_mass_reconstruction_kg', eos_mass_reconstruction, ...
    'eos_energy_reconstruction_J', eos_energy_reconstruction_J, ...
    'auxiliary_energy_J', auxiliary_energy_J, ...
    'auxiliary_energy_initial_J', auxiliary_energy_J(1), ...
    'auxiliary_energy_final_J', auxiliary_energy_J(end), ...
    'auxiliary_energy_change_J', auxiliary_energy_J(end) - auxiliary_energy_J(1), ...
    'exact_observed_leaf_contract', true, ...
    'H_heat_flow_W', heat_flow_W, ...
    'mass_initial_kg', mass(1), 'mass_final_kg', mass(end), ...
    'energy_initial_J', stored_energy(1), 'energy_final_J', stored_energy(end), ...
    'H_boundary_energy_integral_J', trapz(time, heat_flow_W), ...
    'sample_count', numel(time));
if nargin >= 7 && ~isempty(aggregate)
    dm = aggregate.stored_mass.values(:) - mass;
    dU = aggregate.stored_energy.values(:) - stored_energy;
    result.aggregate_minus_internal_mass_initial_kg = dm(1);
    result.aggregate_minus_internal_mass_final_kg = dm(end);
    result.aggregate_minus_internal_mass_max_abs_kg = max(abs(dm));
    result.aggregate_minus_internal_energy_initial_J = dU(1);
    result.aggregate_minus_internal_energy_final_J = dU(end);
    result.aggregate_minus_internal_energy_max_abs_J = max(abs(dU));
end
end

function [t, v] = read_numeric(node, key)
[t, v, ~] = Read_HeatDriveECC_NativeSeries(node.child(key));
assert(~isempty(t) && ~isempty(v), 'Empty internal routed leaf: %s', key);
end
