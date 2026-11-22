function result = Run_HeatDriveECC_SpatialRoutedCellThermalBoundaryPreflight( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root)
% Zero-duration thermal-boundary preflight for the composed square-cell route.
% This diagnostic never imports a state, advances physical time, or writes an OP.
assert(strcmp(version('-release'), '2025b'));
repo = char(java.io.File(repo).getCanonicalPath());
c2_inputs = char(java.io.File(c2_inputs).getCanonicalPath());
candidate_library = char(java.io.File(candidate_library).getCanonicalPath());
output_root = char(java.io.File(output_root).getCanonicalPath());
assert(~isfolder(output_root), 'Output root must be fresh.');
verify(c2_inputs, c2_inputs_sha256);
verify(candidate_library, candidate_library_sha256);
b = read_json(c2_inputs);
verify(b.staged_model.path, b.staged_model.sha256);
mkdir(output_root);

result = struct('schema', 'ecc_sma_spatial_routed_cell_thermal_boundary_preflight_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'template_model', b.staged_model, ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'simulation_calls', 0, 'physical_time_advanced', false, ...
    'state_imported', false, 'operating_point_written', false, ...
    'production_recovery_allowed', false, 'restart_eligible', false, ...
    'long_run_allowed', false, 'outer_solve_allowed', false, ...
    'sensitivity_allowed', false, 'table4_eligible', false, 'failure', '');

old = pwd; oldpath = path;
cleanup_path = onCleanup(@() restore(old, oldpath)); %#ok<NASGU>
addpath(repo, fullfile(repo, 'verification'));
gen = Simulink.fileGenControl('getConfig');
cleanup_gen = onCleanup(@() Simulink.fileGenControl('setConfig', 'config', gen)); %#ok<NASGU>
Simulink.fileGenControl('set', 'CacheFolder', fullfile(output_root, 'cache'), ...
    'CodeGenFolder', fullfile(output_root, 'codegen'), 'createDir', true);

model = 'ecc_sma_routed_cell_boundary';
try
    program = read_json(b.program.path);
    load_library(b.routed_library);
    load_library(b.staged_library);
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    load_system(b.staged_model.path);
    [~, template_model] = fileparts(b.staged_model.path);
    old_block = [template_model '/SMA_SHEX_RoutedInventory'];
    settings_source = [template_model '/SMA_ThermalLiquidSettings'];
    old_names = get_param(old_block, 'MaskNames');
    old_values = get_param(old_block, 'MaskValues');
    old_map = containers.Map(old_names, old_values);
    p_reference = value_or(old_map, 'p_reference', '850911');
    cold_temperature = value_or(old_map, 'cold_temperature', '393.15');
    cold_mass = str2double(value_or(old_map, 'cold_mass', '0.0903'));
    cold_energy = str2double(value_or(old_map, 'cold_energy', '45500'));
    auxiliary_capacity = str2double(value_or(old_map, 'auxiliary_capacity', '0'));
    assert(all(isfinite([cold_mass cold_energy auxiliary_capacity])));
    candidate = find_system('ecc_sma_routed_cell_lib', 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', 'ecc_sma_routed_cell.spatial_routed_inventory');
    assert(isscalar(candidate), 'Composed-cell candidate block was not found.');

    arms = {'controlled_temperature', 'open_H', 'auxiliary_thermal_mass'};
    result.arms = struct();
    for k = 1:numel(arms)
        arm = arms{k};
        arm_root = fullfile(output_root, arm); mkdir(arm_root);
        arm_result = struct('arm', arm, 'window_s', [0 0], ...
            'simulation_calls', 0, 'compile_completed', false, ...
            'initial_readback_completed', false, 'physical_time_advanced', false, ...
            'state_imported', false, 'operating_point_written', false, ...
            'thermal_port_contract', '', 'exact_auxiliary_capacity_used', false, ...
            'failure', '');
        try
            target = fullfile(arm_root, [model '.slx']);
            new_system(model);
            cleanup_model = onCleanup(@() close_system(model, 0)); %#ok<NASGU>
            add_block(candidate{1}, [model '/Routed']);
            add_block(settings_source, [model '/SMA_ThermalLiquidSettings']);
            add_block('nesl_utility/Solver Configuration', [model '/Solver']);
            add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Inlet'], ...
                'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
                'reservoir_pressure', p_reference, 'reservoir_pressure_unit', 'Pa', ...
                'reservoir_temperature', cold_temperature, 'reservoir_temperature_unit', 'K');
            add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Outlet'], ...
                'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
                'reservoir_pressure', p_reference, 'reservoir_pressure_unit', 'Pa', ...
                'reservoir_temperature', cold_temperature, 'reservoir_temperature_unit', 'K');
            copy_common_mask_values(old_names, old_values, [model '/Routed']);
            set_cell_coordinate_values([model '/Routed'], p_reference, cold_temperature);
            simscape.addConnection([model '/Inlet'], 'A', [model '/SMA_ThermalLiquidSettings'], named_port([model '/SMA_ThermalLiquidSettings']));
            simscape.addConnection([model '/Inlet'], 'A', [model '/Solver'], named_port([model '/Solver']));
            simscape.addConnection([model '/Inlet'], 'A', [model '/Routed'], 'A');
            simscape.addConnection([model '/Routed'], 'B', [model '/Outlet'], 'A');

            switch arm
                case 'controlled_temperature'
                    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference', [model '/ThermalReference']);
                    add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source', [model '/ThermalSource']);
                    add_block('simulink/Sources/Constant', [model '/ThermalTemperature'], 'Value', cold_temperature);
                    add_block('nesl_utility/Simulink-PS Converter', [model '/ThermalTemperaturePS'], ...
                        'Unit', 'K', 'FilteringAndDerivatives', 'zero', 'AffineConversion', 'off');
                    add_line(model, 'ThermalTemperature/1', 'ThermalTemperaturePS/1');
                    ps = get_param([model '/ThermalTemperaturePS'], 'PortHandles');
                    src = get_param([model '/ThermalSource'], 'PortHandles');
                    add_line(model, ps.RConn(1), src.RConn(1));
                    simscape.addConnection([model '/ThermalSource'], 'A', [model '/ThermalReference'], named_port([model '/ThermalReference']));
                    simscape.addConnection([model '/Routed'], 'H', [model '/ThermalSource'], 'B');
                    arm_result.thermal_port_contract = 'controlled_temperature_at_cold_temperature';
                case 'open_H'
                    arm_result.thermal_port_contract = 'top_level_H_unconnected';
                case 'auxiliary_thermal_mass'
                    wall_capacity = max(auxiliary_capacity, 1);
                    add_block('fl_lib/Thermal/Thermal Elements/Thermal Mass', [model '/ThermalMass'], ...
                        'mass', '1', 'mass_unit', 'kg', ...
                        'sp_heat', num2str(wall_capacity, 17), 'sp_heat_unit', 'J/(K*kg)', ...
                        'T', cold_temperature, 'T_unit', 'K', 'T_specify', 'on', 'T_priority', 'High');
                    simscape.addConnection([model '/Routed'], 'H', [model '/ThermalMass'], named_port([model '/ThermalMass']));
                    arm_result.thermal_port_contract = 'isolated_thermal_mass';
                    arm_result.exact_auxiliary_capacity_used = abs(wall_capacity-auxiliary_capacity) < 1e-12;
                    arm_result.wall_capacity_J_K = wall_capacity;
                otherwise
                    error('Unknown arm: %s', arm);
            end

            set_param(model, 'SolverType', 'Fixed-step', 'Solver', 'ode3', ...
                'StartTime', '0', 'StopTime', '0', 'FixedStep', '0.001', ...
                'ReturnWorkspaceOutputs', 'on', 'SaveTime', 'off', 'SaveOutput', 'off', ...
                'SaveState', 'off', 'SaveFinalState', 'off', 'SaveOperatingPoint', 'off', ...
                'LoadInitialState', 'off', 'SimscapeLogType', 'all', ...
                'SimscapeLogName', 'simlog', 'SimscapeLogLimitData', 'off', 'SimscapeLogToSDI', 'off');
            set_param(model, 'SimulationCommand', 'update');
            arm_result.compile_completed = true;
            save_system(model, target);
            arm_result.target_model = struct('path', target, 'sha256', file_hash(target));
            arm_result.simulation_calls = 1;
            out = sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors', 'on'));
            arm_result.stop_event = out.SimulationMetadata.ExecutionInfo.StopEvent;
            arm_result.simulation_error = out.ErrorMessage;
            if isempty(out.ErrorMessage) && isprop(out, 'simlog')
                node = simscape.logging.findNode(out.simlog, [model '/Routed']);
                assert(~isempty(node), 'Missing composed-cell log node.');
                keys = {'T_1','T_2','T_3','T_4','mass_offset','energy_offset','stored_mass','stored_energy'};
                readback = struct();
                for j = 1:numel(keys), readback.(keys{j}) = read_initial(node, keys{j}); end
                arm_result.initial_readback = readback;
                arm_result.initial_readback_completed = true;
                arm_result.initial_comparison = struct(...
                    'mass_error_kg', readback.stored_mass.value-cold_mass, ...
                    'energy_error_J', readback.stored_energy.value-cold_energy, ...
                    'mass_offset_value_kg', readback.mass_offset.value, ...
                    'energy_offset_value_J', readback.energy_offset.value, ...
                    'strict_tolerances', struct('mass_abs_kg', 1e-9, 'energy_abs_J', 1e-6));
            end
        catch err
            arm_result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
        end
        result.arms.(arm) = arm_result;
        try, bdclose('all'); catch, end
        clear cleanup_model out
    end
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'thermal_boundary_preflight.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'thermal_boundary_preflight.json'), ...
    'sha256', file_hash(fullfile(output_root, 'thermal_boundary_preflight.json')), 'completed', true)));
end

function [copied, missing] = copy_common_mask_values(old_names, old_values, new_block)
old = containers.Map(old_names, old_values); new_names = get_param(new_block, 'MaskNames');
copied = {}; missing = {};
for k = 1:numel(old_names)
    name = old_names{k};
    if ismember(name, {'ComponentPath','ComponentVariants','ComponentVariantNames','ClassName','SchemaVersion'}), continue; end
    if ~ismember(name, new_names), missing{end+1} = name; continue; end %#ok<AGROW>
    try, set_param(new_block, name, old(name)); copied{end+1} = name; %#ok<AGROW>
    catch, missing{end+1} = name; %#ok<AGROW>
    end
end
end
function set_cell_coordinate_values(block, p_reference, cold_temperature)
names = get_param(block, 'MaskNames');
for k = 1:4
    p_name = sprintf('cell_p0_%d', k);
    t_name = sprintf('cell_T0_%d', k);
    if ismember(p_name, names), set_param(block, p_name, p_reference); end
    if ismember([p_name '_unit'], names), set_param(block, [p_name '_unit'], 'Pa'); end
    if ismember(t_name, names), set_param(block, t_name, cold_temperature); end
    if ismember([t_name '_unit'], names), set_param(block, [t_name '_unit'], 'K'); end
end
end
function rec = read_initial(node, key)
[t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(key));
rec = struct('unit', u, 'time_s', t(1), 'value', v(1), 'sample_count', numel(v));
end
function name = named_port(block)
p = simscape.connectionPortProperties(block); assert(isscalar(p)); name = p.Name;
end
function value = value_or(map, name, fallback)
if isKey(map, name), value = map(name); else, value = fallback; end
end
function r = read_json(path), r = jsondecode(fileread(path)); end
function load_library(ref), verify(ref.path, ref.sha256); addpath(fileparts(ref.path), '-begin'); load_system(ref.path); end
function restore(old, oldpath), cd(old); path(oldpath); end
function verify(path, digest), assert(strcmp(file_hash(path), upper(char(digest))), 'Changed input: %s', path); end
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
