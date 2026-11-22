function result = Run_HeatDriveECC_SpatialRoutedFlowShort( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root)
% Fresh nonzero short segment with external flow and energy sensors only.
assert(strcmp(version('-release'), '2025b'));
repo = char(repo); c2_inputs = char(c2_inputs); output_root = char(output_root);
candidate_library = char(candidate_library);
assert(~isfolder(output_root), 'Output root must be fresh.');
verify(c2_inputs, c2_inputs_sha256);
verify(candidate_library, candidate_library_sha256);
b = jsondecode(fileread(c2_inputs));
template = b.source_model;
if isfield(b, 'staged_model'), template = b.staged_model; end
verify(template.path, template.sha256);
mkdir(output_root);

result = struct('schema', 'ecc_sma_spatial_routed_flow_short_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'template_model', struct('path', template.path, 'sha256', template.sha256), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'window_s', [0 0.2], 'pressure_delta_Pa', 1000, ...
    'simulation_calls', 0, 'physical_time_advanced', false, ...
    'state_imported', false, 'operating_point_written', false, ...
    'compile_completed', false, 'physics_completed', false, ...
    'flow_sensor_contract_verified', false, 'failure', '');

old = pwd; oldpath = path;
cleanup_path = onCleanup(@() restore(old, oldpath)); %#ok<NASGU>
addpath(repo, fullfile(repo, 'verification'));
gen = Simulink.fileGenControl('getConfig');
cleanup_gen = onCleanup(@() Simulink.fileGenControl('setConfig', 'config', gen)); %#ok<NASGU>
Simulink.fileGenControl('set', 'CacheFolder', fullfile(output_root, 'cache'), ...
    'CodeGenFolder', fullfile(output_root, 'codegen'), 'createDir', true);

model = 'ecc_sma_spatial_routed_flow_short';
try
    s = read_json(b.program.path); ref = read_json(b.reference.path);
    target = fullfile(output_root, [model '.slx']);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(repo, 'verification'), s, ref, target, output_root);
    load_library(b.routed_library);
    load_library(b.staged_library);
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    [~, candidate_lib] = fileparts(candidate_library);
    candidate_source = 'ecc_sma_routed_spatial.spatial_routed_inventory';
    if strcmp(candidate_lib, 'ecc_sma_routed_cell_lib')
        candidate_source = 'ecc_sma_routed_cell.spatial_routed_inventory';
    end
    load_system(template.path); [~, template_model] = fileparts(template.path);
    old_block = [template_model '/SMA_SHEX_RoutedInventory'];
    settings_source = [template_model '/SMA_ThermalLiquidSettings'];
    old_names = get_param(old_block, 'MaskNames');
    old_values = get_param(old_block, 'MaskValues');
    old_map = containers.Map(old_names, old_values);
    p_reference = str2double(value_or(old_map, 'p_reference', '850911'));
    cold_temperature = str2double(value_or(old_map, 'cold_temperature', '393.15'));
    nominal_volume = str2double(value_or(old_map, 'nominal_volume', '9.57e-5'));
    auxiliary_reference_temperature = str2double(value_or(old_map, 'auxiliary_reference_temperature', num2str(cold_temperature, 17)));
    auxiliary_capacity = str2double(value_or(old_map, 'auxiliary_capacity', '0'));
    frozen_preload_datum = str2double(value_or(old_map, 'frozen_preload_datum', '0'));
    port_area = str2double(value_or(old_map, 'port_area', '8.04247719318987e-6'));

    new_system(model);
    cleanup_model = onCleanup(@() close_system(model, 0)); %#ok<NASGU>
    candidate = find_system(candidate_lib, 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', candidate_source);
    assert(isscalar(candidate), 'Candidate library block was not found.');
    add_block(candidate{1}, [model '/Routed']);
    add_block(settings_source, [model '/SMA_ThermalLiquidSettings']);
    add_block('nesl_utility/Solver Configuration', [model '/Solver']);
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference', [model '/ThermalReference']);
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source', ...
        [model '/ThermalSource']);
    add_block('simulink/Sources/Constant', [model '/ThermalTemperature'], ...
        'Value', num2str(cold_temperature, 17));
    add_block('nesl_utility/Simulink-PS Converter', [model '/ThermalTemperaturePS'], ...
        'Unit', 'K', 'FilteringAndDerivatives', 'zero', 'AffineConversion', 'off');
    add_line(model, 'ThermalTemperature/1', 'ThermalTemperaturePS/1');
    ps = get_param([model '/ThermalTemperaturePS'], 'PortHandles');
    src = get_param([model '/ThermalSource'], 'PortHandles');
    add_line(model, ps.RConn(1), src.RConn(1));
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Inlet'], ...
        'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure', num2str(p_reference, 17), 'reservoir_pressure_unit', 'Pa', ...
        'reservoir_temperature', num2str(cold_temperature, 17), 'reservoir_temperature_unit', 'K');
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Outlet'], ...
        'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure', num2str(p_reference, 17), 'reservoir_pressure_unit', 'Pa', ...
        'reservoir_temperature', num2str(cold_temperature, 17), 'reservoir_temperature_unit', 'K');
    add_block('fl_lib/Thermal Liquid/Sources/Pressure Source (TL)', [model '/PressureDrive'], ...
        'source_type', 'foundation.enum.constant_controlled.controlled', ...
        'power_spec', 'foundation.enum.power_spec.none', ...
        'area', num2str(port_area, 17), 'area_unit', 'm^2');
    t_command = (0:0.001:0.2)';
    pressure_command = timeseries(result.pressure_delta_Pa * min(t_command / 0.05, 1), t_command);
    assignin('base', 'spatial_pressure_command', pressure_command);
    add_block('simulink/Sources/From Workspace', [model '/PressureCommand'], ...
        'VariableName', 'spatial_pressure_command', 'Interpolate', 'on', ...
        'OutputAfterFinalValue', 'Holding final value');
    add_block('nesl_utility/Simulink-PS Converter', [model '/PressureCommandPS'], ...
        'Unit', 'Pa', 'FilteringAndDerivatives', 'zero', 'AffineConversion', 'off');
    add_line(model, 'PressureCommand/1', 'PressureCommandPS/1');
    add_flow_sensor(model, 'InletFlowSensor', 'flow_in', 'energy_in');
    add_flow_sensor(model, 'OutletFlowSensor', 'flow_out', 'energy_out');

    new_names = get_param([model '/Routed'], 'MaskNames');
    copied = {};
    for k = 1:numel(old_names)
        if ismember(old_names{k}, new_names)
            try
                set_param([model '/Routed'], old_names{k}, old_values{k});
                copied{end+1} = old_names{k}; %#ok<AGROW>
            catch
            end
        end
    end
    assert(ismember('cold_temperature', copied) && ismember('p_reference', copied));
    set_cell_coordinate_values([model '/Routed'], p_reference, cold_temperature);
    set_route_hydraulic_loss([model '/Routed'], 1);

    simscape.addConnection([model '/Inlet'], 'A', [model '/SMA_ThermalLiquidSettings'], named_port([model '/SMA_ThermalLiquidSettings']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/Solver'], named_port([model '/Solver']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/PressureDrive'], 'A');
    simscape.addConnection([model '/PressureDrive'], 'B', [model '/InletFlowSensor'], 'A');
    simscape.addConnection([model '/PressureCommandPS'], named_port([model '/PressureCommandPS']), ...
        [model '/PressureDrive'], 'P');
    simscape.addConnection([model '/InletFlowSensor'], 'B', [model '/Routed'], 'A');
    simscape.addConnection([model '/Routed'], 'B', [model '/OutletFlowSensor'], 'A');
    simscape.addConnection([model '/OutletFlowSensor'], 'B', [model '/Outlet'], 'A');
    simscape.addConnection([model '/ThermalSource'], 'A', [model '/ThermalReference'], named_port([model '/ThermalReference']));
    simscape.addConnection([model '/Routed'], 'H', [model '/ThermalSource'], 'B');

    set_param(model, 'SolverType', 'Fixed-step', 'Solver', 'ode3', ...
        'StartTime', '0', 'StopTime', '0.2', 'FixedStep', '1e-4', ...
        'ReturnWorkspaceOutputs', 'on', 'SaveTime', 'off', 'SaveOutput', 'off', ...
        'SaveState', 'off', 'SaveFinalState', 'off', 'SaveOperatingPoint', 'off', ...
        'LoadInitialState', 'off', 'SimscapeLogType', 'all', ...
        'SimscapeLogName', 'simlog', 'SimscapeLogLimitData', 'off', 'SimscapeLogToSDI', 'off');
    set_param([model '/Solver'], 'UseLocalSolver', 'on', ...
        'LocalSolverChoice', 'NE_BACKWARD_EULER_ADVANCER', ...
        'LocalSolverSampleTime', '1e-4', 'DoFixedCost', 'off');
    set_param(model, 'SimulationCommand', 'update');
    result.compile_completed = true;
    result.flow_sensor_contract_verified = true;
    save_system(model, target);
    result.target_model = struct('path', target, 'sha256', file_hash(target));

    result.simulation_calls = 1;
    out = sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors', 'on'));
    result.simulation_error = out.ErrorMessage;
    result.stop_event = out.SimulationMetadata.ExecutionInfo.StopEvent;
    assert(isempty(out.ErrorMessage), '%s', out.ErrorMessage);
    result.physics_completed = true;
    flow_in = out.get('flow_in'); flow_out = out.get('flow_out');
    energy_in = out.get('energy_in'); energy_out = out.get('energy_out');
    result.flow = struct('in', summarize_ts(flow_in), 'out', summarize_ts(flow_out));
    result.energy_flow = struct('in', summarize_ts(energy_in), 'out', summarize_ts(energy_out));
    node = simscape.logging.findNode(out.simlog, [model '/Routed']);
    assert(~isempty(node), 'Missing routed candidate log node.');
    keys = {'T_1','T_2','T_3','T_4','p_A','p_B','stored_mass','stored_energy','mass_offset','energy_offset'};
    traces = struct();
    for k = 1:numel(keys), traces.(keys{k}) = read_series(node, keys{k}); end
    result.routed_traces = traces;
    result.internal_pipe_observations = inspect_internal(out.simlog, model);
    result.internal_inventory_metrics = internal_inventory_metrics(out.simlog, model, nominal_volume, ...
        auxiliary_capacity, auxiliary_reference_temperature, frozen_preload_datum, traces);
    result.pressure_gate = struct('domain_Pa', [450000 1500000], ...
        'p_A_min_Pa', min(traces.p_A.values), 'p_A_max_Pa', max(traces.p_A.values), ...
        'p_B_min_Pa', min(traces.p_B.values), 'p_B_max_Pa', max(traces.p_B.values), ...
        'within_domain', min([traces.p_A.values(:); traces.p_B.values(:)]) >= 450000 && ...
            max([traces.p_A.values(:); traces.p_B.values(:)]) <= 1500000);
    result.transport = struct( ...
        'mass_change_kg', traces.stored_mass.final-traces.stored_mass.initial, ...
        'inlet_mass_integral_kg', trapz(flow_in.Time, flow_in.Data), ...
        'outlet_mass_integral_kg', trapz(flow_out.Time, flow_out.Data), ...
        'mass_balance_residual_kg', traces.stored_mass.final-traces.stored_mass.initial- ...
            (trapz(flow_in.Time, flow_in.Data)-trapz(flow_out.Time, flow_out.Data)), ...
        'energy_change_J', traces.stored_energy.final-traces.stored_energy.initial, ...
        'inlet_energy_integral_J', trapz(energy_in.Time, energy_in.Data), ...
        'outlet_energy_integral_J', trapz(energy_out.Time, energy_out.Data), ...
        'energy_balance_without_H_residual_J', traces.stored_energy.final-traces.stored_energy.initial- ...
            (trapz(energy_in.Time, energy_in.Data)-trapz(energy_out.Time, energy_out.Data)), ...
        'H_boundary_not_separately_closed_in_ledger', true);
    exact_mass_change = result.internal_inventory_metrics.mass_final_kg - result.internal_inventory_metrics.mass_initial_kg;
    exact_energy_change = result.internal_inventory_metrics.energy_final_J - result.internal_inventory_metrics.energy_initial_J;
    inlet_mass = trapz(flow_in.Time, flow_in.Data); outlet_mass = trapz(flow_out.Time, flow_out.Data);
    inlet_energy = trapz(energy_in.Time, energy_in.Data); outlet_energy = trapz(energy_out.Time, energy_out.Data);
    result.transport.exact_internal_mass_change_kg = exact_mass_change;
    result.transport.exact_internal_mass_balance_residual_kg = exact_mass_change - (inlet_mass - outlet_mass);
    result.transport.exact_internal_energy_change_J = exact_energy_change;
    result.transport.exact_internal_energy_balance_with_H_residual_J = exact_energy_change - ...
        (inlet_energy - outlet_energy + result.internal_inventory_metrics.H_boundary_energy_integral_J);
    result.nonzero_flow = max(abs(flow_in.Data)) > 0 && max(abs(flow_out.Data)) > 0;
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'execution.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'execution.json'), ...
    'sha256', file_hash(fullfile(output_root, 'execution.json')), ...
    'completed', result.physics_completed)));
end

function add_flow_sensor(model, name, flow_name, energy_name)
add_block('fl_lib/Thermal Liquid/Sensors/Flow Rate Sensor (TL)', [model '/' name], ...
    'mass_flow_measure', 'true', 'volumetric_flow_measure', 'false', ...
    'energy_flow_measure', 'true');
add_block('nesl_utility/PS-Simulink Converter', [model '/' name 'MPS'], 'Unit', 'kg/s');
add_block('simulink/Sinks/To Workspace', [model '/' flow_name], ...
    'VariableName', flow_name, 'SaveFormat', 'Timeseries');
add_line(model, [name 'MPS/1'], [flow_name '/1']);
add_block('nesl_utility/PS-Simulink Converter', [model '/' name 'EPS'], 'Unit', 'W');
add_block('simulink/Sinks/To Workspace', [model '/' energy_name], ...
    'VariableName', energy_name, 'SaveFormat', 'Timeseries');
add_line(model, [name 'EPS/1'], [energy_name '/1']);
props = simscape.connectionPortProperties([model '/' name]);
names = arrayfun(@(x) char(x.Name), props, 'UniformOutput', false);
assert(any(strcmpi(names, 'M')) && any(strcmpi(names, 'PHI')));
m_name = names{find(strcmpi(names, 'M'), 1)};
phi_name = names{find(strcmpi(names, 'PHI'), 1)};
simscape.addConnection([model '/' name], m_name, [model '/' name 'MPS'], named_port([model '/' name 'MPS']));
simscape.addConnection([model '/' name], phi_name, [model '/' name 'EPS'], named_port([model '/' name 'EPS']));
end
function rec = read_series(node, key)
[t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(key));
rec = struct('unit', u, 'time_s', t(:), 'values', v(:), 'initial', v(1), 'final', v(end), ...
    'min', min(v), 'max', max(v), 'sample_count', numel(v));
end
function rec = summarize_ts(x)
rec = struct('time_s', x.Time(:), 'values', x.Data(:), 'initial', x.Data(1), ...
    'final', x.Data(end), 'min', min(x.Data), 'max', max(x.Data), 'sample_count', numel(x.Data));
end
function result = inspect_internal(log, model)
result = struct('paths', struct());
for k = 1:4
    path = sprintf('%s/Routed/cell_%d', model, k);
    node = simscape.logging.findNode(log, path);
    key = sprintf('cell_%d', k);
    if isempty(node)
        result.paths.(key) = struct('present', false, 'leaves', struct());
        continue
    end
    leaves = struct(); ids = node.childIds;
    for j = 1:numel(ids)
        [t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(ids{j}));
        if isempty(t) || isempty(v), continue; end
        safe = matlab.lang.makeValidName(ids{j});
        leaves.(safe) = struct('name', ids{j}, 'unit', u, 'initial', v(1), ...
            'final', v(end), 'min', min(v), 'max', max(v), 'sample_count', numel(v), ...
            'time_start_s', t(1), 'time_end_s', t(end));
    end
    result.paths.(key) = struct('present', true, 'leaves', leaves);
end
end
function result = internal_inventory_metrics(log, model, nominal_volume, auxiliary_capacity, ...
    auxiliary_reference_temperature, frozen_preload_datum, aggregate)
cell_volume = nominal_volume / 4;
rho = []; u = []; temp = []; mass_cell = []; energy_cell = []; time = [];
exact_inventory = true;
for k = 1:4
    node = simscape.logging.findNode(log, sprintf('%s/Routed/cell_%d', model, k));
    if isempty(node)
        result = struct('available', false, 'reason', 'missing_internal_pipe_node');
        return
    end
    [t_rho, v_rho] = read_numeric(node, 'rho_I');
    [t_u, v_u] = read_numeric(node, 'u_I');
    [~, v_t] = read_numeric(node, 'T_I');
    [~, v_q, q_unit] = read_numeric(node, 'Q_H');
    ids = node.childIds;
    has_exact = any(strcmp(ids, 'stored_mass')) && any(strcmp(ids, 'stored_energy'));
    exact_inventory = exact_inventory && has_exact;
    if has_exact
        [~, v_m, m_unit] = read_numeric(node, 'stored_mass');
        [~, v_e, e_unit] = read_numeric(node, 'stored_energy');
        mass_cell(:, k) = v_m(:) * mass_scale(m_unit); %#ok<AGROW>
        energy_cell(:, k) = v_e(:) * energy_scale(e_unit); %#ok<AGROW>
    end
    if isempty(time), time = t_rho(:); end
    assert(numel(t_rho) == numel(time) && max(abs(t_rho(:)-time)) < 1e-12);
    assert(numel(t_u) == numel(time));
    rho(:, k) = v_rho(:); %#ok<AGROW>
    u(:, k) = v_u(:); %#ok<AGROW>
    temp(:, k) = v_t(:); %#ok<AGROW>
    q_h(:, k) = v_q(:); %#ok<AGROW>
end
mass = sum(rho, 2) * cell_volume;
fluid_energy_J = sum(rho .* (u * 1000), 2) * cell_volume;
auxiliary_energy_J = auxiliary_capacity * (mean(temp, 2) - auxiliary_reference_temperature);
stored_energy = fluid_energy_J + auxiliary_energy_J + frozen_preload_datum;
if exact_inventory
    mass = sum(mass_cell, 2);
    stored_energy = sum(energy_cell, 2) + auxiliary_energy_J + frozen_preload_datum;
end
    heat_flow_W = sum(q_h, 2) * power_scale(q_unit);
mass_delta = aggregate.stored_mass.values(:) - mass;
energy_delta = aggregate.stored_energy.values(:) - stored_energy;
result = struct('available', true, 'cell_volume_m3', cell_volume, ...
    'exact_cell_inventory_used', exact_inventory, ...
    'mass_initial_kg', mass(1), 'mass_final_kg', mass(end), ...
    'energy_initial_J', stored_energy(1), 'energy_final_J', stored_energy(end), ...
    'aggregate_minus_internal_mass_initial_kg', mass_delta(1), ...
    'aggregate_minus_internal_mass_final_kg', mass_delta(end), ...
    'aggregate_minus_internal_mass_max_abs_kg', max(abs(mass_delta)), ...
    'aggregate_minus_internal_energy_initial_J', energy_delta(1), ...
    'aggregate_minus_internal_energy_final_J', energy_delta(end), ...
    'aggregate_minus_internal_energy_max_abs_J', max(abs(energy_delta)), ...
    'H_boundary_energy_integral_J', trapz(time, heat_flow_W), ...
    'time_start_s', time(1), 'time_end_s', time(end), 'sample_count', numel(time));
end
function [t, v, u] = read_numeric(node, key)
[t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(key));
end
function scale = power_scale(unit)
if strcmpi(strtrim(unit), 'kW')
    scale = 1000;
else
    scale = 1;
end
end
function scale = mass_scale(unit)
if strcmpi(strtrim(unit), 'g')
    scale = 1e-3;
else
    scale = 1;
end
end
function scale = energy_scale(unit)
if strcmpi(strtrim(unit), 'kJ')
    scale = 1000;
else
    scale = 1;
end
end
function value = value_or(map, name, fallback)
if isKey(map, name), value = map(name); else, value = fallback; end
end
function set_cell_coordinate_values(block, p_reference, cold_temperature)
names = get_param(block, 'MaskNames');
for k = 1:4
    p_name = sprintf('cell_p0_%d', k);
    t_name = sprintf('cell_T0_%d', k);
    if ismember(p_name, names), set_param(block, p_name, num2str(p_reference, 17)); end
    if ismember([p_name '_unit'], names), set_param(block, [p_name '_unit'], 'Pa'); end
    if ismember(t_name, names), set_param(block, t_name, num2str(cold_temperature, 17)); end
    if ismember([t_name '_unit'], names), set_param(block, [t_name '_unit'], 'K'); end
end
end
function set_route_hydraulic_loss(block, scale)
names = get_param(block, 'MaskNames');
if ismember('hydraulic_loss_scale', names), set_param(block, 'hydraulic_loss_scale', num2str(scale, 17)); end
end
function name = named_port(block)
p = simscape.connectionPortProperties(block); assert(isscalar(p)); name = p.Name;
end
function load_library(ref), verify(ref.path, ref.sha256); addpath(fileparts(ref.path), '-begin'); load_system(ref.path); end
function r = read_json(path), r = jsondecode(fileread(path)); end
function restore(old, oldpath), cd(old); path(oldpath); end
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
