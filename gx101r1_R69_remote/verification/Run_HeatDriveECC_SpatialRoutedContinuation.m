function state = Run_HeatDriveECC_SpatialRoutedContinuation(settings)
% Run one split38 continuation chain in one MATLAB process.
% Only a complete accepted segment updates the recovery authority.
    if nargin < 1, settings = struct(); end
    root_dir = fileparts(fileparts(mfilename('fullpath')));
    defaults = struct( ...
        'authority_path', '', ...
        'output_root', fullfile(root_dir, 'outputs', 'spatial_routed_continuation'), ...
        'segment_cycles', 20, ...
        'maximum_cycles', 200, ...
        'required_consecutive_near_segments', 2, ...
        'near_endpoint_drift_K', 0.10, ...
        'near_same_phase_temperature_drift_K', 0.10, ...
        'near_same_phase_phase_drift', 2.0e-4, ...
        'resume_existing_state', true);
    settings = merge_structs(defaults, settings);
    validate_settings(settings);
    authority = read_json(settings.authority_path);
    authority_sha256 = file_hash(settings.authority_path);
    execution_path = char(string(authority.created_from_execution.path));
    execution = read_json(execution_path);
    assert(strcmpi(file_hash(execution_path), authority.created_from_execution.sha256), ...
        'Continuation authority is not bound to the execution receipt.');
    assert(logical(authority.authorization.long_continuation_authorized) && ...
        ~logical(authority.authorization.c200_state_import_allowed) && ...
        ~logical(authority.authorization.outer_solve_allowed), ...
        'Continuation authority is not admissible for this runner.');
    assert(logical(execution.physics_completed) && execution.simulation_calls == 1 && ...
        ~logical(execution.operating_point_written) && ~logical(execution.state_imported), ...
        'The authority seed is not a fresh cold diagnostic.');

    if ~exist(settings.output_root, 'dir'), mkdir(settings.output_root); end
    filegen = Simulink.fileGenControl('getConfig'); %#ok<NASGU>
    filegen_cleanup = onCleanup(@() Simulink.fileGenControl('setConfig', ...
        'config', filegen)); %#ok<NASGU>
    Simulink.fileGenControl('set', 'CacheFolder', fullfile(settings.output_root, 'cache'), ...
        'CodeGenFolder', fullfile(settings.output_root, 'codegen'), 'createDir', true);
    progress_path = fullfile(settings.output_root, 'steady_continuation_progress.csv');
    state_path = fullfile(settings.output_root, 'steady_continuation_state.mat');
    if settings.resume_existing_state && isfile(state_path)
        saved = load(state_path, 'state', 'settings_contract');
        assert(isfield(saved, 'state') && isfield(saved, 'settings_contract'), ...
            'Continuation state is incomplete.');
        assert(strcmp(saved.state.status, 'running'), ...
            'Only an interrupted running chain may resume.');
        assert(isequaln(saved.settings_contract, settings_contract(settings, authority_sha256)), ...
            'Continuation settings or authority changed.');
        state = saved.state;
    else
        state = initial_state(settings, authority_sha256, progress_path, state_path);
    end

    [model, cold_targets, runtime_receipt] = prepare_model( ...
        root_dir, authority, execution, settings.output_root, settings.maximum_cycles);
    model_cleanup = onCleanup(@() close_model(model)); %#ok<NASGU>
    observer_cleanup = []; %#ok<NASGU>
    try
        HeatDriveECC_ObserverContext('register', model, ...
            fullfile(settings.output_root, 'solver_time.json'));
        observer_cleanup = onCleanup(@() HeatDriveECC_ObserverContext('clear', model)); %#ok<NASGU>
    catch
        % The observer is diagnostic-only; the physical Simscape log remains authoritative.
    end
    persist_state(state_path, state, settings, authority_sha256);

    while state.current_cycles < settings.maximum_cycles && strcmp(state.status, 'running')
        prior_cycles = state.current_cycles;
        target_cycles = min(prior_cycles + settings.segment_cycles, settings.maximum_cycles);
        segment_root = next_segment_root(settings.output_root, target_cycles);
        mkdir(segment_root);
        fprintf('SPATIAL_ROUTED_SEGMENT_START prior=%d target=%d\n', prior_cycles, target_cycles);
        segment_timer = tic;
        segment = run_segment(model, cold_targets, runtime_receipt, execution, ...
            authority, authority_sha256, settings, state, target_cycles, segment_root);
        segment.segment_walltime_s = toc(segment_timer);
        row = progress_row(segment, prior_cycles, target_cycles, segment_root);
        state.rows(end + 1) = row; %#ok<AGROW>
        writetable(rows_table(state.rows), progress_path);
        if ~segment.mechanism_pass
            state.status = 'mechanism_failure';
            state.stop_reason = 'Required mechanism gate failed; rejected segment was not promoted.';
            state.last_rejected_result_path = segment.result_path;
            state.last_rejected_checkpoint_path = segment.checkpoint_path;
            write_json(fullfile(segment_root, 'rejected_diagnostic_package.json'), ...
                rejection_package(segment, authority_sha256));
            persist_state(state_path, state, settings, authority_sha256);
            write_efficiency_review(state, settings, authority_sha256, 'terminal_mechanism_failure');
            break;
        end

        % The checkpoint becomes recovery authority only after all gates pass.
        state.current_cycles = target_cycles;
        state.prior_result_path = segment.result_path;
        state.checkpoint_path = segment.checkpoint_path;
        state.near_segment_count = update_near_count(state.near_segment_count, ...
            segment.near_steady_state);
        if segment.periodic_steady_state
            state.status = 'periodic_steady_state';
            state.stop_reason = 'Periodic drift gates passed.';
        elseif state.near_segment_count >= settings.required_consecutive_near_segments
            state.status = 'near_steady_state';
            state.stop_reason = 'Consecutive near-steady segment gates passed.';
        elseif state.current_cycles >= settings.maximum_cycles
            state.status = 'maximum_cycles_reached';
            state.stop_reason = 'Maximum configured cycle count reached.';
        end
        persist_state(state_path, state, settings, authority_sha256);
        write_efficiency_review(state, settings, authority_sha256, 'segment_boundary');
        fprintf(['SPATIAL_ROUTED_PROGRESS total=%d mechanism=%d periodic=%d near=%d ', ...
            'endpoint_K=%.9g same_phase_T_K=%.9g same_phase_phase=%.9g\n'], ...
            target_cycles, segment.mechanism_pass, segment.periodic_steady_state, ...
            segment.near_steady_state, segment.endpoint_drift_K, ...
            segment.same_phase_temperature_p99_K, segment.same_phase_phase_p99);
    end
    if strcmp(state.status, 'running') && state.current_cycles >= settings.maximum_cycles
        state.status = 'maximum_cycles_reached';
        state.stop_reason = 'Maximum configured cycle count reached.';
    end
    persist_state(state_path, state, settings, authority_sha256);
    fprintf('SPATIAL_ROUTED_CONTINUATION_STOP status=%s cycles=%d reason=%s\n', ...
        state.status, state.current_cycles, state.stop_reason);
end

function segment = run_segment(model, cold_targets, runtime_receipt, execution, authority, ...
        authority_sha256, settings, state, target_cycles, segment_root)
    % Each continuation segment starts from the accepted operating point or
    % checkpoint, so its simulation clock is local to the segment.  The
    % checkpoint metadata carries the cumulative cycle count separately.
    stop_time = settings.segment_cycles * 10.0;
    sim_in = Simulink.SimulationInput(model);
    sim_in = sim_in.setModelParameter( ...
        'StartTime', '0', 'StopTime', num2str(stop_time, '%.17g'), ...
        'Solver', 'ode3', 'FixedStep', '0.001', ...
        'ReturnWorkspaceOutputs', 'on', 'CaptureErrors', 'on', ...
        'SaveTime', 'off', 'SaveOutput', 'off', 'SignalLogging', 'off', ...
        'SaveFinalState', 'on', 'FinalStateName', 'xFinal', ...
        'SaveOperatingPoint', 'on', 'SimscapeLogType', 'all', ...
        'SimscapeLogName', 'simlog', 'SimscapeLogLimitData', 'off', ...
        'SimscapeLogToSDI', 'off');
    command_names = {'SE_compliant_requested_velocity', ...
        'SE_PhaseSynchronousValve_1', 'SE_PhaseSynchronousValve_2', ...
        'SE_PhaseSynchronousValve_3', 'SE_PhaseSynchronousValve_4', ...
        'SE_PhaseSynchronousValve_5', 'SE_PhaseSynchronousValve_6'};
    for idx = 1:numel(command_names)
        sim_in = sim_in.setVariable(command_names{idx}, evalin('base', command_names{idx}));
    end
    if state.current_cycles == 0
        sim_in = sim_in.setVariable('cold_public_targets', cold_targets) ...
            .setModelParameter('SimscapeUseOperatingPoints', 'on', ...
            'SimscapeOperatingPoint', 'cold_public_targets');
    else
        checkpoint = load(state.checkpoint_path, 'operating_point', 'checkpoint_meta');
        assert(checkpoint.checkpoint_meta.cycle_count == state.current_cycles, ...
            'Checkpoint cycle count does not match accepted state.');
        assert(strcmp(checkpoint.checkpoint_meta.authority_sha256, authority_sha256) && ...
            strcmp(checkpoint.checkpoint_meta.prior_result_path, state.prior_result_path), ...
            'Checkpoint is not bound to the accepted prior result and authority.');
        sim_in = sim_in.setInitialState(checkpoint.operating_point);
    end
    sim_calls = 1;
    out = sim(sim_in);
    if isprop(out, 'ErrorMessage') && ~isempty(out.ErrorMessage)
        segment = failed_segment(segment_root, out.ErrorMessage, sim_calls);
        return;
    end
    assert(strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent, 'ReachedStopTime'), ...
        'Segment did not reach its requested stop time.');
    signals = capture_signals(out);
    options = evalin('base', 'EIGHTH_ROUND_OPTIONS');
    gates = evaluate_segment(signals, out.simlog, model, options, target_cycles, settings);
    result_path = fullfile(segment_root, 'compact_execution_receipt.json');
    checkpoint_path = fullfile(segment_root, 'final_operating_point.mat');
    operating_point = out.xFinal; %#ok<NASGU>
    checkpoint_meta = struct('schema', 'ecc_sma_spatial_routed_checkpoint_v1', ...
        'cycle_count', target_cycles, 'time_s', target_cycles * 10, ...
        'authority_sha256', authority_sha256, ...
        'model_sha256', execution.target_model.sha256, ...
        'prior_result_path', result_path); %#ok<NASGU>
    save(checkpoint_path, 'operating_point', 'checkpoint_meta', '-v7.3');
    packet = compact_packet(signals, gates); %#ok<NASGU>
    save(fullfile(segment_root, 'physical_signal_packet.mat'), 'packet', 'gates', '-v7.3');
    write_json(fullfile(segment_root, 'checkpoint_meta.json'), checkpoint_meta);
    write_json(fullfile(segment_root, 'segment_gate_summary.json'), gates);
    receipt = struct('schema', 'ecc_sma_spatial_routed_segment_receipt_v1', ...
        'target_cycles', target_cycles, 'simulation_calls', sim_calls, ...
        'physical_time_advanced', true, 'mechanism_pass', gates.mechanism_pass, ...
        'periodic_steady_state', gates.periodic_steady_state, ...
        'near_steady_state', gates.near_steady_state, ...
        'endpoint_drift_K', gates.endpoint_drift_K, ...
        'same_phase_temperature_p99_K', gates.same_phase_temperature_p99_K, ...
        'same_phase_temperature_rms_K', gates.same_phase_temperature_rms_K, ...
        'same_phase_phase_p99', gates.same_phase_phase_p99, ...
        'same_phase_phase_rms', gates.same_phase_phase_rms, ...
        'eq9_lift_K', [], 'eq10_SCP_W_per_g', [], ...
        'authority_sha256', authority_sha256, ...
        'model_sha256', execution.target_model.sha256, ...
        'input_contract_sha256', authority.input_contract_sha256, ...
        'initial_state_contract_sha256', authority.initial_state_contract_sha256, ...
        'solver_contract_sha256', authority.solver_contract_sha256, ...
        'checkpoint_path', checkpoint_path, ...
        'physical_signal_packet_path', fullfile(segment_root, 'physical_signal_packet.mat'));
    write_json(result_path, receipt);
    segment = gates;
    segment.result_path = result_path;
    segment.checkpoint_path = checkpoint_path;
    segment.simulation_calls = sim_calls;
    segment.rejected = false;
    clear out
end

function signals = capture_signals(out)
    names = {'mass_flow_sma_stage13_kgps','mass_flow_sma_stage1_route_kgps', ...
        'mass_flow_sma_stage3_route_kgps','mass_flow_v1_cold_inlet_kgps', ...
        'mass_flow_v4_hot_inlet_kgps','pump_pressure_sma_port_a_MPa', ...
        'pump_pressure_sma_port_b_MPa','pump_pressure_se_stage2_port_a_MPa', ...
        'pump_pressure_se_stage2_port_b_MPa','pump_pressure_se_stage4_port_a_MPa', ...
        'pump_pressure_se_stage4_port_b_MPa','SMA_Tx21_internal','SE_Tx21_internal', ...
        'ECC_constitutive21_output','ECC_Q_SMA_constitutive_W','ECC_Q_SE_constitutive_W'};
    for group = {'sma_hold','sma_cooldown','se_hold'}
        for idx = 1:21
            names{end + 1} = sprintf('%s_node%02d_heatflow_W', group{1}, idx); %#ok<AGROW>
        end
    end
    signals = struct();
    for idx = 1:numel(names)
        value = out.get(names{idx});
        signals.(names{idx}) = to_signal(value, names{idx});
    end
end

function signal = to_signal(value, name)
    if isa(value, 'timeseries')
        time = double(value.Time(:)); data = double(value.Data);
    elseif isstruct(value) && isfield(value, 'time') && isfield(value, 'signals')
        time = double(value.time(:)); data = double(value.signals.values);
    else
        error('Unsupported workspace signal: %s', name);
    end
    if size(data, 1) ~= numel(time) && size(data, 2) == numel(time), data = data.'; end
    assert(size(data, 1) == numel(time) && all(diff(time) > 0) && all(isfinite(data(:))), ...
        'Invalid workspace signal: %s', name);
    signal = struct('time_s', time, 'values', data);
end

function gates = evaluate_segment(signals, log, model, options, target_cycles, settings)
    t = signals.mass_flow_sma_stage13_kgps.time_s;
    phase = mod(t, 10.0);
    sma = -signals.mass_flow_sma_stage13_kgps.values;
    se2 = signals.mass_flow_v1_cold_inlet_kgps.values;
    se4 = signals.mass_flow_v4_hot_inlet_kgps.values;
    target_sma = mean([options.branch.m_dot_sma_shex_kg_per_s, options.branch.m_dot_sma_the_kg_per_s]);
    target_se = mean([options.branch.m_dot_se_the_kg_per_s, options.branch.m_dot_se_chex_kg_per_s]);
    sma_mask = (phase >= 1.0 & phase <= 3.35) | (phase >= 6.0 & phase <= 8.35);
    se2_mask = phase >= 3.8 & phase <= 4.7;
    se4_mask = phase >= 8.8 & phase <= 9.7;
    flow = struct();
    flow.SMA = flow_window(sma, sma_mask, target_sma, -1);
    flow.SE_stage2 = flow_window(se2, se2_mask, target_se, 1);
    flow.SE_stage4 = flow_window(se4, se4_mask, target_se, 1);
    flow.pass = flow.SMA.pass && flow.SE_stage2.pass && flow.SE_stage4.pass;
    pressure = pressure_gate(signals);
    phase_gate = phase_gate_from_signals(signals);
    energy_gate = solid_energy_gate(signals, options);
    ledgers = routed_ledgers(log, model);
    ledger_pass = ledgers.SMA_SHEX.pass && ledgers.SMA_HHEX.pass;
    source_pass = source_port_gate(log, model);
    mechanism_pass = flow.pass && pressure.pass && phase_gate.pass && ...
        energy_gate.pass && ledger_pass && source_pass.pass;
    periodic = periodic_gate(signals, settings.segment_cycles);
    gates = struct('schema', 'ecc_sma_spatial_routed_segment_gate_summary_v1', ...
        'target_cycles', target_cycles, 'flow_gate', flow, ...
        'pressure_gate', pressure, 'phase_gate', phase_gate, ...
        'solid_energy_gate', energy_gate, 'routed_ledger_gate', ledgers, ...
        'source_port_gate', source_pass, 'mechanism_pass', mechanism_pass, ...
        'endpoint_drift_K', periodic.endpoint_drift_K, ...
        'same_phase_temperature_p99_K', periodic.temperature_p99_K, ...
        'same_phase_temperature_rms_K', periodic.temperature_rms_K, ...
        'same_phase_phase_p99', periodic.phase_p99, ...
        'same_phase_phase_rms', periodic.phase_rms, ...
        'periodic_steady_state', mechanism_pass && periodic.periodic, ...
        'near_steady_state', mechanism_pass && ...
            periodic.endpoint_drift_K <= settings.near_endpoint_drift_K && ...
            periodic.temperature_p99_K <= settings.near_same_phase_temperature_drift_K && ...
            periodic.phase_p99 <= settings.near_same_phase_phase_drift, ...
        'eq9_lift_K', [], 'eq10_SCP_W_per_g', []);
end

function row = flow_window(value, mask, target, sign_required)
    v = value(mask); relative = abs(v) ./ target - 1.0;
    if isempty(v)
        row = struct('samples', 0, 'pass', false, 'no_reversal', false); return;
    end
    row = struct('samples', numel(v), 'range_kg_s', [min(v) max(v)], ...
        'target_kg_s', target, 'max_relative_error', max(abs(relative)), ...
        'rms_relative_error', sqrt(mean(relative.^2)), ...
        'no_reversal', all(sign_required * v > 0), ...
        'pass', max(abs(relative)) <= 0.15 && sqrt(mean(relative.^2)) <= 0.05 && ...
            all(sign_required * v > 0));
end

function result = pressure_gate(signals)
    names = {'pump_pressure_sma_port_a_MPa','pump_pressure_sma_port_b_MPa', ...
        'pump_pressure_se_stage2_port_a_MPa','pump_pressure_se_stage2_port_b_MPa', ...
        'pump_pressure_se_stage4_port_a_MPa','pump_pressure_se_stage4_port_b_MPa'};
    result = struct('pass', true, 'domain_Pa', [450000 1500000], 'head_limit_Pa', [-20000 350000]);
    for idx = 1:numel(names)
        value = signals.(names{idx}).values * 1e6;
        result.(matlab.lang.makeValidName(names{idx})) = [min(value) max(value)];
        result.pass = result.pass && all(isfinite(value)) && min(value) >= 450000 && max(value) <= 1500000;
    end
    sma_head = (signals.pump_pressure_sma_port_a_MPa.values - signals.pump_pressure_sma_port_b_MPa.values) * 1e6;
    result.sma_head_range_Pa = [min(sma_head) max(sma_head)];
    result.pass = result.pass && min(sma_head) >= -20000 && max(sma_head) <= 350000;
end

function result = phase_gate_from_signals(signals)
    x = signals.ECC_constitutive21_output.values;
    result = struct('pass', false, 'phase_range', [], 'temperature_finite', false);
    if size(x, 2) < 84, return; end
    phase = x(:, 43:84); temp = [signals.SMA_Tx21_internal.values, signals.SE_Tx21_internal.values];
    result.phase_range = [min(phase(:)) max(phase(:))];
    result.temperature_finite = all(isfinite(temp(:)));
    result.pass = result.temperature_finite && min(phase(:)) >= -1e-9 && max(phase(:)) <= 1 + 1e-9;
end

function result = solid_energy_gate(signals, options)
    time = signals.SMA_Tx21_internal.time_s;
    sma_pipe = zeros(size(time)); se_pipe = zeros(size(time));
    for idx = 1:21
        sma_pipe = sma_pipe + signals.(sprintf('sma_hold_node%02d_heatflow_W', idx)).values + ...
            signals.(sprintf('sma_cooldown_node%02d_heatflow_W', idx)).values;
        se_pipe = se_pipe + signals.(sprintf('se_hold_node%02d_heatflow_W', idx)).values;
    end
    temperatures = {signals.SMA_Tx21_internal.values, signals.SE_Tx21_internal.values};
    pipe = [trapz(time, sma_pipe), trapz(time, se_pipe)];
    constitutive = [trapz(time, sum(signals.ECC_Q_SMA_constitutive_W.values, 2)), ...
        trapz(time, sum(signals.ECC_Q_SE_constitutive_W.values, 2))];
    masses = [options.equilibrium.m_a_kg, options.equilibrium.m_r_kg];
    cp = [options.material.SMA.cp_J_per_kgK, options.material.SE.cp_J_per_kgK];
    residual = zeros(1, 2); fraction = zeros(1, 2);
    for idx = 1:2
        sensible = masses(idx) * cp(idx) * (mean(temperatures{idx}(end, :)) - mean(temperatures{idx}(1, :)));
        residual(idx) = sensible - pipe(idx) - constitutive(idx);
        fraction(idx) = abs(residual(idx)) / max([abs(sensible), abs(pipe(idx)), abs(constitutive(idx)), 1]);
    end
    result = struct('limit_fraction', options.validation.max_energy_residual_fraction, ...
        'SMA_residual_fraction', fraction(1), 'SE_residual_fraction', fraction(2), ...
        'pass', all(fraction <= options.validation.max_energy_residual_fraction));
end

function result = routed_ledgers(log, model)
    result = struct();
    for name = {'SMA_SHEX_RoutedInventory','SMA_HHEX_RoutedInventory'}
        path_name = [model '/' name{1}]; node = simscape.logging.findNode(log, path_name);
        ok = ~isempty(node); residual_m = NaN; residual_e = NaN;
        if ok
            mass = []; energy = []; mdot = []; phi = []; qh = [];
            for idx = 1:4
                cell_node = simscape.logging.findNode(log, sprintf('%s/cell_%d', path_name, idx));
                [tm, mass_i] = native_leaf(cell_node, 'stored_mass'); [te, energy_i] = native_leaf(cell_node, 'stored_energy');
                [tf, ma] = native_leaf(cell_node, 'mdot_A'); [~, mb] = native_leaf(cell_node, 'mdot_B');
                [~, pa] = native_leaf(cell_node, 'Phi_A'); [~, pb] = native_leaf(cell_node, 'Phi_B'); [~, h] = native_leaf(cell_node, 'Q_H');
                if isempty(mass), mass = mass_i; energy = energy_i; mdot = zeros(size(ma)); phi = zeros(size(pa)); end
                mass = mass + mass_i; energy = energy + energy_i; mdot = mdot + ma + mb; phi = phi + pa + pb + h;
            end
            residual_m = (mass(end)-mass(1)) - trapz(tm, mdot);
            residual_e = (energy(end)-energy(1)) - trapz(tm, phi * 1000);
            ok = isfinite(residual_m) && isfinite(residual_e);
        end
        result.(name{1}) = struct('mass_residual_kg', residual_m, 'energy_residual_J', residual_e, ...
            'pass', ok && abs(residual_m) <= 1e-6 && abs(residual_e) <= max(1e-2, 1e-6 * max(1, abs(residual_e))));
    end
end

function [time, values] = native_leaf(node, name)
    [time, values, ~] = Read_HeatDriveECC_NativeSeries(node.child(name));
    time = time(:); values = values(:);
end

function result = source_port_gate(log, model)
    node = simscape.logging.findNode(log, [model '/SMA Pressure Source (TL)']);
    result = struct('pass', false, 'evaluated', false);
    if isempty(node), return; end
    [ta, ma] = native_leaf(node, 'mdot_A'); [tb, mb] = native_leaf(node, 'mdot_B');
    [~, pa] = native_leaf(node, 'Phi_A'); [~, pb] = native_leaf(node, 'Phi_B'); [~, power] = native_leaf(node, 'power');
    result.evaluated = isequal(ta, tb); result.mass_residual_max_abs_kg_s = max(abs(ma + mb));
    result.energy_residual_max_abs_W = max(abs(pa + pb + power));
    result.pass = result.evaluated && result.mass_residual_max_abs_kg_s <= 1e-8 && ...
        result.energy_residual_max_abs_W <= 1e-8;
end

function result = periodic_gate(signals, segment_cycles)
    t = signals.SMA_Tx21_internal.time_s;
    period = 10;
    segment_end = t(end);
    assert(segment_end >= 2 * period, ...
        'Continuation segment must contain at least two complete cycles.');
    expected_end = segment_cycles * period;
    assert(abs(segment_end - expected_end) <= max(1e-6, 10 * eps(expected_end)), ...
        'Continuation signal horizon does not match the local segment length.');
    last_start = segment_end - period;
    prev_start = segment_end - 2 * period;
    a = t >= prev_start & t <= prev_start + period; b = t >= last_start & t <= last_start + period;
    n = min(nnz(a), nnz(b));
    ta = signals.SMA_Tx21_internal.values(a, :); tb = signals.SMA_Tx21_internal.values(b, :);
    sa = signals.SE_Tx21_internal.values(a, :); sb = signals.SE_Tx21_internal.values(b, :);
    xa = signals.ECC_constitutive21_output.values(a, 64:84); xb = signals.ECC_constitutive21_output.values(b, 64:84);
    ta = ta(end-n+1:end, :); tb = tb(end-n+1:end, :); sa = sa(end-n+1:end, :); sb = sb(end-n+1:end, :); xa = xa(end-n+1:end, :); xb = xb(end-n+1:end, :);
    temp_delta = [tb-ta, sb-sa]; phase_delta = xb-xa;
    result = struct('endpoint_drift_K', max(abs([tb(end,:)-ta(end,:), sb(end,:)-sa(end,:)])), ...
        'temperature_p99_K', percentile(abs(temp_delta(:)), 99), ...
        'temperature_rms_K', sqrt(mean(temp_delta(:).^2)), ...
        'phase_p99', percentile(abs(phase_delta(:)), 99), ...
        'phase_rms', sqrt(mean(phase_delta(:).^2)));
    result.periodic = result.endpoint_drift_K <= 0.05 && result.temperature_p99_K <= 0.05 && ...
        result.temperature_rms_K <= 0.01 && result.phase_p99 <= 0.002 && result.phase_rms <= 0.0004;
end

function value = percentile(values, p)
    values = sort(values(:));
    if isempty(values), value = Inf; return; end
    index = max(1, min(numel(values), ceil(p / 100 * numel(values)))); value = values(index);
end

function packet = compact_packet(signals, gates)
    packet = struct('schema', 'ecc_sma_spatial_routed_compact_packet_v1', 'gates', gates);
    names = fieldnames(signals);
    for idx = 1:numel(names)
        x = signals.(names{idx}); n = numel(x.time_s); sample = unique(round(linspace(max(1, n - 10000), n, 50)));
        packet.(names{idx}) = struct('time_s', x.time_s(sample), 'values', x.values(sample, :));
    end
end

function row = progress_row(segment, prior_cycles, target_cycles, segment_root)
    row = struct('prior_cycles', prior_cycles, 'total_cycles', target_cycles, ...
        'segment_walltime_s', segment.segment_walltime_s, 'mechanism_pass', segment.mechanism_pass, ...
        'periodic_steady_state', segment.periodic_steady_state, 'near_steady_state', segment.near_steady_state, ...
        'endpoint_drift_K', segment.endpoint_drift_K, ...
        'same_phase_temperature_p99_K', segment.same_phase_temperature_p99_K, ...
        'same_phase_phase_p99', segment.same_phase_phase_p99, ...
        'output_dir', {segment_root}, 'result_path', {segment.result_path}, ...
        'checkpoint_path', {segment.checkpoint_path}, 'failed_gate_names', {failed_names(segment)});
end

function segment_root = next_segment_root(output_root, target_cycles)
    base = fullfile(output_root, sprintf('segment_C%03d', target_cycles));
    if ~isfolder(base)
        segment_root = base;
        return
    end
    retry = 1;
    while true
        candidate = fullfile(output_root, sprintf( ...
            'segment_C%03d_retry%02d', target_cycles, retry));
        if ~isfolder(candidate)
            segment_root = candidate;
            return
        end
        retry = retry + 1;
    end
end

function names = failed_names(segment)
    names = '';
    if ~segment.mechanism_pass, names = 'mechanism_pass'; end
end

function table_value = rows_table(rows)
    if isempty(rows), table_value = table(); return; end
    table_value = struct2table(rows);
end

function state = initial_state(settings, authority_sha256, progress_path, state_path)
    state = struct('schema', 'ecc_sma_spatial_routed_continuation_state_v1', ...
        'status', 'running', 'stop_reason', '', 'current_cycles', 0, ...
        'near_segment_count', 0, 'prior_result_path', '', 'checkpoint_path', '', ...
        'progress_path', progress_path, 'state_path', state_path, ...
        'authority_sha256', authority_sha256, 'rows', empty_rows(), ...
        'started_at', char(datetime('now', 'Format', 'yyyy-MM-dd HH:mm:ss')));
end

function count = update_near_count(previous, near)
    if near, count = previous + 1; else, count = 0; end
end

function package = rejection_package(segment, authority_sha256)
    package = struct('schema', 'ecc_sma_spatial_routed_rejected_segment_v1', ...
        'authority_sha256', authority_sha256, 'result_path', segment.result_path, ...
        'checkpoint_path', segment.checkpoint_path, 'mechanism_pass', false, ...
        'failed_segment_may_resume', false, 'failed_segment_may_interpolate', false);
end

function segment = failed_segment(segment_root, message, sim_calls)
    result_path = fullfile(segment_root, 'compact_execution_receipt.json');
    write_json(result_path, struct('schema', 'ecc_sma_spatial_routed_segment_failure_v1', ...
        'simulation_calls', sim_calls, 'physics_completed', false, 'failure', message));
    segment = struct('mechanism_pass', false, 'periodic_steady_state', false, ...
        'near_steady_state', false, 'endpoint_drift_K', Inf, ...
        'same_phase_temperature_p99_K', Inf, 'same_phase_phase_p99', Inf, ...
        'result_path', result_path, 'checkpoint_path', '', 'rejected', true);
end

function [model, cold_targets, receipt] = prepare_model(root_dir, authority, execution, output_root, maximum_cycles)
    source_model = char(string(execution.target_model.path));
    target = fullfile(output_root, 'heatdrive_ecc_coupled_se21.slx');
    if ~isfile(target), copyfile(source_model, target); end
    assert(strcmpi(file_hash(target), execution.target_model.sha256), 'Prepared model hash changed.');
    c2 = read_json(execution.c2_inputs.path);
    Load_HeatDriveECC_SMARoutedRuntime(fullfile(root_dir, 'verification'), ...
        read_json(c2.program.path), read_json(c2.reference.path), target, output_root);
    addpath(fileparts(execution.candidate_library.path), '-begin');
    load_system(execution.candidate_library.path);
    load_system(target);
    [~, model] = fileparts(target);
    cold_targets = build_cold_targets(execution, model);
    assignin('base', 'cold_public_targets', cold_targets);
    receipt = Extend_HeatDriveECC_SMARoutedRuntimeHorizon(maximum_cycles * 10, 10);
    set_param(model, 'SimulationMode', 'normal', 'Solver', 'ode3', 'FixedStep', '0.001');
end

function point = build_cold_targets(execution, model)
    adapter = read_json(execution.adapter_target_package.path);
    point = simscape.op.OperatingPoint;
    selected = {[model '/SMA_SHEX_RoutedInventory'], [model '/SMA_HHEX_RoutedInventory']};
    skipped = cellstr(string(execution.skipped_replaced_block_targets));
    for q = adapter.targets(:).'
        if any(strcmp(char(string(q.block_path)), selected)) || any(strcmp(char(string(q.path)), skipped)), continue; end
        point = set(point, char(string(q.path)), simscape.op.Target(double(q.value), char(string(q.unit)), char(string(q.priority))));
    end
    for block = selected
        names = get_param(block{1}, 'MaskNames');
        p = str2double(get_param(block{1}, 'p_reference')); temp = str2double(get_param(block{1}, 'cold_temperature'));
        for idx = 1:4
            point = set(point, sprintf('%s/cell_%d/p_I', block{1}, idx), simscape.op.Target(p, 'Pa', 'Low'));
            point = set(point, sprintf('%s/cell_%d/T_I', block{1}, idx), simscape.op.Target(temp, 'K', 'High'));
        end
    end
    for q = execution.private_endpoint_targets(:).'
        point = set(point, char(string(q.path)), simscape.op.Target(double(q.value), char(string(q.unit)), char(string(q.priority))));
    end
    for q = execution.private_endpoint_inventory_targets(:).'
        point = set(point, char(string(q.path)), simscape.op.Target(double(q.value), char(string(q.unit)), char(string(q.priority))));
    end
end

function persist_state(path, state, settings, authority_sha256)
    settings_contract = settings; settings_contract.authority_sha256 = authority_sha256;
    save(path, 'state', 'settings_contract', '-v7.3');
end

function value = settings_contract(settings, authority_sha256)
    value = settings; value.authority_sha256 = authority_sha256;
end

function write_efficiency_review(state, settings, authority_sha256, trigger)
    accepted = sum([state.rows.mechanism_pass]);
    if ~(strcmp(trigger, 'terminal_mechanism_failure') || mod(accepted, 5) == 0 && accepted > 0), return; end
    path = fullfile(settings.output_root, sprintf('steady_continuation_efficiency_review_%03d.json', accepted));
    if isfile(path), return; end
    write_json(path, struct('schema', 'ecc_sma_spatial_routed_efficiency_review_v1', ...
        'trigger', trigger, 'accepted_count', accepted, 'current_cycles', state.current_cycles, ...
        'authority_sha256', authority_sha256, 'human_facing_per_segment_notification', false, ...
        'scientific_gates_changed', false, 'failed_attempt_promoted', false, ...
        'next_action', state.stop_reason));
end

function value = merge_structs(base, override)
    value = base; names = fieldnames(override);
    for idx = 1:numel(names), value.(names{idx}) = override.(names{idx}); end
end

function validate_settings(settings)
    assert(~isempty(strtrim(char(string(settings.authority_path)))), ...
        'authority_path is required.');
    assert(settings.segment_cycles == 20 && mod(settings.maximum_cycles, 20) == 0, ...
        'This runner requires 20-cycle segments and a multiple-of-20 horizon.');
end

function rows = empty_rows()
    rows = struct('prior_cycles', {}, 'total_cycles', {}, ...
        'segment_walltime_s', {}, 'mechanism_pass', {}, ...
        'periodic_steady_state', {}, 'near_steady_state', {}, ...
        'endpoint_drift_K', {}, 'same_phase_temperature_p99_K', {}, ...
        'same_phase_phase_p99', {}, 'output_dir', {}, 'result_path', {}, ...
        'checkpoint_path', {}, 'failed_gate_names', {});
end

function close_model(model)
    try, bdclose(model); catch, end
end

function value = read_json(path), value = jsondecode(fileread(path)); end

function write_json(path, value)
    fid = fopen(path, 'w', 'n', 'UTF-8'); assert(fid >= 0); cleanup = onCleanup(@() fclose(fid));
    fprintf(fid, '%s\n', jsonencode(value, 'PrettyPrint', true)); clear cleanup
end

function digest = file_hash(path)
    fid = fopen(path, 'rb'); assert(fid >= 0); cleanup = onCleanup(@() fclose(fid));
    md = java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(fid), md.update(fread(fid, 1048576, '*uint8')); end
    digest = upper(reshape(dec2hex(typecast(md.digest(), 'uint8'), 2).', 1, [])); clear cleanup
end
