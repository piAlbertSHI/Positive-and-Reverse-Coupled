function result = Run_HeatDriveECC_SpatialRoutedFullShort( ...
    repo, c2_inputs, c2_inputs_sha256, candidate_library, candidate_library_sha256, output_root, template_selector, interface_th_cond_override, align_thermal_targets, selected_override, coordinate_targets, hydraulic_loss_scale_override, adapter_targets_json, include_private_endpoint_targets, private_endpoint_temperature_mode, private_endpoint_inventory_json, stop_time_s, local_solver_sample_time_override, template_override_path, template_override_sha256, cooldown_topology_source_path, cooldown_topology_source_sha256, private_endpoint_coordinate_targets, simulation_mode_override)
% Run one fresh full-model structural short segment with spatial routed blocks.
% This is a diagnostic probe: it never imports private state or writes an OP.
assert(strcmp(version('-release'), '2025b'));
assert(usejava('jvm'), 'HeatDriveECC:JavaRuntimeRequired', ...
    ['This runner uses Java SHA-256 verification. Start MATLAB with its ', ...
     'JVM enabled; -nojvm is not an admissible diagnostic environment.']);
if nargin < 8, interface_th_cond_override = []; end
if nargin < 9, align_thermal_targets = false; end
if nargin < 10, selected_override = {}; end
if nargin < 11, coordinate_targets = true; end
if nargin < 12, hydraulic_loss_scale_override = []; end
if nargin < 13, adapter_targets_json = ''; end
if nargin < 14, include_private_endpoint_targets = false; end
if nargin < 15, private_endpoint_temperature_mode = 'c2_inputs'; end
if nargin < 16, private_endpoint_inventory_json = ''; end
if nargin < 17, stop_time_s = 0.2; end
if nargin < 18, local_solver_sample_time_override = []; end
if nargin < 19, template_override_path = ''; end
if nargin < 20, template_override_sha256 = ''; end
if nargin < 21, cooldown_topology_source_path = ''; end
if nargin < 22, cooldown_topology_source_sha256 = ''; end
if nargin < 23, private_endpoint_coordinate_targets = true; end
    if nargin < 24, simulation_mode_override = ''; end
repo = char(repo); c2_inputs = char(c2_inputs); output_root = char(output_root);
candidate_library = char(candidate_library);
template_override_path = char(string(template_override_path));
template_override_sha256 = upper(char(string(template_override_sha256)));
cooldown_topology_source_path = char(string(cooldown_topology_source_path));
cooldown_topology_source_sha256 = upper(char(string(cooldown_topology_source_sha256)));
    simulation_mode_override = char(string(simulation_mode_override));
    assert(isempty(simulation_mode_override) || ismember(lower(simulation_mode_override), ...
        {'normal', 'accelerator'}), 'Unsupported simulation mode override.');
assert(~isfolder(output_root), 'Output root must be fresh.');
assert(islogical(include_private_endpoint_targets) && isscalar(include_private_endpoint_targets), ...
    'Private endpoint target inclusion must be an explicit logical scalar.');
assert(islogical(private_endpoint_coordinate_targets) && isscalar(private_endpoint_coordinate_targets), ...
    'Private endpoint coordinate-target inclusion must be an explicit logical scalar.');
private_endpoint_temperature_mode = char(string(private_endpoint_temperature_mode));
assert(ismember(private_endpoint_temperature_mode, {'c2_inputs', 'route_cold_temperature'}), ...
    'Unsupported private endpoint temperature mode.');
private_endpoint_inventory_json = char(string(private_endpoint_inventory_json));
assert(isempty(private_endpoint_inventory_json) || include_private_endpoint_targets, ...
    'Private endpoint inventory requires private endpoint targets.');
assert(isnumeric(stop_time_s) && isscalar(stop_time_s) && ismember(stop_time_s, [0.2 10]), ...
    'Only 0.2 s structural and 10 s seed-gate windows are supported.');
assert(isempty(local_solver_sample_time_override) || ...
    (isnumeric(local_solver_sample_time_override) && isscalar(local_solver_sample_time_override) && ...
    ismember(local_solver_sample_time_override, [5.0e-4 1.0e-3])), ...
    'Only the baseline 1 ms or bounded 0.5 ms local diagnostic step is supported.');
verify(c2_inputs, c2_inputs_sha256);
verify(candidate_library, candidate_library_sha256);
b = read_json(c2_inputs);
template = b.staged_model;
selected_template = 'staged_model';
if ~isempty(template_override_path)
    assert(~isempty(template_override_sha256), ...
        'Template override requires an explicit SHA-256.');
    template = struct('path', template_override_path, ...
        'sha256', template_override_sha256);
    selected_template = 'template_override';
elseif nargin >= 7 && strcmpi(char(template_selector), 'source_model')
    template = b.source_model;
    selected_template = 'source_model';
end
verify(template.path, template.sha256);
runtime_context_rebind = struct('enabled', false);
if isfield(b, 'runtime_context_rebind')
    rebind = b.runtime_context_rebind;
    receipt = read_json(rebind.receipt_path);
    assert(strcmp(receipt.schema, 'ecc_sma_hydraulic_runtime_rebind_v1') && ...
        same_path(receipt.derived_inputs.path, c2_inputs) && ...
        strcmpi(receipt.derived_inputs.sha256, file_hash(c2_inputs)) && ...
        same_path(receipt.controller_shadow_receipt.path, rebind.controller_shadow_receipt.path) && ...
        strcmpi(receipt.controller_shadow_receipt.sha256, rebind.controller_shadow_receipt.sha256) && ...
        same_path(receipt.build_receipt.path, rebind.build_receipt.path) && ...
        strcmpi(receipt.build_receipt.sha256, rebind.build_receipt.sha256), ...
        'Runtime source rebind receipt is not bound to these derived C2 inputs.');
    verify(rebind.controller_shadow_receipt.path, rebind.controller_shadow_receipt.sha256);
    verify(rebind.build_receipt.path, rebind.build_receipt.sha256);
    shadow = read_json(rebind.controller_shadow_receipt.path);
    build = read_json(rebind.build_receipt.path);
    assert(shadow.controller_numeric_and_command_binding_equivalent && ...
        same_path(shadow.inputs.split38_candidate_model.path, template.path) && ...
        strcmpi(shadow.inputs.split38_candidate_model.sha256, template.sha256) && ...
        same_path(build.output_model_path, template.path) && ...
        strcmpi(build.output_model_sha256, template.sha256), ...
        'Controller/build evidence is not bound to the selected template.');
    runtime_context_rebind = struct('enabled', true, ...
        'receipt_path', rebind.receipt_path, ...
        'receipt_sha256', file_hash(rebind.receipt_path), ...
        'source_exception', rebind.source_exception, ...
        'controller_shadow_sha256', file_hash(rebind.controller_shadow_receipt.path), ...
        'build_receipt_sha256', file_hash(rebind.build_receipt.path));
end
mkdir(output_root);

result = struct('schema', 'ecc_sma_spatial_routed_full_short_v1', ...
    'c2_inputs', struct('path', c2_inputs, 'sha256', file_hash(c2_inputs)), ...
    'template_model', struct('path', template.path, 'sha256', template.sha256), ...
    'candidate_library', struct('path', candidate_library, 'sha256', file_hash(candidate_library)), ...
    'runner_source_path', [mfilename('fullpath') '.m'], ...
    'runner_source_sha256', file_hash([mfilename('fullpath') '.m']), ...
    'template_selector', selected_template, ...
    'window_s', [0 stop_time_s], 'stop_time_s', stop_time_s, 'simulation_calls', 0, ...
    'physical_time_advanced', false, 'state_imported', false, ...
    'operating_point_written', false, 'compile_completed', false, ...
    'physics_completed', false, 'candidate_binding_complete', false, ...
    'original_controller_unchanged', false, ...
    'production_recovery_allowed', false, 'restart_eligible', false, ...
    'table4_eligible', false, 'failure', '', ...
    'original_flow_gate_evaluated', false, ...
    'original_flow_gate_pass', false, ...
    'original_flow_gate_reason', 'The seed flow window has not been evaluated.', ...
    'initial_condition_residuals', struct('available', false, ...
        'evaluated', false, 'scientific_gate', false, ...
        'reason', 'No post-initialization target residual receipt has been captured.'));
[execution_commit, execution_commit_source, package_manifest_sha256] = ...
    bind_execution_commit(repo, [mfilename('fullpath') '.m']);
result.execution_commit = execution_commit;
result.execution_commit_source = execution_commit_source;
result.package_manifest_sha256 = package_manifest_sha256;
result.runtime_context_rebind = runtime_context_rebind;
result.interface_th_cond_override_W_per_mK = interface_th_cond_override;
result.align_thermal_targets = align_thermal_targets;
result.selected_override = selected_override;
result.coordinate_targets = coordinate_targets;
result.hydraulic_loss_scale_override = hydraulic_loss_scale_override;
result.adapter_targets_json = adapter_targets_json;
result.include_private_endpoint_targets = include_private_endpoint_targets;
result.private_endpoint_temperature_mode = private_endpoint_temperature_mode;
result.private_endpoint_inventory_json = private_endpoint_inventory_json;
result.private_endpoint_coordinate_targets = private_endpoint_coordinate_targets;
result.template_override = struct('enabled', ~isempty(template_override_path), ...
    'path', template_override_path, 'sha256', template_override_sha256);
result.cooldown_topology_source = struct('enabled', ~isempty(cooldown_topology_source_path), ...
    'path', cooldown_topology_source_path, 'sha256', cooldown_topology_source_sha256);
    result.simulation_mode_override = simulation_mode_override;
    result.observation_contract = struct( ...
        'schema', 'ecc_sma_spatial_routed_dual_flow_observation_contract_v2', ...
        'initial_condition_residual_capture', true, ...
        'sma_flow_windows_s', [1 3.35; 6 8.35], ...
        'se_flow_windows_s', [3.8 4.7; 8.8 9.7], ...
        'se_settled_max_relative_error', 0.15, ...
        'se_settled_rms_relative_error', 0.05, ...
        'required_se_flow_names', {{'mass_flow_v1_cold_inlet_kgps', ...
            'mass_flow_v4_hot_inlet_kgps'}}, ...
        'required_se_pressure_names', {{'pump_pressure_se_stage2_port_a_MPa', ...
            'pump_pressure_se_stage2_port_b_MPa', ...
            'pump_pressure_se_stage4_port_a_MPa', ...
            'pump_pressure_se_stage4_port_b_MPa'}}, ...
        'horizon_extension_source_sha256', file_hash(fullfile(repo, ...
            'verification', 'Extend_HeatDriveECC_SMARoutedRuntimeHorizon.m')));
result.local_solver_sample_time_override = local_solver_sample_time_override;

old = pwd; oldpath = path;
cleanup_path = onCleanup(@() restore(old, oldpath)); %#ok<NASGU>
addpath(repo, fullfile(repo, 'verification'));
gen = Simulink.fileGenControl('getConfig');
cleanup_gen = onCleanup(@() Simulink.fileGenControl('setConfig', 'config', gen)); %#ok<NASGU>
Simulink.fileGenControl('set', 'CacheFolder', fullfile(output_root, 'cache'), ...
    'CodeGenFolder', fullfile(output_root, 'codegen'), 'createDir', true);

model = 'heatdrive_ecc_coupled_se21';
target = fullfile(output_root, [model '.slx']);
out = [];
try
    s = read_json(b.program.path);
    ref = read_json(b.reference.path);
    load_library(b.routed_library);
    load_library(b.staged_library);
    [~, candidate_lib] = fileparts(candidate_library);
    candidate_source = 'ecc_sma_routed_spatial.spatial_routed_inventory';
    if strcmp(candidate_lib, 'ecc_sma_routed_cell_lib')
        candidate_source = 'ecc_sma_routed_cell.spatial_routed_inventory';
    end
    add_ssc_namespace_path(repo, extractBefore(candidate_source, '.'));
    addpath(fileparts(candidate_library), '-begin');
    load_system(candidate_library);
    candidate = find_system(candidate_lib, 'SearchDepth', 1, ...
        'BlockType', 'SimscapeBlock', ...
        'SourceFile', candidate_source);
    assert(isscalar(candidate), 'Candidate spatial routed block was not found.');

    copyfile(template.path, target);
    verify(target, template.sha256);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(repo, 'verification'), s, ref, target, output_root);
    load_system(target);
    cleanup_model = onCleanup(@() close_system(model, 0)); %#ok<NASGU>
    assert(strcmpi(get_param(model, 'FileName'), ...
        char(java.io.File(target).getCanonicalPath())));
    result.model_path = target;
    result.model_sha256_before_binding = file_hash(target);
    if ~isempty(cooldown_topology_source_path)
        assert(~isempty(cooldown_topology_source_sha256), ...
            'Cooldown topology source requires an explicit SHA-256.');
        result.sma_topology_merge = merge_sma_topology( ...
            model, cooldown_topology_source_path, ...
            cooldown_topology_source_sha256, output_root);
    else
        result.sma_topology_merge = struct('enabled', false, 'complete', false);
    end
    result.solid_energy_observability = ...
        ensure_solid_energy_observability(model);
    pump_path = [model '/SMA Pressure Source (TL)'];
    controller_power_spec_before = get_param(pump_path, 'power_spec');
    controller_commands_before = Read_HeatDriveECC_SMARoutedCommands(model, ...
        ref.two_cycle_program.existing_input_horizons_s);
    source_execution = read_json(b.source_execution.path);
    verify(b.source_execution.path, b.source_execution.sha256);
    assert(strcmp(source_execution.model.sha256, b.source_model.sha256), ...
        'C2 command authority does not match its declared source model.');
    result.source_command_hash_shadow = compare_command_hashes( ...
        source_execution.commands, controller_commands_before);
    assert(result.source_command_hash_shadow.pass, ...
        'Reconstructed workspace commands differ from the frozen C2 command hashes.');
    result.source_pump_power_spec = source_execution.pump_power_spec;
    result.source_pump_power_spec_match = strcmp(controller_power_spec_before, ...
        source_execution.pump_power_spec);
    assert(result.source_pump_power_spec_match, ...
        'Candidate pump power boundary differs from the frozen C2 authority.');

    selected = {'SMA_SHEX_RoutedInventory', 'SMA_HHEX_RoutedInventory'};
    if ~isempty(selected_override), selected = selected_override; end
    if isscalar(selected) && strcmp(selected{1}, '__none__'), selected = {}; end
    records = cell(1, numel(selected));
    old_maps = cell(1, numel(selected));
    for k = 1:numel(selected)
        old_block = [model '/' selected{k}];
        old_names = get_param(old_block, 'MaskNames');
        old_values = get_param(old_block, 'MaskValues');
        old_maps{k} = containers.Map(old_names, old_values);
        replace_block(model, 'Name', selected{k}, candidate{1}, 'noprompt');
        new_block = [model '/' selected{k}];
        [copied, missing] = copy_common_mask_values(old_names, old_values, new_block);
        cell_initial_parameters = apply_cell_initial_parameters(new_block, old_maps{k});
        interface_parameters = apply_interface_override(new_block, interface_th_cond_override);
        hydraulic_parameters = apply_hydraulic_loss_override(new_block, hydraulic_loss_scale_override);
        records{k} = struct('path', new_block, ...
            'copied_mask_names', {copied}, 'missing_old_mask_names', {missing}, ...
            'cell_initial_parameters', cell_initial_parameters, ...
            'interface_parameters', interface_parameters, ...
            'hydraulic_parameters', hydraulic_parameters, ...
            'new_source_file', get_param(new_block, 'SourceFile'));
    end
    result.replaced_blocks = records;
    result.candidate_binding_complete = true;

    target_contract = ref.retained_public_targets;
    adapter_target_package_sha256 = '';
    if ~isempty(adapter_targets_json)
        adapter = read_json(adapter_targets_json);
        assert(adapter.source_model_identity_match && ~adapter.model_operating_point_imported && ...
            ~adapter.production_recovery_allowed && adapter.simulation_calls == 0, ...
            'Adapter target package is not an admissible public diagnostic contract.');
        target_contract = adapter.targets;
        result.adapter_target_package = struct('path', adapter_targets_json, ...
            'sha256', file_hash(adapter_targets_json), 'target_count', numel(target_contract));
        adapter_target_package_sha256 = result.adapter_target_package.sha256;
    end
    point = simscape.op.OperatingPoint;
    skipped_targets = {};
    selected_paths = cellfun(@(name) [model '/' name], selected, 'UniformOutput', false);
    result.spatial_cell_initial_targets = struct();
    result.thermal_target_alignment = struct('enabled', align_thermal_targets, 'count', 0, 'paths', {{}});
    shex_cold_temperature = numeric_mask([model '/SMA_SHEX_RoutedInventory'], 'cold_temperature', 393.15);
    hhex_cold_temperature = numeric_mask([model '/SMA_HHEX_RoutedInventory'], 'cold_temperature', 303.15);
    for q = target_contract(:).'
        block_path = char(q.block_path);
        if any(strcmp(block_path, selected_paths))
            skipped_targets{end+1} = char(q.path); %#ok<AGROW>
            continue
        end
        target_value = q.value;
        if align_thermal_targets && strcmp(char(q.state_name), 'T') && ...
                contains(char(q.path), 'HotSinkMass/T') && strcmp(char(q.unit), 'K')
            if q.value > 350
                target_value = shex_cold_temperature;
            else
                target_value = hhex_cold_temperature;
            end
            result.thermal_target_alignment.count = result.thermal_target_alignment.count + 1;
            result.thermal_target_alignment.paths{end+1} = char(q.path); %#ok<AGROW>
        end
        point = set(point, q.path, simscape.op.Target(target_value, q.unit, q.priority));
    end
    for k = 1:numel(selected)
        block = selected_paths{k};
        p_reference = numeric_mask(block, 'p_reference', 850911);
        cold_temperature = numeric_mask(block, 'cold_temperature', 300);
        key = matlab.lang.makeValidName(selected{k});
        result.spatial_cell_initial_targets.(key) = struct( ...
            'p_reference_Pa', p_reference, 'cold_temperature_K', cold_temperature, ...
            'cells', 4, 'public_contract', true, 'explicit_coordinate_targets', coordinate_targets);
        if coordinate_targets
            for cell_index = 1:4
                point = set(point, sprintf('%s/cell_%d/p_I', selected{k}, cell_index), ...
                    simscape.op.Target(p_reference, 'Pa', 'Low'));
                point = set(point, sprintf('%s/cell_%d/T_I', selected{k}, cell_index), ...
                    simscape.op.Target(cold_temperature, 'K', 'High'));
            end
        end
    end
    assignin('base', 'cold_public_targets', point);
    endpoint_source_model_sha256 = b.source_model.sha256;
    result.endpoint_target_source_model_sha256 = endpoint_source_model_sha256;
    result.endpoint_target_selected_template_sha256 = template.sha256;
    private_endpoint_targets = build_private_endpoint_targets(b, model, ...
        endpoint_source_model_sha256, ...
        include_private_endpoint_targets && private_endpoint_coordinate_targets, ...
        private_endpoint_temperature_mode);
    for q = private_endpoint_targets(:).'
        point = set(point, q.path, simscape.op.Target(q.value, q.unit, q.priority));
    end
    private_endpoint_inventory_targets = build_private_endpoint_inventory_targets( ...
        private_endpoint_inventory_json, model, endpoint_source_model_sha256);
    for q = private_endpoint_inventory_targets(:).'
        point = set(point, q.path, simscape.op.Target(q.value, q.unit, q.priority));
    end
    assignin('base', 'cold_public_targets', point);
    result.public_target_count = numel(target_contract) - numel(skipped_targets);
    result.skipped_replaced_block_targets = skipped_targets;
    result.private_endpoint_target_count = numel(private_endpoint_targets);
    result.private_endpoint_targets = private_endpoint_targets;
    result.private_endpoint_inventory_target_count = numel(private_endpoint_inventory_targets);
    result.private_endpoint_inventory_targets = private_endpoint_inventory_targets;

    set_param(model, 'LoadInitialState', 'off', 'SaveTime', 'off', ...
        'SaveState', 'off', 'SaveFinalState', 'off', 'SaveOperatingPoint', 'off', ...
        'StartTime', '0', 'StopTime', num2str(stop_time_s, '%.17g'), 'ReturnWorkspaceOutputs', 'on', ...
        'SimscapeUseOperatingPoints', 'on', 'SimscapeOperatingPoint', 'cold_public_targets', ...
        'SimscapeLogType', 'all', 'SimscapeLogName', 'simlog', ...
        'SimscapeLogLimitData', 'off', 'SimscapeLogToSDI', 'off');
    if ~isempty(simulation_mode_override)
        set_param(model, 'SimulationMode', simulation_mode_override);
    end
    if ~isempty(local_solver_sample_time_override)
        solver_blocks = find_system(model, 'LookUnderMasks', 'all', ...
            'FollowLinks', 'on', 'MaskType', 'Solver Configuration');
        if isempty(solver_blocks)
            solver_blocks = find_system(model, 'LookUnderMasks', 'all', ...
                'FollowLinks', 'on', 'Name', 'Solver Configuration');
        end
        assert(~isempty(solver_blocks), 'No Solver Configuration block for local-step diagnostic.');
        set_param(model, 'FixedStep', ...
            num2str(local_solver_sample_time_override, '%.17g'));
        for solver_idx = 1:numel(solver_blocks)
            set_param(solver_blocks{solver_idx}, 'UseLocalSolver', 'on', ...
                'LocalSolverChoice', 'NE_BACKWARD_EULER_ADVANCER', ...
                'DoFixedCost', 'off');
            set_param(solver_blocks{solver_idx}, 'LocalSolverSampleTime', ...
                num2str(local_solver_sample_time_override, '%.17g'));
        end
    end
    controller_commands_after = Read_HeatDriveECC_SMARoutedCommands(model, ...
        ref.two_cycle_program.existing_input_horizons_s);
    result.original_controller_unchanged = ...
        strcmp(get_param(pump_path, 'power_spec'), controller_power_spec_before) && ...
        isequaln(controller_commands_after, controller_commands_before);
    result.controller_command_snapshot = controller_commands_after;

    result.solver_contract = struct( ...
        'solver', get_param(model, 'Solver'), ...
        'fixed_step', get_param(model, 'FixedStep'), ...
        'simulation_mode', get_param(model, 'SimulationMode'), ...
        'start_time_s', 0, 'stop_time_s', stop_time_s, ...
        'local_solver_sample_time_override', local_solver_sample_time_override);
    result.solver_contract_sha256 = sha256_json(result.solver_contract);
    result.initial_state_contract = struct( ...
        'reference_sha256', b.reference.sha256, ...
        'adapter_target_package_sha256', adapter_target_package_sha256, ...
        'source_model_sha256', b.source_model.sha256, ...
        'candidate_model_sha256', template.sha256, ...
        'spatial_cell_initial_targets', result.spatial_cell_initial_targets, ...
        'private_endpoint_targets', result.private_endpoint_targets, ...
        'private_endpoint_inventory_targets', result.private_endpoint_inventory_targets, ...
        'coordinate_targets', coordinate_targets, ...
        'private_endpoint_coordinate_targets', private_endpoint_coordinate_targets, ...
        'private_endpoint_temperature_mode', private_endpoint_temperature_mode);
    result.initial_state_contract_sha256 = sha256_json(result.initial_state_contract);
    % Wrap an empty cell as a value. Passing {} directly to struct() creates
    % a 0x0 struct and collapses jsonencode() to [], which would make distinct
    % diagnostic observation contracts share one hash.
    result.input_contract = struct( ...
        'c2_inputs_sha256', result.c2_inputs.sha256, ...
        'template_model_sha256', template.sha256, ...
        'candidate_library_sha256', result.candidate_library.sha256, ...
        'runner_source_sha256', result.runner_source_sha256, ...
        'runtime_source_change_sha256', runtime_source_change_sha(runtime_context_rebind), ...
        'controller_shadow_sha256', runtime_controller_shadow_sha(runtime_context_rebind), ...
        'build_receipt_model_sha256', runtime_build_model_sha(runtime_context_rebind), ...
        'source_command_hash_shadow', result.source_command_hash_shadow, ...
        'source_pump_power_spec', result.source_pump_power_spec, ...
        'controller_unchanged', result.original_controller_unchanged, ...
        'selected_override', {selected_override}, ...
        'hydraulic_loss_scale_override', hydraulic_loss_scale_override, ...
        'interface_th_cond_override_W_per_mK', interface_th_cond_override, ...
        'thermal_target_alignment', align_thermal_targets, ...
        'cooldown_topology_source', result.cooldown_topology_source, ...
        'observation_contract', result.observation_contract, ...
        'simulation_mode_override', simulation_mode_override);
    result.input_contract_sha256 = sha256_json(result.input_contract);
    assert_new_campaign_execution(repo, result.c2_inputs.sha256, ...
        result.model_sha256_before_binding, result.input_contract_sha256, ...
        result.initial_state_contract_sha256, result.solver_contract_sha256);

    set_param(model, 'SimulationCommand', 'update');
    result.compile_completed = true;
    save_system(model, target);
    result.target_model = struct('path', target, 'sha256', file_hash(target));

    HeatDriveECC_ObserverContext('register', model, fullfile(output_root, 'solver_time.json'));
    observer_cleanup = onCleanup(@() HeatDriveECC_ObserverContext('clear', model)); %#ok<NASGU>
    input = Simulink.SimulationInput(model).setVariable('cold_public_targets', point) ...
        .setModelParameter('CaptureErrors', 'on', 'StopTime', num2str(stop_time_s, '%.17g'));
    result.simulation_calls = 1;
    fprintf('SCIENTIFIC_SEGMENT_START full_spatial_routed_short=0..%g\n', stop_time_s);
    timer = tic;
    out = sim(input);
    result.sim_wall_s = toc(timer);
    result.solver_event = out.SimulationMetadata.ExecutionInfo.StopEvent;
    result.sim_error = out.ErrorMessage;
    result.physics_completed = strcmp(result.solver_event, 'ReachedStopTime') && isempty(result.sim_error);
    if result.physics_completed
        result.initial_condition_residuals = capture_initial_condition_residuals( ...
            out.simlog, model, target_contract, private_endpoint_targets, ...
            private_endpoint_inventory_targets, selected, coordinate_targets);
    end

    result.routed_ledgers = struct();
    result.internal_flow_probes = struct();
    result.aggregate_diagnostic = struct();
    result.pressure_probes = struct();
    if result.physics_completed
        assert(isprop(out, 'simlog'), 'Physics completed but Simscape log is missing.');
        for k = 1:numel(selected)
            path_name = [model '/' selected{k}];
            node = simscape.logging.findNode(out.simlog, path_name);
            assert(~isempty(node), 'Missing candidate log node: %s', path_name);
            aggregate = struct('stored_mass', read_series(node, 'stored_mass'), ...
                'stored_energy', read_series(node, 'stored_energy'));
            aux_capacity = numeric_mask(path_name, 'auxiliary_capacity', 0);
            aux_reference = numeric_mask(path_name, 'auxiliary_reference_temperature', ...
                numeric_mask(path_name, 'cold_temperature', 300));
            preload = numeric_mask(path_name, 'frozen_preload_datum', 0);
            volume = numeric_mask(path_name, 'nominal_volume', 0);
            assert(volume > 0, 'Missing candidate nominal volume: %s', path_name);
            ledger = Extract_HeatDriveECC_SpatialRoutedInternalLedger(out.simlog, path_name, ...
                volume, aux_capacity, aux_reference, preload, aggregate);
            flow = inspect_flow_leaves(out.simlog, path_name);
            ledger.exact_cell_mass_balance_residual_kg = ...
                (ledger.mass_final_kg - ledger.mass_initial_kg) - flow.total_mdot_integral_kg;
            ledger.mass_quadrature_half_range_kg = ...
                flow.mass_quadrature_half_range_kg;
            ledger.mass_numerical_screen_tolerance_kg = ...
                1.0e-8 + flow.mass_quadrature_half_range_kg;
            ledger.mass_numerical_screen_pass = ...
                abs(ledger.exact_cell_mass_balance_residual_kg) <= ...
                ledger.mass_numerical_screen_tolerance_kg;
            ledger.raw_cell_energy_balance_with_H_residual_J = ...
                (ledger.energy_final_J - ledger.energy_initial_J) - ...
                flow.total_energy_integral_with_H_J;
            ledger.exact_cell_energy_balance_with_H_residual_J = ...
                (ledger.energy_final_J - ledger.energy_initial_J - ...
                ledger.auxiliary_energy_change_J) - ...
                flow.total_energy_integral_with_H_J;
            ledger.auxiliary_energy_change_included = true;
            ledger.energy_quadrature_half_range_J = ...
                flow.energy_quadrature_half_range_J;
            energy_scale = max([1, abs(ledger.energy_initial_J), ...
                abs(ledger.energy_final_J)]);
            ledger.energy_numerical_screen_tolerance_J = max(1.0e-3, ...
                1.0e-6 * energy_scale + flow.energy_quadrature_half_range_J);
            ledger.energy_numerical_screen_pass = ...
                abs(ledger.exact_cell_energy_balance_with_H_residual_J) <= ...
                ledger.energy_numerical_screen_tolerance_J;
            ledger.exact_cell_mass_integral_kg = flow.total_mdot_integral_kg;
            ledger.exact_cell_energy_integral_with_H_J = flow.total_energy_integral_with_H_J;
            key = matlab.lang.makeValidName(selected{k});
            result.routed_ledgers.(key) = ledger;
            result.internal_flow_probes.(key) = flow;
            result.aggregate_diagnostic.(key) = aggregate;
        end
        result.pressure_probes = inspect_pressure_leaves(out.simlog, model, selected);
        result.physical_time_advanced = any(structfun( ...
            @(x) x.sample_count > 1 && x.time_s(end) > 0, result.routed_ledgers));
        if stop_time_s == 10
            result.seed_gate = capture_seed_gate_signals(out, output_root, ...
                result.routed_ledgers, model);
            result.original_flow_gate_evaluated = ...
                isfield(result.seed_gate.flow_gate, 'evaluated') && ...
                result.seed_gate.flow_gate.evaluated;
            result.original_flow_gate_pass = ...
                result.original_flow_gate_evaluated && ...
                result.seed_gate.flow_gate.pass;
            if result.original_flow_gate_evaluated
                result.original_flow_gate_reason = ...
                    'The 10 s flow windows were evaluated; see seed_gate.flow_gate.';
            else
                result.original_flow_gate_reason = ...
                    'The 10 s seed flow signals were incomplete; no flow pass is claimed.';
            end
        else
            result.original_flow_gate_evaluated = false;
            result.original_flow_gate_pass = false;
            result.original_flow_gate_reason = ...
                'The 0.2 s structural probe is not a steady flow-window test.';
        end
    else
        result.rejected_diagnostic = true;
        result.rejection_reason = 'Full-model short segment did not reach the requested stop time.';
        result.original_flow_gate_evaluated = false;
        result.original_flow_gate_reason = ...
            'The structural probe failed before a steady flow window; no flow claim is released.';
    end
catch err
    result.failure = getReport(err, 'extended', 'hyperlinks', 'off');
    try, bdclose('all'); catch, end
end

% Keep the JSON receipt as a compact audit index. The full signal vectors are
% already bound by seed_gate_signals.mat; duplicating them in JSON increased
% teardown memory pressure without adding gate evidence.
clear out
write_json(fullfile(output_root, 'execution.json'), ...
    compact_execution_receipt(result));
fprintf('FINAL_JSON=%s\n', jsonencode(struct('path', fullfile(output_root, 'execution.json'), ...
    'sha256', file_hash(fullfile(output_root, 'execution.json')), ...
    'completed', result.physics_completed, 'failure', result.failure)));
end

function receipt = compact_execution_receipt(result)
receipt = compact_receipt_value(result);
receipt.execution_receipt_compaction = struct( ...
    'schema', 'ecc_sma_compact_execution_receipt_v1', ...
    'large_numeric_vectors_removed', true, ...
    'full_signal_authority', 'seed_gate_signals.mat', ...
    'full_signal_sha256', get_seed_mat_sha(result));
end

function value = compact_receipt_value(value)
if isstruct(value)
    for idx = 1:numel(value)
        names = fieldnames(value(idx));
        for name_idx = 1:numel(names)
            name = names{name_idx};
            value(idx).(name) = compact_receipt_value(value(idx).(name));
        end
    end
elseif isnumeric(value) || islogical(value)
    if numel(value) > 64
        finite_values = value(isfinite(value));
        if isempty(finite_values)
            min_value = NaN; max_value = NaN;
        else
            min_value = min(finite_values); max_value = max(finite_values);
        end
        value = struct('schema', 'omitted_numeric_series_v1', ...
            'class', class(value), 'size', size(value), ...
            'sample_count', numel(value), 'min', min_value, ...
            'max', max_value);
    end
elseif iscell(value)
    for idx = 1:numel(value)
        value{idx} = compact_receipt_value(value{idx});
    end
end
end

function value = get_seed_mat_sha(result)
value = '';
if isfield(result, 'seed_gate') && isstruct(result.seed_gate) && ...
        isfield(result.seed_gate, 'mat_sha256')
    value = result.seed_gate.mat_sha256;
end
end

function [copied, missing] = copy_common_mask_values(old_names, old_values, new_block)
old = containers.Map(old_names, old_values);
new_names = get_param(new_block, 'MaskNames');
copied = {}; missing = {};
for k = 1:numel(old_names)
    name = old_names{k};
    if ismember(name, {'ComponentPath','ComponentVariants','ComponentVariantNames','ClassName','SchemaVersion'}), continue; end
    if ~ismember(name, new_names)
        missing{end+1} = name; %#ok<AGROW>
        continue
    end
    try
        set_param(new_block, name, old(name));
        copied{end+1} = name; %#ok<AGROW>
    catch
        missing{end+1} = name; %#ok<AGROW>
    end
end
end

function result = merge_sma_topology(model, source_path, source_sha256, output_root)
% Keep the selected controller model and replace only its SMA physical
% subsystem with an independently hashed full hold/cooldown topology.
% This is a diagnostic structural merge; no operating point or state is
% transferred between the two model versions.
verify(source_path, source_sha256);
source_copy = fullfile(output_root, 'cooldown_topology_template.slx');
copyfile(source_path, source_copy, 'f');
assert(strcmp(file_hash(source_copy), source_sha256), ...
    'Copied cooldown topology source changed during staging.');
[~, source_model] = fileparts(source_copy);
load_system(source_copy);
cleanup_source = onCleanup(@() close_system(source_model, 0)); %#ok<NASGU>
source_sma = [source_model '/SMA'];
target_sma = [model '/SMA'];
assert(block_exists(source_sma) && block_exists(target_sma), ...
    'Both source and target SMA subsystems are required for the merge.');
before_gates = find_system(target_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownThermalGate_[0-9]{3}$');
before_pipes = find_system(target_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownPipe_[0-9]{3}$');
source_gates = find_system(source_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownThermalGate_[0-9]{3}$');
source_pipes = find_system(source_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownPipe_[0-9]{3}$');
assert(numel(source_gates) == 21 && numel(source_pipes) == 21, ...
    'Cooldown topology source must expose exactly 21 gates and 21 pipes.');
replace_block(model, 'Name', 'SMA', source_sma, 'noprompt');
after_gates = find_system(target_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownThermalGate_[0-9]{3}$');
after_pipes = find_system(target_sma, 'SearchDepth', 1, ...
    'RegExp', 'on', 'Name', '^CooldownPipe_[0-9]{3}$');
result = struct('enabled', true, 'complete', numel(after_gates) == 21 && ...
    numel(after_pipes) == 21, 'source_path', source_path, ...
    'source_sha256', source_sha256, 'staged_source_path', source_copy, ...
    'staged_source_sha256', file_hash(source_copy), ...
    'target_sma_path', target_sma, ...
    'target_cooldown_gates_before', numel(before_gates), ...
    'target_cooldown_pipes_before', numel(before_pipes), ...
    'source_cooldown_gates', numel(source_gates), ...
    'source_cooldown_pipes', numel(source_pipes), ...
    'target_cooldown_gates_after', numel(after_gates), ...
    'target_cooldown_pipes_after', numel(after_pipes), ...
    'state_imported', false, 'operating_point_imported', false);
assert(result.complete, 'SMA cooldown topology merge did not produce 21/21 blocks.');
end

function result = ensure_solid_energy_observability(model)
% Add only diagnostic heat-flow readback to the in-memory model.
% The conserving network is left unchanged; missing probes remain a gate
% failure rather than being replaced by inferred or reconstructed signals.
entries = {};
for component = {'SMA', 'SE'}
    component_name = component{1};
    groups = {'Hold'};
    if strcmp(component_name, 'SMA')
        groups = {'Hold', 'Cooldown'};
    end
    for group = groups
        group_name = group{1};
        for node_index = 1:21
            entries{end + 1} = ensure_heat_flow_probe( ...
                model, component_name, group_name, node_index); %#ok<AGROW>
        end
    end
end
available = cellfun(@(x) logical(x.available), entries);
result = struct('schema', 'ecc_sma_solid_energy_observability_v1', ...
    'required_count', numel(entries), 'available_count', nnz(available), ...
    'complete', all(available), 'records', {entries});
end

function record = ensure_heat_flow_probe(model, component_name, group_name, node_index)
parent = [model '/' component_name];
gate_name = sprintf('%sThermalGate_%03d', group_name, node_index);
probe_base = sprintf('%s%sNode%02dHeatFlow', ...
    component_name, group_name, node_index);
variable_name = sprintf('%s_%s_node%02d_heatflow_W', ...
    lower(component_name), lower(group_name), node_index);
gate_path = [parent '/' gate_name];
sensor_path = [parent '/' probe_base 'Sensor'];
ps_path = [parent '/' probe_base 'PS'];
sink_path = [parent '/ToWorkspace_' variable_name];
record = struct('component', component_name, 'group', group_name, ...
    'node', node_index, 'gate_path', gate_path, 'sensor_path', sensor_path, ...
    'ps_path', ps_path, 'workspace_path', sink_path, 'available', false, ...
    'created_sensor', false, 'created_ps', false, 'created_workspace', false, ...
    'reason', '');
if ~block_exists(gate_path)
    record.reason = 'missing_thermal_gate';
    return;
end

gate_port = block_port(gate_path, 'RConn', 1);
downstream_port = find_heat_flow_downstream(sensor_path, gate_port);
if downstream_port == -1
    record.reason = 'missing_downstream_conserving_port';
    return;
end

% Rebuild only the local ideal-sensor branch when the source copy has an
% incomplete or stale probe. This does not alter the gate's thermal path.
delete_block_with_lines(sink_path);
delete_block_with_lines(ps_path);
delete_block_with_lines(sensor_path);
delete_line_at_port_local(gate_port);
delete_line_at_port_local(downstream_port);

position = [960 + 520 * strcmp(group_name, 'Cooldown'), ...
    1100 + 36 * (node_index - 1)];
add_block(sprintf('fl_lib/Thermal/Thermal Sensors/Heat Flow Rate\nSensor'), ...
    sensor_path, 'Position', [position position + [50 28]]);
record.created_sensor = true;
add_block('nesl_utility/PS-Simulink Converter', ps_path, ...
    'Position', [position(1) + 85 position(2) + 3 ...
                 position(1) + 115 position(2) + 25], ...
    'VectorFormat', '1-D array', 'Unit', 'W');
record.created_ps = true;
add_block('simulink/Sinks/To Workspace', sink_path, ...
    'VariableName', variable_name, ...
    'SaveFormat', 'Structure With Time', ...
    'Position', [position(1) + 140 position(2) ...
                 position(1) + 455 position(2) + 25]);
record.created_workspace = true;

add_line_if_open(parent, gate_port, block_port(sensor_path, 'LConn', 1));
sensor_ports = get_param(sensor_path, 'PortHandles');
add_line_if_open(parent, sensor_ports.RConn(2), downstream_port);
add_line_if_open(parent, sensor_ports.RConn(1), block_port(ps_path, 'LConn', 1));
add_line_if_open(parent, block_port(ps_path, 'Outport', 1), ...
    block_port(sink_path, 'Inport', 1));
record.available = true;
end

function tf = block_exists(path_name)
handle = getSimulinkBlockHandle(path_name);
tf = isnumeric(handle) && isscalar(handle) && handle ~= -1;
end

function handle = block_port(path_name, kind, index)
ports = get_param(path_name, 'PortHandles');
handles = ports.(kind);
assert(numel(handles) >= index, 'Missing %s port %d: %s', kind, index, path_name);
handle = handles(index);
end

function delete_block_with_lines(path_name)
if ~block_exists(path_name), return; end
try
    ports = get_param(path_name, 'PortHandles');
    kinds = {'Inport', 'Outport', 'LConn', 'RConn'};
    for kind = kinds
        handles = ports.(kind{1});
        for index = 1:numel(handles)
            delete_line_at_port_local(handles(index));
        end
    end
catch
end
delete_block(path_name);
end

function delete_line_at_port_local(port_handle)
try
    line_handle = get_param(port_handle, 'Line');
    if isnumeric(line_handle) && isscalar(line_handle) && line_handle ~= -1
        delete_line(line_handle);
    end
catch
end
end

function add_line_if_open(parent, source_port, destination_port)
try
    add_line(parent, source_port, destination_port, 'autorouting', 'on');
catch exception
    % A pre-existing identical line is harmless; any other failure is not.
    source_line = get_param(source_port, 'Line');
    destination_line = get_param(destination_port, 'Line');
    if ~(isnumeric(source_line) && isscalar(source_line) && ...
            source_line ~= -1 && isequal(source_line, destination_line))
        rethrow(exception);
    end
end
end

function downstream_port = find_heat_flow_downstream(sensor_path, gate_port)
downstream_port = -1;
if block_exists(sensor_path)
    try
        ports = get_param(sensor_path, 'PortHandles');
        for index = 1:numel(ports.RConn)
            candidate = opposite_line_port(ports.RConn(index));
            if candidate ~= -1
                parent_name = getfullname(get_param(candidate, 'Parent'));
                if ~strcmp(parent_name, sensor_path) && ...
                        ~contains(parent_name, 'HeatFlowPS') && ...
                        ~endsWith(parent_name, 'PS')
                    downstream_port = candidate;
                    return;
                end
            end
        end
    catch
    end
end

% If no sensor exists, recover the other endpoint of the gate's conserving
% line before the new sensor is inserted.
try
    candidate = opposite_line_port(gate_port);
    if candidate ~= -1
        downstream_port = candidate;
    end
catch
end
end

function candidate = opposite_line_port(port_handle)
candidate = -1;
line_handle = get_param(port_handle, 'Line');
if ~(isnumeric(line_handle) && isscalar(line_handle) && line_handle ~= -1)
    return;
end
ports = [get_param(line_handle, 'SrcPortHandle'); ...
         get_param(line_handle, 'DstPortHandle')];
ports = ports(ports ~= -1 & ports ~= port_handle);
if ~isempty(ports), candidate = ports(1); end
end

function record = apply_cell_initial_parameters(new_block, old_map)
p_reference = str2double(value_or(old_map, 'p_reference', '850911'));
cold_temperature = str2double(value_or(old_map, 'cold_temperature', '300'));
assert(isfinite(p_reference) && isfinite(cold_temperature));
record = struct('p_reference_Pa', p_reference, 'cold_temperature_K', cold_temperature, 'cell_count', 4);
for k = 1:4
    p_name = sprintf('cell_p0_%d', k);
    t_name = sprintf('cell_T0_%d', k);
    assert(ismember(p_name, get_param(new_block, 'MaskNames')) && ...
        ismember(t_name, get_param(new_block, 'MaskNames')));
    set_param(new_block, p_name, num2str(p_reference, 17));
    set_param(new_block, t_name, num2str(cold_temperature, 17));
end
end

function record = apply_interface_override(new_block, override)
record = struct('applied', false, 'value_W_per_mK', []);
if isempty(override), return; end
names = get_param(new_block, 'MaskNames');
if ~ismember('interface_th_cond', names), return; end
assert(isfinite(override) && override > 0);
set_param(new_block, 'interface_th_cond', num2str(override, 17));
record.applied = true;
record.value_W_per_mK = override;
if ismember('interface_th_cond_unit', names)
    set_param(new_block, 'interface_th_cond_unit', 'W/(m*K)');
end
end

function record = apply_hydraulic_loss_override(new_block, override)
record = struct('applied', false, 'value', []);
if isempty(override), return; end
names = get_param(new_block, 'MaskNames');
if ~ismember('hydraulic_loss_scale', names), return; end
assert(isfinite(override) && override >= 0);
set_param(new_block, 'hydraulic_loss_scale', num2str(override, 17));
record.applied = true;
record.value = override;
end

function result = inspect_pressure_leaves(log, model, selected)
result = struct();
for k = 1:numel(selected)
    path_name = [model '/' selected{k}];
    node = simscape.logging.findNode(log, path_name);
    key = matlab.lang.makeValidName(selected{k});
    result.(key) = struct('p_A', read_series(node, 'p_A'), 'p_B', read_series(node, 'p_B'));
end
end

function result = inspect_flow_leaves(log, path_name)
result = struct('cells', struct(), 'min_abs_mdot_A_kg_s', inf, ...
    'max_abs_mdot_A_kg_s', 0, 'min_abs_mdot_B_kg_s', inf, ...
    'max_abs_mdot_B_kg_s', 0, 'nonzero_flow_observed', false, ...
    'total_mdot_integral_kg', 0, ...
    'total_mass_left_endpoint_integral_kg', 0, ...
    'total_mass_right_endpoint_integral_kg', 0, ...
    'mass_quadrature_half_range_kg', 0, ...
    'total_energy_integral_with_H_J', 0, ...
    'total_energy_left_endpoint_integral_J', 0, ...
    'total_energy_right_endpoint_integral_J', 0, ...
    'energy_quadrature_half_range_J', 0);
for k = 1:4
    node = simscape.logging.findNode(log, sprintf('%s/cell_%d', path_name, k));
    assert(~isempty(node), 'Missing candidate cell log node: %s/cell_%d', path_name, k);
    a = read_series(node, 'mdot_A'); b = read_series(node, 'mdot_B');
    phi_a = read_series(node, 'Phi_A'); phi_b = read_series(node, 'Phi_B'); q_h = read_series(node, 'Q_H');
    assert(isequal(a.time_s, b.time_s) && isequal(a.time_s, phi_a.time_s) && ...
        isequal(a.time_s, phi_b.time_s) && isequal(a.time_s, q_h.time_s));
    result.cells.(sprintf('cell_%d', k)) = struct('mdot_A', a, 'mdot_B', b, ...
        'Phi_A', phi_a, 'Phi_B', phi_b, 'Q_H', q_h);
    mass_rate = a.values + b.values;
    dt = diff(a.time_s);
    result.total_mdot_integral_kg = result.total_mdot_integral_kg + ...
        trapz(a.time_s, mass_rate);
    result.total_mass_left_endpoint_integral_kg = ...
        result.total_mass_left_endpoint_integral_kg + sum(mass_rate(1:end-1) .* dt);
    result.total_mass_right_endpoint_integral_kg = ...
        result.total_mass_right_endpoint_integral_kg + sum(mass_rate(2:end) .* dt);
    power = phi_a.values * power_scale(phi_a.unit) + ...
        phi_b.values * power_scale(phi_b.unit) + q_h.values * power_scale(q_h.unit);
    dt = diff(phi_a.time_s);
    result.total_energy_integral_with_H_J = result.total_energy_integral_with_H_J + ...
        trapz(phi_a.time_s, power);
    result.total_energy_left_endpoint_integral_J = ...
        result.total_energy_left_endpoint_integral_J + sum(power(1:end-1) .* dt);
    result.total_energy_right_endpoint_integral_J = ...
        result.total_energy_right_endpoint_integral_J + sum(power(2:end) .* dt);
    result.min_abs_mdot_A_kg_s = min(result.min_abs_mdot_A_kg_s, min(abs(a.values)));
    result.max_abs_mdot_A_kg_s = max(result.max_abs_mdot_A_kg_s, max(abs(a.values)));
    result.min_abs_mdot_B_kg_s = min(result.min_abs_mdot_B_kg_s, min(abs(b.values)));
    result.max_abs_mdot_B_kg_s = max(result.max_abs_mdot_B_kg_s, max(abs(b.values)));
    result.nonzero_flow_observed = result.nonzero_flow_observed || any(abs(a.values) > 0) || any(abs(b.values) > 0);
end
result.mass_quadrature_half_range_kg = 0.5 * abs( ...
    result.total_mass_left_endpoint_integral_kg - ...
    result.total_mass_right_endpoint_integral_kg);
result.energy_quadrature_half_range_J = 0.5 * abs( ...
    result.total_energy_left_endpoint_integral_J - ...
    result.total_energy_right_endpoint_integral_J);
end

function scale = power_scale(unit)
unit = char(unit);
if strcmp(unit, 'W') || strcmp(unit, 'J/s')
    scale = 1;
elseif strcmp(unit, 'kW')
    scale = 1e3;
elseif strcmp(unit, 'mW')
    scale = 1e-3;
else
    error('Unsupported power unit in exact cell ledger: %s', unit);
end
end

function result = read_series(node, key)
[t, v, u] = Read_HeatDriveECC_NativeSeries(node.child(key));
assert(~isempty(t) && ~isempty(v), 'Empty log leaf: %s', key);
result = struct('unit', u, 'time_s', t(:), 'values', v(:), ...
    'initial', v(1), 'final', v(end), 'min', min(v), 'max', max(v), ...
    'sample_count', numel(v));
end

function receipt = capture_initial_condition_residuals(simlog, model, ...
    target_contract, private_targets, inventory_targets, selected, coordinate_targets)
% Capture the actual first logged values after Simscape initialization.
% This is diagnostic evidence only; it does not add or change a scientific gate.
records = struct('path', {}, 'state_name', {}, 'priority', {}, ...
    'expected', {}, 'expected_unit', {}, 'actual', {}, 'actual_unit', {}, ...
    'residual', {}, 'relative_abs_residual', {}, 'status', {}, 'error', {});
missing = {};
selected_paths = cellfun(@(name) [model '/' name], selected, 'UniformOutput', false);
for k = 1:numel(target_contract)
    q = target_contract(k);
    if any(strcmp(char(q.block_path), selected_paths)), continue; end
    records(end + 1) = inspect_initial_target(simlog, model, ...
        char(q.path), char(q.state_name), q.value, char(q.unit), char(q.priority)); %#ok<AGROW>
end
for k = 1:numel(private_targets)
    q = private_targets(k);
    records(end + 1) = inspect_initial_target(simlog, model, ...
        char(q.path), char(q.state_name), q.value, char(q.unit), char(q.priority)); %#ok<AGROW>
end
for k = 1:numel(inventory_targets)
    q = inventory_targets(k);
    records(end + 1) = inspect_initial_target(simlog, model, ...
        char(q.path), char(q.state_name), q.value, char(q.unit), char(q.priority)); %#ok<AGROW>
end
if coordinate_targets
    for k = 1:numel(selected)
        block = selected{k};
        p_reference = numeric_mask([model '/' block], 'p_reference', 850911);
        cold_temperature = numeric_mask([model '/' block], 'cold_temperature', 300);
        for cell_index = 1:4
            records(end + 1) = inspect_initial_target(simlog, model, ... %#ok<AGROW>
                sprintf('%s/cell_%d/p_I', block, cell_index), 'p_I', ...
                p_reference, 'Pa', 'Low');
            records(end + 1) = inspect_initial_target(simlog, model, ... %#ok<AGROW>
                sprintf('%s/cell_%d/T_I', block, cell_index), 'T_I', ...
                cold_temperature, 'K', 'High');
        end
    end
end
for k = 1:numel(records)
    if ~strcmp(records(k).status, 'observed')
        missing{end + 1} = records(k).path; %#ok<AGROW>
    end
end
relative = [records.relative_abs_residual];
relative = relative(isfinite(relative));
receipt = struct('available', true, 'evaluated', true, 'scientific_gate', false, ...
    'schema', 'ecc_sma_initial_condition_residual_receipt_v1', ...
    'source', 'first logged Simscape sample after operating-point initialization', ...
    'target_count', numel(records), 'observed_count', numel(records) - numel(missing), ...
    'complete', isempty(missing), 'missing_paths', {missing}, 'records', records);
if isempty(relative)
    receipt.max_relative_abs_residual = NaN;
else
    receipt.max_relative_abs_residual = max(relative);
end
end

function record = inspect_initial_target(simlog, model, path_name, state_name, ...
    expected, expected_unit, priority)
record = struct('path', path_name, 'state_name', state_name, 'priority', priority, ...
    'expected', expected, 'expected_unit', expected_unit, 'actual', NaN, ...
    'actual_unit', '', 'residual', NaN, 'relative_abs_residual', NaN, ...
    'status', 'missing', 'error', '');
try
    slash = find(path_name == '/', 1, 'last');
    assert(~isempty(slash), 'Target path has no state separator.');
    block_rel = path_name(1:slash - 1);
    state = path_name(slash + 1:end);
    node = simscape.logging.findNode(simlog, [model '/' block_rel]);
    assert(~isempty(node), 'Missing log node.');
    series = read_series(node, state);
    actual = series.initial;
    actual_unit = char(series.unit);
    expected_native = convert_initial_target_unit(expected, expected_unit, actual_unit);
    record.actual = actual;
    record.actual_unit = actual_unit;
    record.residual = actual - expected_native;
    record.relative_abs_residual = abs(record.residual) / max([1, abs(expected_native)]);
    record.status = 'observed';
catch err
    record.error = err.message;
end
end

function value = convert_initial_target_unit(value, from_unit, to_unit)
from = lower(strrep(strtrim(char(from_unit)), ' ', ''));
to = lower(strrep(strtrim(char(to_unit)), ' ', ''));
if strcmp(from, to), return; end
if strcmp(from, 'pa') && strcmp(to, 'mpa'), value = value / 1e6; return; end
if strcmp(from, 'mpa') && strcmp(to, 'pa'), value = value * 1e6; return; end
error('Unsupported initial-target unit conversion: %s -> %s.', from_unit, to_unit);
end

function result = capture_seed_gate_signals(out, output_root, routed_ledgers, model)
if nargin < 3 || isempty(routed_ledgers), routed_ledgers = struct(); end
if nargin < 4 || isempty(model), model = 'heatdrive_ecc_coupled_se21'; end
    scalar_names = {'mass_flow_sma_stage13_kgps', 'mass_flow_sma_stage1_route_kgps', ...
        'mass_flow_sma_stage3_route_kgps', 'mass_flow_v1_cold_inlet_kgps', ...
        'mass_flow_v3_sma_to_hot_kgps', 'mass_flow_v4_hot_inlet_kgps', ...
        'mass_flow_v6_sma_to_chip_cold_kgps', 'pump_pressure_sma_port_a_MPa', ...
        'pump_pressure_sma_port_b_MPa', 'pump_pressure_se_stage2_port_a_MPa', ...
        'pump_pressure_se_stage2_port_b_MPa', 'pump_pressure_se_stage4_port_a_MPa', ...
        'pump_pressure_se_stage4_port_b_MPa'};
matrix_names = {'SMA_Tx21_internal', 'SE_Tx21_internal', ...
    'ECC_constitutive21_output'};
mechanism_matrix_names = {'ECC_Q_SMA_constitutive_W', ...
    'ECC_Q_SE_constitutive_W'};
pipe_names = {};
for pipe_group = {'sma_hold', 'sma_cooldown', 'se_hold'}
    for node_index = 1:21
        pipe_names{end + 1} = sprintf('%s_node%02d_heatflow_W', ...
            pipe_group{1}, node_index); %#ok<AGROW>
    end
end
signals = struct();
result = struct('schema', 'ecc_sma_spatial_seed_gate_signals_v1', ...
    'available', false, 'missing', {{}}, 'mat_path', '', ...
    'flow_gate', struct(), 'pressure_gate', struct(), ...
    'hydraulic_power_diagnostic', struct(), 'phase_gate', struct(), ...
    'exact_ledger_gate', struct(), 'source_port_gate', struct(), ...
    'solid_energy_gate', struct(), 'mechanism_missing', {{}}, ...
    'mechanism_gates_complete', false, 'phase_gate_evaluated', false, ...
    'source_port_gate_evaluated', false);
for k = 1:numel(scalar_names)
    name = scalar_names{k};
    try
        signals.(name) = workspace_series(out.get(name), name);
    catch
        result.missing{end + 1} = name; %#ok<AGROW>
    end
end
if ~isempty(result.missing), return; end
    flow = -signals.mass_flow_sma_stage13_kgps.values;
t = signals.mass_flow_sma_stage13_kgps.time_s;
band = [0.04826 0.05334]; windows = [1 3.35; 6 8.35];
rows = cell(1, 2); pass = true;
for k = 1:2
    mask = t >= windows(k, 1) - 1e-12 & t <= windows(k, 2) + 1e-12;
    if ~any(mask)
        pass = false;
        rows{k} = struct('window_s', windows(k, :), 'samples', 0, 'pass', false);
        continue;
    end
    v = flow(mask); margin = min([v - band(1); band(2) - v]);
    rows{k} = struct('window_s', windows(k, :), 'samples', nnz(mask), ...
        'flow_range_kg_s', [min(v) max(v)], 'raw_margin_kg_s', margin, ...
        'out_of_band_count', nnz(v < band(1) | v > band(2)), 'pass', margin >= 0);
    pass = pass && rows{k}.pass;
end
    options = evalin('base', 'EIGHTH_ROUND_OPTIONS');
    target_sma = mean([double(options.branch.m_dot_sma_shex_kg_per_s), ...
        double(options.branch.m_dot_sma_the_kg_per_s)]);
    target_se = mean([double(options.branch.m_dot_se_the_kg_per_s), ...
        double(options.branch.m_dot_se_chex_kg_per_s)]);
    se_names = {'mass_flow_v1_cold_inlet_kgps', 'mass_flow_v4_hot_inlet_kgps'};
    se_windows = [3.8 4.7; 8.8 9.7];
    se_rows = cell(1, 2); se_pass = true; se_no_reversal = true;
    for k = 1:2
        se = signals.(se_names{k});
        assert(isequal(t, se.time_s), 'SMA and SE flow clocks differ.');
        mask = t >= se_windows(k, 1) - 1e-12 & t <= se_windows(k, 2) + 1e-12;
        if ~any(mask)
            se_pass = false;
            se_rows{k} = struct('window_s', se_windows(k, :), 'samples', 0, ...
                'pass', false, 'no_reversal', false);
            continue;
        end
        v = se.values(mask);
        relative_error = abs(v) ./ target_se - 1.0;
        row = struct('name', se_names{k}, 'window_s', se_windows(k, :), ...
            'samples', nnz(mask), 'flow_range_kg_s', [min(v) max(v)], ...
            'target_kg_s', target_se, 'max_relative_error', max(abs(relative_error)), ...
            'rms_relative_error', sqrt(mean(relative_error .^ 2)), ...
            'pass', max(abs(relative_error)) <= 0.15 && ...
                sqrt(mean(relative_error .^ 2)) <= 0.05, ...
            'no_reversal', all(v > 0));
        se_rows{k} = row;
        se_pass = se_pass && row.pass;
        se_no_reversal = se_no_reversal && row.no_reversal;
    end
    result.flow_gate = struct('target_kg_s', target_sma, 'band_kg_s', band, ...
        'windows', {rows}, 'sma_pass', pass, 'se_target_kg_s', target_se, ...
        'se_windows', {se_rows}, 'se_pass', se_pass, ...
        'se_no_reversal', se_no_reversal, 'pass', pass && se_pass && se_no_reversal, ...
        'evaluated', true, 'basis', 'SMA active windows plus settled SE stage 2/4 windows');
pa = signals.pump_pressure_sma_port_a_MPa.values * 1e6;
pb = signals.pump_pressure_sma_port_b_MPa.values * 1e6;
head = pa - pb;
    pressure_pass = min([pa(:); pb(:)]) >= 450000 && max([pa(:); pb(:)]) <= 1500000 && ...
        min(head) >= -20000 && max(head) <= 350000;
result.pressure_gate = struct('domain_Pa', [450000 1500000], ...
    'head_limit_Pa', [-20000 350000], 'port_a_range_Pa', [min(pa) max(pa)], ...
    'port_b_range_Pa', [min(pb) max(pb)], 'head_range_Pa', [min(head) max(head)], ...
        'pass', pressure_pass, 'evaluated', true);
    se_pressure_names = {'pump_pressure_se_stage2_port_a_MPa', ...
        'pump_pressure_se_stage2_port_b_MPa', ...
        'pump_pressure_se_stage4_port_a_MPa', ...
        'pump_pressure_se_stage4_port_b_MPa'};
    se_pressure = struct(); se_pressure_pass = true;
    for pressure_index = 1:numel(se_pressure_names)
        pressure_name = se_pressure_names{pressure_index};
        pressure = signals.(pressure_name);
        assert(isequal(t, pressure.time_s), 'SMA and SE pressure clocks differ.');
        value = pressure.values * 1e6;
        se_pressure.(matlab.lang.makeValidName(pressure_name)) = ...
            struct('range_Pa', [min(value) max(value)], 'finite', all(isfinite(value)));
        se_pressure_pass = se_pressure_pass && all(isfinite(value)) && ...
            min(value) >= 450000 && max(value) <= 1500000;
    end
    result.se_pressure_gate = struct('pass', se_pressure_pass, ...
        'evaluated', true, 'probes', se_pressure);
    result.pressure_gate.pass = result.pressure_gate.pass && se_pressure_pass;

% This is a hydraulic work estimate only.  The source is configured with
% power_spec=none, so this must not be reported as electrical pump power.
rho_reference = 997.0;
hydraulic_power_W = max(head .* abs(flow) ./ rho_reference, 0);
result.hydraulic_power_diagnostic = struct( ...
    'evaluated', all(isfinite(hydraulic_power_W)), ...
    'formula', 'max((p_A-p_B)*abs(mdot_SMA)/rho_reference,0)', ...
    'rho_reference_kg_m3', rho_reference, ...
    'time_s', t, 'power_W', hydraulic_power_W, ...
    'range_W', [min(hydraulic_power_W) max(hydraulic_power_W)], ...
    'mean_W', trapz(t, hydraulic_power_W) / (t(end) - t(1)), ...
    'not_electrical_pump_power', true, ...
    'hardware_curve_evaluated', false);

result.source_port_gate = inspect_sma_source_port(out.simlog, model);
result.source_port_gate_evaluated = result.source_port_gate.evaluated;

% The routed-cell state is public and exact, but it is not enough to infer a
% complete mechanism gate.  Record the energy result explicitly so a later
% seed audit cannot silently treat a hydraulic pass as a full seed pass.
ledger_names = fieldnames(routed_ledgers);
ledger_rows = cell(1, numel(ledger_names));
ledger_pass = ~isempty(ledger_names);
for k = 1:numel(ledger_names)
    ledger = routed_ledgers.(ledger_names{k});
    if isfield(ledger, 'mass_quadrature_half_range_kg')
        mass_quadrature_half_range = ledger.mass_quadrature_half_range_kg;
    else
        mass_quadrature_half_range = 0;
    end
    mass_tol = 1.0e-8 + mass_quadrature_half_range;
    energy_scale = max([1, abs(ledger.energy_initial_J), abs(ledger.energy_final_J)]);
    if isfield(ledger, 'energy_quadrature_half_range_J')
        quadrature_half_range = ledger.energy_quadrature_half_range_J;
    else
        quadrature_half_range = 0;
    end
    energy_tol = max(1.0e-3, 1.0e-6 * energy_scale + quadrature_half_range);
    row = struct('name', ledger_names{k}, ...
        'mass_residual_kg', ledger.exact_cell_mass_balance_residual_kg, ...
        'mass_tolerance_kg', mass_tol, ...
        'mass_quadrature_half_range_kg', mass_quadrature_half_range, ...
        'mass_pass', abs(ledger.exact_cell_mass_balance_residual_kg) <= mass_tol, ...
        'energy_residual_with_H_J', ledger.exact_cell_energy_balance_with_H_residual_J, ...
        'raw_energy_residual_with_H_J', ledger.raw_cell_energy_balance_with_H_residual_J, ...
        'auxiliary_energy_change_J', ledger.auxiliary_energy_change_J, ...
        'energy_quadrature_half_range_J', quadrature_half_range, ...
        'energy_tolerance_J', energy_tol, ...
        'energy_pass', abs(ledger.exact_cell_energy_balance_with_H_residual_J) <= energy_tol, ...
        'energy_gate_basis', 'auxiliary-storage-corrected residual plus logged-grid left/right quadrature bracket', ...
        'mass_gate_basis', 'exact observed leaf residual plus logged-grid left/right quadrature bracket');
    ledger_rows{k} = row;
    ledger_pass = ledger_pass && row.mass_pass && row.energy_pass;
end
result.exact_ledger_gate = struct('evaluated', ~isempty(ledger_names), ...
    'rows', {ledger_rows}, 'pass', ledger_pass, ...
    'energy_tolerance_definition', 'max(1e-3 J, 1e-6*max(1 J,abs(U_initial),abs(U_final)) + left/right logged-grid half-range)');

for k = 1:numel(matrix_names)
    name = matrix_names{k};
    try
        signals.(name) = workspace_matrix(out.get(name), name);
    catch
        result.missing{end + 1} = name; %#ok<AGROW>
    end
end
for k = 1:numel(mechanism_matrix_names)
    name = mechanism_matrix_names{k};
    try
        signals.(name) = workspace_matrix(out.get(name), name);
    catch
        result.mechanism_missing{end + 1} = name; %#ok<AGROW>
    end
end
for k = 1:numel(pipe_names)
    name = pipe_names{k};
    try
        signals.(name) = workspace_series(out.get(name), name);
    catch
        result.mechanism_missing{end + 1} = name; %#ok<AGROW>
    end
end
matrix_available = isfield(signals, matrix_names);
if all(matrix_available)
    phase_values = signals.ECC_constitutive21_output.values;
    sma_temperature = signals.SMA_Tx21_internal.values;
    se_temperature = signals.SE_Tx21_internal.values;
    assert(size(phase_values, 2) >= 84, ...
        'Constitutive output does not expose the 84-state phase contract.');
    xM_sma = phase_values(:, 43:63);
    xM_se = phase_values(:, 64:84);
    bounds_pass = all(isfinite([xM_sma(:); xM_se(:)])) && ...
        min([xM_sma(:); xM_se(:)]) >= -1.0e-9 && ...
        max([xM_sma(:); xM_se(:)]) <= 1.0 + 1.0e-9;
    temperature_pass = all(isfinite([sma_temperature(:); se_temperature(:)]));
    result.phase_gate = struct('evaluated', true, ...
        'sma_phase_range', [min(xM_sma(:)) max(xM_sma(:))], ...
        'se_phase_range', [min(xM_se(:)) max(xM_se(:))], ...
        'phase_bounds_pass', bounds_pass, ...
        'temperature_finite_pass', temperature_pass, ...
        'solid_energy_gate_evaluated', false, ...
        'complete', false, 'pass', bounds_pass && temperature_pass, ...
        'reason', '10 s seed records bounds/finite state only; full solid-energy mechanism gate remains separate');
    result.phase_gate_evaluated = true;
else
    result.phase_gate = struct('evaluated', false, ...
        'missing_signals', {matrix_names(~matrix_available)}, ...
        'pass', false, 'complete', false);
end
mechanism_available = isempty(result.mechanism_missing) && ...
    all(isfield(signals, mechanism_matrix_names)) && ...
    all(isfield(signals, pipe_names));
if mechanism_available && result.phase_gate_evaluated
    try
        options = evalin('base', 'EIGHTH_ROUND_OPTIONS');
        masses = [double(options.equilibrium.m_a_kg), ...
            double(options.equilibrium.m_r_kg)];
        cp = [double(options.material.SMA.cp_J_per_kgK), ...
            double(options.material.SE.cp_J_per_kgK)];
        energy_limit = double(options.validation.max_energy_residual_fraction);
        time = signals.SMA_Tx21_internal.time_s;
        sma_pipe = zeros(size(time)); se_pipe = zeros(size(time));
        for node_index = 1:21
            sma_pipe = sma_pipe + signals.(sprintf( ...
                'sma_hold_node%02d_heatflow_W', node_index)).values;
            sma_pipe = sma_pipe + signals.(sprintf( ...
                'sma_cooldown_node%02d_heatflow_W', node_index)).values;
            se_pipe = se_pipe + signals.(sprintf( ...
                'se_hold_node%02d_heatflow_W', node_index)).values;
        end
        q_sma = sum(signals.ECC_Q_SMA_constitutive_W.values, 2);
        q_se = sum(signals.ECC_Q_SE_constitutive_W.values, 2);
        temperatures = {signals.SMA_Tx21_internal.values, ...
            signals.SE_Tx21_internal.values};
        pipe_inputs = [trapz(time, sma_pipe), trapz(time, se_pipe)];
        constitutive_inputs = [trapz(time, q_sma), trapz(time, q_se)];
        sensible = zeros(1, 2); residual = zeros(1, 2); relative = zeros(1, 2);
        for material_index = 1:2
            mean_temperature = mean(temperatures{material_index}, 2);
            sensible(material_index) = masses(material_index) * ...
                cp(material_index) * (mean_temperature(end) - mean_temperature(1));
            residual(material_index) = sensible(material_index) - ...
                pipe_inputs(material_index) - constitutive_inputs(material_index);
            relative(material_index) = abs(residual(material_index)) / ...
                max([abs(sensible(material_index)), ...
                abs(pipe_inputs(material_index)), ...
                abs(constitutive_inputs(material_index)), 1]);
        end
        result.solid_energy_gate = struct('evaluated', true, ...
            'limit_fraction', energy_limit, ...
            'SMA', struct('sensible_J', sensible(1), 'pipe_J', pipe_inputs(1), ...
                'constitutive_J', constitutive_inputs(1), 'residual_J', residual(1), ...
                'residual_fraction', relative(1), 'pass', relative(1) <= energy_limit), ...
            'SE', struct('sensible_J', sensible(2), 'pipe_J', pipe_inputs(2), ...
                'constitutive_J', constitutive_inputs(2), 'residual_J', residual(2), ...
                'residual_fraction', relative(2), 'pass', relative(2) <= energy_limit), ...
            'pass', all(relative <= energy_limit));
        result.phase_gate.solid_energy_gate_evaluated = true;
        result.phase_gate.solid_energy_gate_pass = result.solid_energy_gate.pass;
        result.phase_gate.complete = true;
        result.phase_gate.pass = result.phase_gate.pass && result.solid_energy_gate.pass;
    catch exception
        result.solid_energy_gate = struct('evaluated', false, 'pass', false, ...
            'reason', exception.message);
    end
else
    result.solid_energy_gate = struct('evaluated', false, 'pass', false, ...
        'missing', {result.mechanism_missing});
end
    result.mechanism_gates_complete = result.flow_gate.evaluated && ...
        result.flow_gate.pass && result.pressure_gate.evaluated && ...
        result.pressure_gate.pass && result.phase_gate_evaluated && ...
    isfield(result.phase_gate, 'complete') && result.phase_gate.complete && ...
    result.exact_ledger_gate.evaluated && result.exact_ledger_gate.pass && ...
    result.source_port_gate_evaluated;
save_path = fullfile(output_root, 'seed_gate_signals.mat');
save(save_path, 'signals', '-v7.3');
result.available = true; result.mat_path = save_path; result.mat_sha256 = file_hash(save_path);
end

function result = inspect_sma_source_port(log, model)
% Check the actual two-port source identity; pressure probes alone are not
% sufficient to claim a source-port mass/energy gate.
path_name = [model '/SMA Pressure Source (TL)'];
node = simscape.logging.findNode(log, path_name);
required = {'mdot_A', 'mdot_B', 'Phi_A', 'Phi_B', 'power'};
records = struct(); missing = {};
if isempty(node)
    result = struct('evaluated', false, 'pass', false, 'path', path_name, ...
        'missing', {required}, 'reason', 'source Simscape log node is missing');
    return;
end
for k = 1:numel(required)
    name = required{k};
    try
        records.(name) = read_series(node, name);
    catch
        missing{end + 1} = name; %#ok<AGROW>
    end
end
if ~isempty(missing)
    result = struct('evaluated', false, 'pass', false, 'path', path_name, ...
        'missing', {missing}, 'reason', 'source port leaves are incomplete');
    return;
end
clock = records.mdot_A.time_s;
same_clock = isequal(clock, records.mdot_B.time_s) && ...
    isequal(clock, records.Phi_A.time_s) && isequal(clock, records.Phi_B.time_s) && ...
    isequal(clock, records.power.time_s);
mass_residual = records.mdot_A.values + records.mdot_B.values;
energy_residual = records.Phi_A.values * power_scale(records.Phi_A.unit) + ...
    records.Phi_B.values * power_scale(records.Phi_B.unit) + ...
    records.power.values * power_scale(records.power.unit);
mass_tol = 1.0e-8;
energy_tol = 1.0e-8;
finite = all(isfinite([records.mdot_A.values; records.mdot_B.values; ...
    records.Phi_A.values * power_scale(records.Phi_A.unit); ...
    records.Phi_B.values * power_scale(records.Phi_B.unit); ...
    records.power.values * power_scale(records.power.unit)]));
result = struct('evaluated', same_clock && finite, ...
    'pass', same_clock && finite && max(abs(mass_residual)) <= mass_tol && ...
    max(abs(energy_residual)) <= energy_tol, 'path', path_name, ...
    'missing', {{}}, 'clock_match', same_clock, 'finite', finite, ...
    'mass_residual_max_abs_kg_s', max(abs(mass_residual)), ...
    'mass_tolerance_kg_s', mass_tol, ...
    'energy_residual_max_abs_W', max(abs(energy_residual)), ...
    'energy_tolerance_W', energy_tol, ...
    'native_power_range_W', [min(records.power.values * power_scale(records.power.unit)) ...
        max(records.power.values * power_scale(records.power.unit))], ...
    'engineering_pump_work_not_in_native_power', true);
end

function record = workspace_series(value, name)
if isa(value, 'timeseries')
    t = double(value.Time(:)); v = double(value.Data(:));
elseif isstruct(value) && isfield(value, 'time') && isfield(value, 'signals')
    t = double(value.time(:)); v = double(value.signals.values(:));
else
    error('Unsupported workspace signal representation: %s', name);
end
assert(numel(t) == numel(v) && numel(t) > 1 && all(isfinite(t)) && ...
    all(isfinite(v)) && all(diff(t) > 0));
record = struct('time_s', t, 'values', v, 'initial', v(1), 'final', v(end), ...
    'min', min(v), 'max', max(v), 'sample_count', numel(v));
end

function record = workspace_matrix(value, name)
if isa(value, 'timeseries')
    t = double(value.Time(:)); v = double(value.Data);
elseif isstruct(value) && isfield(value, 'time') && isfield(value, 'signals')
    t = double(value.time(:)); v = double(value.signals.values);
else
    error('Unsupported matrix workspace signal representation: %s', name);
end
v = squeeze(v);
if isvector(v)
    v = v(:);
elseif size(v, 1) ~= numel(t) && size(v, 2) == numel(t)
    v = v.';
end
assert(size(v, 1) == numel(t) && numel(t) > 1 && all(isfinite(t)) && ...
    all(diff(t) > 0) && all(isfinite(v(:))), ...
    'Invalid matrix workspace signal: %s', name);
record = struct('time_s', t, 'values', v, 'sample_count', numel(t), ...
    'column_count', size(v, 2));
end

function value = numeric_mask(block, name, fallback)
names = get_param(block, 'MaskNames');
if ~ismember(name, names), value = fallback; return; end
raw = get_param(block, name);
value = str2double(raw);
assert(isfinite(value), 'Non-numeric mask value for %s.%s', block, name);
end

function result = compare_command_hashes(expected, actual)
expected_names = sort(fieldnames(expected));
actual_names = sort(fieldnames(actual));
missing = setdiff(expected_names, actual_names);
unexpected = setdiff(actual_names, expected_names);
different = {};
shared = intersect(expected_names, actual_names);
for k = 1:numel(shared)
    key = shared{k};
    if ~strcmp(expected.(key), actual.(key))
        different{end+1} = key; %#ok<AGROW>
    end
end
result = struct('pass', isempty(missing) && isempty(unexpected) && isempty(different), ...
    'expected_count', numel(expected_names), 'actual_count', numel(actual_names), ...
    'missing', {missing}, 'unexpected', {unexpected}, 'different', {different});
end

function value = value_or(map, name, fallback)
if isKey(map, name), value = map(name); else, value = fallback; end
end

function records = build_private_endpoint_targets(bundle, model, source_model_sha256, enabled, temperature_mode)
records = struct('path', {}, 'block_path', {}, 'state_name', {}, ...
    'unit', {}, 'value', {}, 'priority', {}, 'source', {});
if ~enabled, return; end
assert(isfield(bundle, 'source_model') && isfield(bundle.source_model, 'sha256'), ...
    'Private endpoint targets require a source-model identity.');
assert(strcmpi(char(bundle.source_model.sha256), char(source_model_sha256)), ...
    'Private endpoint targets must match the selected source-model identity.');
assert(isfield(bundle, 'chambers') && ~isempty(bundle.chambers), ...
    'Private endpoint targets require the audited chamber inventory.');
for k = 1:numel(bundle.chambers)
    chamber = bundle.chambers(k);
    full_path = char(chamber.path);
    if startsWith(full_path, [model '/'])
        relative = extractAfter(full_path, [model '/']);
    elseif startsWith(full_path, 'heatdrive_ecc_coupled_se21/')
        relative = extractAfter(full_path, 'heatdrive_ecc_coupled_se21/');
    else
        continue;
    end
    if ~contains(relative, 'PrivateConnector'), continue; end
    assert(strcmp(char(chamber.parent), full_path) || contains(char(chamber.parent), 'Pump'), ...
        'Unexpected private connector parent contract.');
    for state = {'p_I', 'T_I'}
        idx = find(strcmp({chamber.cold_PT.state_name}, state{1}), 1);
        assert(~isempty(idx), 'Missing private connector cold boundary: %s.%s', ...
            relative, state{1});
        row = chamber.cold_PT(idx);
        value = row.value;
        source = 'c2_inputs.chambers';
        if strcmp(state{1}, 'T_I') && strcmp(temperature_mode, 'route_cold_temperature')
            if contains(relative, 'SHEX')
                value = numeric_mask([model '/SMA_SHEX_RoutedInventory'], 'cold_temperature', 393.15);
            elseif contains(relative, 'HHEX')
                value = numeric_mask([model '/SMA_HHEX_RoutedInventory'], 'cold_temperature', 303.15);
            else
                error('Cannot infer route cold temperature for %s.', relative);
            end
            source = 'selected_route_cold_temperature_mask';
        end
        records(end + 1) = struct('path', [relative '/' state{1}], ... %#ok<AGROW>
            'block_path', [model '/' relative], 'state_name', state{1}, ...
            'unit', char(row.unit), 'value', value, ...
            'priority', char(row.priority), 'source', source);
    end
end
assert(numel(records) == 8, 'Expected four private connectors with p_I/T_I targets.');
end

function records = build_private_endpoint_inventory_targets(path, model, source_model_sha256)
records = struct('path', {}, 'block_path', {}, 'state_name', {}, ...
    'unit', {}, 'value', {}, 'priority', {}, 'source', {});
if isempty(path), return; end
contract = read_json(path);
assert(strcmp(char(contract.schema), 'ecc_sma_private_connector_MU_cold_targets_v1') && ...
    strcmpi(char(contract.source_model_sha256), char(source_model_sha256)) && ...
    ~contract.state_values_modified && ~contract.model_operating_point_imported && ...
    contract.simulation_calls == 0 && ~contract.production_recovery_allowed, ...
    'Private endpoint inventory package is not an admissible fresh diagnostic contract.');
for k = 1:numel(contract.targets)
    q = contract.targets(k);
    relative = char(q.path);
    assert(startsWith(relative, 'SMA_Pump') && contains(relative, 'PrivateConnector/'), ...
        'Unexpected private endpoint inventory target path.');
    assert(ismember(char(q.state_name), {'stored_mass', 'stored_energy'}) && ...
        isfinite(q.value) && q.value > 0, 'Invalid private endpoint inventory target.');
    records(end + 1) = struct('path', relative, ... %#ok<AGROW>
        'block_path', [model '/' strrep(char(q.block_path), 'heatdrive_ecc_coupled_se21/', '')], ...
        'state_name', char(q.state_name), 'unit', char(q.unit), 'value', q.value, ...
        'priority', char(q.priority), 'source', char(q.source));
end
assert(numel(records) == 8, 'Expected eight private connector M/U targets.');
end

function r = read_json(path), r = jsondecode(fileread(path)); end
function load_library(ref)
verify(ref.path, ref.sha256);
addpath(fileparts(ref.path), '-begin');
[~, name] = fileparts(ref.path);
if bdIsLoaded(name)
    loaded_path = get_param(name, 'FileName');
    assert(strcmpi(char(java.io.File(loaded_path).getCanonicalPath()), ...
        char(java.io.File(ref.path).getCanonicalPath())), ...
        'A different library already owns the bound name: %s', name);
else
    load_system(ref.path);
end
end

function add_ssc_namespace_path(repo, namespace)
roots = dir(fullfile(repo, 'verification', 'simscape_*'));
matches = {};
for idx = 1:numel(roots)
    if roots(idx).isdir && isfolder(fullfile(roots(idx).folder, roots(idx).name, ['+' namespace]))
        matches{end + 1} = fullfile(roots(idx).folder, roots(idx).name); %#ok<AGROW>
    end
end
assert(numel(matches) == 1, ...
    'Expected exactly one Simscape source package for namespace %s.', namespace);
addpath(matches{1}, '-begin');
end

function verify(path, digest), assert(strcmp(file_hash(path), upper(char(digest))), 'Changed input: %s', path); end
function [commit, source, manifest_sha256] = bind_execution_commit(repo, runner_path)
[git_status, git_output] = system(sprintf('git -C "%s" rev-parse HEAD', repo));
commit = strtrim(git_output);
source = 'git';
manifest_sha256 = '';
manifest_path = fullfile(fileparts(fileparts(repo)), 'manifest.json');

if ~isfile(manifest_path)
    assert(git_status == 0 && ...
        ~isempty(regexp(commit, '^[0-9a-fA-F]{40}$', 'once')), ...
        'Cannot bind the initialization run to a Git commit. Git returned status %d: %s', ...
        git_status, strtrim(git_output));
    return;
end

manifest = read_json(manifest_path);
assert(isfield(manifest, 'schema') && ...
    strcmp(char(manifest.schema), 'ecc_sma_split38_remote_package_manifest_v1') && ...
    isfield(manifest, 'package_git_commit') && ...
    isfield(manifest, 'source_mapping'), ...
    'Package manifest cannot establish the initialization commit.');
manifest_commit = char(manifest.package_git_commit);
assert(~isempty(regexp(manifest_commit, '^[0-9a-fA-F]{40}$', 'once')), ...
    'Package manifest contains an invalid Git commit.');

runner_package_path = 'code/repo/verification/Run_HeatDriveECC_SpatialRoutedFullShort.m';
mapping = manifest.source_mapping;
assert(~isempty(mapping) && isfield(mapping, 'package_path') && ...
    isfield(mapping, 'sha256'), ...
    'Package manifest lacks the runner source mapping.');
mapping_index = find(strcmp({mapping.package_path}, runner_package_path));
assert(numel(mapping_index) == 1 && ...
    strcmpi(char(mapping(mapping_index).sha256), file_hash(runner_path)), ...
    'Package manifest runner hash does not match the executing source.');
manifest_sha256 = file_hash(manifest_path);

if git_status == 0
    assert(strcmpi(commit, manifest_commit), ...
        'Git HEAD does not match the packaged source commit.');
else
    commit = manifest_commit;
    source = 'package_manifest';
end
end
function h = file_hash(path)
f = fopen(path, 'rb'); assert(f >= 0, 'Cannot open %s', path); cleanup = onCleanup(@() fclose(f));
d = java.security.MessageDigest.getInstance('SHA-256');
while ~feof(f), d.update(fread(f, 1048576, '*uint8')); end
h = upper(reshape(dec2hex(typecast(d.digest(), 'uint8'), 2).', 1, [])); clear cleanup
end
function tf = same_path(left, right)
tf = strcmpi( ...
    char(java.io.File(char(left)).getCanonicalPath()), ...
    char(java.io.File(char(right)).getCanonicalPath()));
end
function h = sha256_json(value)
bytes = unicode2native(jsonencode(value), 'UTF-8');
d = java.security.MessageDigest.getInstance('SHA-256');
d.update(uint8(bytes));
h = upper(reshape(dec2hex(typecast(d.digest(), 'uint8'), 2).', 1, []));
end
function value = runtime_source_change_sha(runtime)
value = '';
if isfield(runtime, 'enabled') && runtime.enabled && ...
        isfield(runtime, 'source_exception') && ...
        isfield(runtime.source_exception, 'change_diff_sha256')
    value = runtime.source_exception.change_diff_sha256;
end
end
function value = runtime_controller_shadow_sha(runtime)
value = '';
if isfield(runtime, 'enabled') && runtime.enabled && ...
        isfield(runtime, 'controller_shadow_sha256')
    value = runtime.controller_shadow_sha256;
end
end
function value = runtime_build_model_sha(runtime)
value = '';
if isfield(runtime, 'enabled') && runtime.enabled && ...
        isfield(runtime, 'build_receipt_sha256')
    value = runtime.build_receipt_sha256;
end
end
function assert_new_campaign_execution(repo, c2_sha, model_sha, ...
        input_sha, initial_sha, solver_sha)
campaign_id = ['spatial_routed_' lower(c2_sha(1:12))];
ledger_path = fullfile(repo, 'outputs_storage_audit', ...
    'diagnostic_campaigns', campaign_id, 'campaign_ledger.json');
if ~isfile(ledger_path), return; end
ledger = read_json(ledger_path);
assert(strcmp(ledger.schema, 'heatdrive_ecc_diagnostic_campaign_v1') && ...
    strcmp(ledger.campaign_id, campaign_id), ...
    'HeatDriveECC:InvalidDiagnosticCampaignLedger', ...
    'Diagnostic campaign ledger identity is invalid.');
if ~isfield(ledger, 'attempts') || isempty(ledger.attempts), return; end
for idx = 1:numel(ledger.attempts)
    attempt = ledger.attempts(idx);
    duplicate = strcmpi(attempt.model_sha256, model_sha) && ...
        strcmpi(attempt.input_contract_sha256, input_sha) && ...
        strcmpi(attempt.initial_state_contract_sha256, initial_sha) && ...
        strcmpi(attempt.solver_contract_sha256, solver_sha);
    assert(~duplicate, 'HeatDriveECC:DuplicateDiagnosticExecution', ...
        ['Identical model/input/initial-state/solver contract was already ', ...
         'recorded as attempt %s. Do not repeat it.'], attempt.attempt_id);
end
end
function write_json(path, value)
f = fopen(path, 'w', 'n', 'UTF-8'); assert(f >= 0); cleanup = onCleanup(@() fclose(f));
fprintf(f, '%s\n', jsonencode(value, 'PrettyPrint', true)); clear cleanup
end
function restore(old, oldpath), cd(old); path(oldpath); end
