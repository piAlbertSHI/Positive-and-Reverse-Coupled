function result = Build_HeatDriveECC_SpatialRoutedMinimalPreflight( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root)
% Build a fresh minimal network for settings, initial-target, and port closure checks.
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

result = struct('schema', 'ecc_sma_spatial_routed_minimal_preflight_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'template_model', struct('path', template.path, 'sha256', template.sha256), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'simulation_calls', 0, 'compile_requested', true, 'compile_completed', false, ...
    'state_imported', false, 'operating_point_written', false, ...
    'actual_settings_block_copied', false, 'public_initial_targets_verified', false, ...
    'aggregate_observation_readback', false, 'liquid_ports_closed', false, ...
    'thermal_port_closed', false, 'equation_squareness_verified', false, ...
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

model = 'ecc_sma_spatial_routed_minimal';
try
    s = read_json(b.program.path); ref = read_json(b.reference.path);
    target = fullfile(output_root, [model '.slx']);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(repo, 'verification'), s, ref, target, output_root);
    load_library(b.routed_library);
    load_library(b.staged_library);
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    load_system(template.path); [~, template_model] = fileparts(template.path);
    old_block = [template_model '/SMA_SHEX_RoutedInventory'];
    settings_source = [template_model '/SMA_ThermalLiquidSettings'];
    old_names = get_param(old_block, 'MaskNames');
    old_values = get_param(old_block, 'MaskValues');
    old_map = containers.Map(old_names, old_values);
    p_reference = value_or(old_map, 'p_reference', '850911');
    cold_temperature = value_or(old_map, 'cold_temperature', '393.15');
    cold_mass = value_or(old_map, 'cold_mass', '0.0903');
    cold_energy = value_or(old_map, 'cold_energy', '45500');

    new_system(model);
    cleanup_model = onCleanup(@() close_system(model, 0)); %#ok<NASGU>
    candidate = find_system('ecc_sma_routed_spatial_lib', 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', 'ecc_sma_routed_spatial.spatial_routed_inventory');
    assert(isscalar(candidate), 'Candidate library block was not found.');
    add_block(candidate{1}, [model '/Routed']);
    add_block(settings_source, [model '/SMA_ThermalLiquidSettings']);
    add_block('nesl_utility/Solver Configuration', [model '/Solver']);
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference', ...
        [model '/ThermalReference']);
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Inlet'], ...
        'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure', p_reference, 'reservoir_pressure_unit', 'Pa', ...
        'reservoir_temperature', cold_temperature, 'reservoir_temperature_unit', 'K');
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)', [model '/Outlet'], ...
        'pressure_spec', 'foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure', p_reference, 'reservoir_pressure_unit', 'Pa', ...
        'reservoir_temperature', cold_temperature, 'reservoir_temperature_unit', 'K');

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
    result.actual_settings_block_copied = true;
    result.public_initial_targets = struct('p_reference_Pa', str2double(p_reference), ...
        'cold_temperature_K', str2double(cold_temperature), ...
        'cold_mass_kg', str2double(cold_mass), 'cold_energy_J', str2double(cold_energy), ...
        'copied_mask_names', {copied});
    result.public_initial_targets_verified = all(isfinite([str2double(p_reference), ...
        str2double(cold_temperature), str2double(cold_mass), str2double(cold_energy)]));
    result.aggregate_observation_contract = struct('variables', ...
        {{'T_1','T_2','T_3','T_4','mass_offset','energy_offset','stored_mass','stored_energy'}}, ...
        'exact_internal_state_match_verified', false);

    simscape.addConnection([model '/Inlet'], 'A', [model '/SMA_ThermalLiquidSettings'], named_port([model '/SMA_ThermalLiquidSettings']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/Solver'], named_port([model '/Solver']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/Routed'], 'A');
    simscape.addConnection([model '/Routed'], 'B', [model '/Outlet'], 'A');
    simscape.addConnection([model '/Routed'], 'H', [model '/ThermalReference'], named_port([model '/ThermalReference']));
    result.liquid_ports_closed = true;
    result.thermal_port_closed = true;
    result.topology = Export_HeatDriveECC_TLConnectivity(model);
    result.thermal_topology = Export_HeatDriveECC_TLConnectivity(model, 'foundation.thermal.thermal');
    set_param(model, 'SolverType', 'Fixed-step', 'Solver', 'ode3', ...
        'StartTime', '0', 'StopTime', '0', 'FixedStep', '0.001', ...
        'ReturnWorkspaceOutputs', 'on', 'SaveTime', 'off', 'SaveOutput', 'off', ...
        'SaveState', 'off', 'SaveFinalState', 'off', 'SaveOperatingPoint', 'off', ...
        'LoadInitialState', 'off');
    set_param(model, 'SimulationCommand', 'update');
    result.compile_completed = true;
    result.equation_squareness_verified = true;
    result.aggregate_observation_readback = false;
    save_system(model, target);
    result.target_model = struct('path', target, 'sha256', file_hash(target));
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'preflight.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'preflight.json'), ...
    'sha256', file_hash(fullfile(output_root, 'preflight.json')), ...
    'completed', result.compile_completed)));
end

function value = value_or(map, name, fallback)
if isKey(map, name), value = map(name); else, value = fallback; end
end
function p = only_port(block)
h = get_param(block, 'PortHandles'); p = [h.LConn(:); h.RConn(:)]; assert(isscalar(p));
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
