function result = Run_HeatDriveECC_SpatialRoutedInitialReadback( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root)
% One zero-duration initialization readback for the spatial routed candidate.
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

result = struct('schema', 'ecc_sma_spatial_routed_initial_readback_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'template_model', struct('path', template.path, 'sha256', template.sha256), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'simulation_calls', 0, 'physical_time_advanced', false, ...
    'state_imported', false, 'operating_point_written', false, ...
    'compile_completed', false, 'initial_readback_completed', false, ...
    'failure', '');

old = pwd; oldpath = path;
cleanup_path = onCleanup(@() restore(old, oldpath)); %#ok<NASGU>
addpath(repo, fullfile(repo, 'verification'));
gen = Simulink.fileGenControl('getConfig');
cleanup_gen = onCleanup(@() Simulink.fileGenControl('setConfig', 'config', gen)); %#ok<NASGU>
Simulink.fileGenControl('set', 'CacheFolder', fullfile(output_root, 'cache'), ...
    'CodeGenFolder', fullfile(output_root, 'codegen'), 'createDir', true);

model = 'ecc_sma_spatial_routed_initial_readback';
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
    cold_mass = str2double(value_or(old_map, 'cold_mass', '0.0903'));
    cold_energy = str2double(value_or(old_map, 'cold_energy', '45500'));

    new_system(model);
    cleanup_model = onCleanup(@() close_system(model, 0)); %#ok<NASGU>
    candidate = find_system('ecc_sma_routed_spatial_lib', 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', 'ecc_sma_routed_spatial.spatial_routed_inventory');
    assert(isscalar(candidate), 'Candidate library block was not found.');
    add_block(candidate{1}, [model '/Routed']);
    add_block(settings_source, [model '/SMA_ThermalLiquidSettings']);
    add_block('nesl_utility/Solver Configuration', [model '/Solver']);
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference', [model '/ThermalReference']);
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source', ...
        [model '/ThermalSource']);
    add_block('simulink/Sources/Constant', [model '/ThermalTemperature'], ...
        'Value', cold_temperature);
    add_block('nesl_utility/Simulink-PS Converter', [model '/ThermalTemperaturePS'], ...
        'Unit', 'K', 'FilteringAndDerivatives', 'zero', 'AffineConversion', 'off');
    add_line(model, 'ThermalTemperature/1', 'ThermalTemperaturePS/1');
    ps = get_param([model '/ThermalTemperaturePS'], 'PortHandles');
    src = get_param([model '/ThermalSource'], 'PortHandles');
    add_line(model, ps.RConn(1), src.RConn(1));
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
    simscape.addConnection([model '/Inlet'], 'A', [model '/SMA_ThermalLiquidSettings'], named_port([model '/SMA_ThermalLiquidSettings']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/Solver'], named_port([model '/Solver']));
    simscape.addConnection([model '/Inlet'], 'A', [model '/Routed'], 'A');
    simscape.addConnection([model '/Routed'], 'B', [model '/Outlet'], 'A');
    simscape.addConnection([model '/ThermalSource'], 'A', [model '/ThermalReference'], named_port([model '/ThermalReference']));
    simscape.addConnection([model '/Routed'], 'H', [model '/ThermalSource'], 'B');

    set_param(model, 'SolverType', 'Fixed-step', 'Solver', 'ode3', ...
        'StartTime', '0', 'StopTime', '0', 'FixedStep', '0.001', ...
        'ReturnWorkspaceOutputs', 'on', 'SaveTime', 'off', 'SaveOutput', 'off', ...
        'SaveState', 'off', 'SaveFinalState', 'off', 'SaveOperatingPoint', 'off', ...
        'LoadInitialState', 'off', 'SimscapeLogType', 'all', ...
        'SimscapeLogName', 'simlog', 'SimscapeLogLimitData', 'off', 'SimscapeLogToSDI', 'off');
    set_param(model, 'SimulationCommand', 'update');
    result.compile_completed = true;
    save_system(model, target);
    result.target_model = struct('path', target, 'sha256', file_hash(target));
    result.public_initial_targets = struct('p_reference_Pa', str2double(p_reference), ...
        'cold_temperature_K', str2double(cold_temperature), 'cold_mass_kg', cold_mass, ...
        'cold_energy_J', cold_energy, 'copied_mask_names', {copied});

    result.simulation_calls = 1;
    out = sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors', 'on'));
    result.simulation_error = out.ErrorMessage;
    result.stop_event = out.SimulationMetadata.ExecutionInfo.StopEvent;
    assert(isempty(out.ErrorMessage), '%s', out.ErrorMessage);
    node = simscape.logging.findNode(out.simlog, [model '/Routed']);
    assert(~isempty(node), 'Missing routed candidate log node.');
    keys = {'T_1','T_2','T_3','T_4','mass_offset','energy_offset','stored_mass','stored_energy'};
    readback = struct();
    for k = 1:numel(keys), readback.(keys{k}) = read_initial(node, keys{k}); end
    result.initial_readback = readback;
    result.initial_readback_completed = true;
    result.initial_comparison = struct( ...
        'mass_error_kg', readback.stored_mass.value-cold_mass, ...
        'energy_error_J', readback.stored_energy.value-cold_energy, ...
        'mass_offset_value_kg', readback.mass_offset.value, ...
        'energy_offset_value_J', readback.energy_offset.value, ...
        'strict_tolerances', struct('mass_abs_kg', 1e-9, 'energy_abs_J', 1e-6));
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

write_json(fullfile(output_root, 'initial_readback.json'), result);
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'initial_readback.json'), ...
    'sha256', file_hash(fullfile(output_root, 'initial_readback.json')), ...
    'completed', result.initial_readback_completed)));
end

function rec = read_initial(node, key)
[t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(key));
rec = struct('unit', u, 'time_s', t(1), 'value', v(1), 'sample_count', numel(v));
end
function value = value_or(map, name, fallback)
if isKey(map, name), value = map(name); else, value = fallback; end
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
