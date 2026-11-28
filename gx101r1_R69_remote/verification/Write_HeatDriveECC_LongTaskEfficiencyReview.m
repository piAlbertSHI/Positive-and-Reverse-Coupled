function [state, review_path] = Write_HeatDriveECC_LongTaskEfficiencyReview( ...
        state, settings, root_dir, policy, force, trigger)
% Write a sparse efficiency review at a continuation boundary or terminal event.
    review_path = '';
    state = ensure_review_state(state);
    accepted_total = sum(state.rows.mechanism_pass);
    accepted_since = accepted_total - ...
        state.last_self_review_accepted_segments;
    elapsed_hours = max(0, hours(datetime('now') - ...
        state.last_self_review_at));
    terminal = ~strcmp(state.status, 'running');
    due_by_count = accepted_since >= ...
        policy.self_review.review_at_accepted_segments;
    due_by_time = elapsed_hours >= policy.self_review.review_after_hours;
    if ~(force || terminal || due_by_count || due_by_time)
        return;
    end

    first_row = min(state.last_self_review_row_count + 1, ...
        height(state.rows) + 1);
    window = state.rows(first_row:end, :);
    accepted = window.mechanism_pass;
    accepted_cycles = sum(window.total_cycles(accepted) - ...
        window.prior_cycles(accepted));
    walltime = window.segment_walltime_s;
    walltime = walltime(isfinite(walltime) & walltime >= 0);
    walltime_sum = sum(walltime);
    if walltime_sum > 0
        cycles_per_wall_hour = accepted_cycles / walltime_sum * 3600;
    else
        cycles_per_wall_hour = 0;
    end

    latest = latest_segment_summary(state.rows);
    review_id = state.self_review_count + 1;
    review_path = fullfile(settings.output_root, sprintf( ...
        'steady_continuation_efficiency_review_%03d.json', review_id));
    while isfile(review_path)
        review_id = review_id + 1;
        review_path = fullfile(settings.output_root, sprintf( ...
            'steady_continuation_efficiency_review_%03d.json', review_id));
    end

    repo = fileparts(root_dir);
    runner_path = fullfile(root_dir, 'verification', ...
        'Run_HeatDriveECC_LongSteadyContinuation.m');
    policy_path = fullfile(root_dir, 'verification', ...
        'long_task_control_policy.json');
    [git_status, dirty_text] = system(sprintf( ...
        'git -C "%s" status --porcelain', repo));
    review = struct();
    review.schema = 'heatdrive_ecc_long_task_efficiency_review_v1';
    review.review_id = review_id;
    review.created_at = char(datetime('now', 'Format', ...
        'yyyy-MM-dd HH:mm:ss'));
    review.trigger = trigger;
    if terminal
        review.trigger = ['terminal_' state.status];
    elseif due_by_count
        review.trigger = 'accepted_segment_threshold';
    elseif due_by_time
        review.trigger = 'elapsed_time_at_natural_segment_boundary';
    end
    review.code_commit = git_head(root_dir);
    review.code_worktree_status_available = git_status == 0;
    review.code_worktree_dirty = git_status == 0 && ...
        ~isempty(strtrim(dirty_text));
    review.runner_source_path = runner_path;
    review.runner_source_sha256 = sha256_file(runner_path);
    review.control_policy_path = policy_path;
    review.control_policy_sha256 = sha256_file(policy_path);
    review.chain_status = state.status;
    review.stop_reason = state.stop_reason;
    if terminal
        review.process_exit_state = 'runner_terminal_before_natural_return';
    else
        review.process_exit_state = 'same_MATLAB_process_at_natural_boundary';
    end
    review.current_cycles = state.current_cycles;
    review.target_cycles = get_state_field(state, ...
        'last_attempt_cycles', state.current_cycles);
    review.accepted_result_path = state.prior_result_path;
    review.accepted_checkpoint_path = state.checkpoint_path;
    if isfield(state, 'last_terminal_error_identifier')
        review.terminal_error = struct( ...
            'identifier', state.last_terminal_error_identifier, ...
            'message', state.last_terminal_error_message);
    end
    review.accepted_authority = struct( ...
        'result_path', state.prior_result_path, ...
        'checkpoint_path', state.checkpoint_path);
    review.latest_segment = latest;
    review.legacy_history_included = ...
        state.self_review_migrated_legacy_state;
    review.mechanism_pass = summary_field(latest, 'mechanism_pass', []);
    review.all_required_pass = summary_field(latest, 'all_required_pass', []);
    review.periodic_steady_state = summary_field( ...
        latest, 'periodic_steady_state', []);
    review.near_steady_state = summary_field( ...
        latest, 'near_steady_state', []);
    review.endpoint_drift_K = summary_field(latest, 'endpoint_drift_K', []);
    review.same_phase_temperature_drift_K = summary_field( ...
        latest, 'same_phase_temperature_drift_K', []);
    review.same_phase_phase_drift = summary_field( ...
        latest, 'same_phase_phase_drift', []);
    review.eq9_lift_K = summary_field(latest, 'eq9_lift_K', []);
    review.eq10_SCP_W_per_g = summary_field( ...
        latest, 'eq10_SCP_W_per_g', []);
    review.window = struct( ...
        'attempt_count', height(window), ...
        'accepted_count', sum(accepted), ...
        'rejected_count', sum(~accepted), ...
        'accepted_cycle_advance', accepted_cycles, ...
        'walltime_sum_s', walltime_sum, ...
        'walltime_metric', ...
            'sum of reported segment_walltime_s values; simulation metric', ...
        'median_attempt_walltime_s', median_or_zero(walltime), ...
        'accepted_cycles_per_wall_hour', cycles_per_wall_hour, ...
        'failed_gate_counts', failure_gate_counts(window), ...
        'failure_signatures', failure_signatures(window));
    review.governance = struct( ...
        'scientific_gates_changed', false, ...
        'failed_attempt_promoted', false, ...
        'state_reset', false, ...
        'human_facing_per_segment_notification', false);
    review.scientific_gates_changed = false;
    if strcmp(state.status, 'running')
        review.next_action = ...
            'Continue the same chain and MATLAB session from accepted_authority.';
    elseif any(strcmp(state.status, {'mechanism_failure','simulation_error'}))
        review.next_action = ...
            'Stop; diagnose the recorded failure before any new run. Keep the last accepted authority.';
    else
        review.next_action = ...
            'Do not extend automatically; review the terminal state and scientific gates.';
    end

    try
        write_json(review_path, review);
    catch exception
        warning('HeatDriveECC:EfficiencyReviewFailed', ...
            'Could not write efficiency review: %s', exception.message);
        review_path = '';
        return;
    end
    state.self_review_count = review_id;
    state.last_self_review_at = datetime('now');
    state.last_self_review_accepted_segments = accepted_total;
    state.last_self_review_row_count = height(state.rows);
    state.last_self_review_path = review_path;
    state.last_self_review_sha256 = sha256_file(review_path);
    fprintf('STEADY_EFFICIENCY_REVIEW path=%s attempts=%d accepted=%d rejected=%d\n', ...
        review_path, height(window), sum(accepted), sum(~accepted));
end

function state = ensure_review_state(state)
    if ~ismember('failed_gate_names', state.rows.Properties.VariableNames)
        state.rows.failed_gate_names = repmat({''}, height(state.rows), 1);
    end
    legacy_state = ~isfield(state, 'self_review_count');
    if legacy_state, state.self_review_count = 0; end
    if ~isfield(state, 'self_review_migrated_legacy_state')
        state.self_review_migrated_legacy_state = true;
    end
    if ~isfield(state, 'last_self_review_at')
        if isfield(state, 'last_self_review_datenum')
            state.last_self_review_at = datetime( ...
                state.last_self_review_datenum, 'ConvertFrom', 'datenum');
            state = rmfield(state, 'last_self_review_datenum');
        else
            try
                state.last_self_review_at = datetime(state.started_at, ...
                    'InputFormat', 'yyyy-MM-dd HH:mm:ss');
            catch
                state.last_self_review_at = datetime('now');
            end
        end
    end
    if ~isfield(state, 'last_self_review_accepted_segments')
        state.last_self_review_accepted_segments = 0;
    end
    if ~isfield(state, 'last_self_review_row_count')
        state.last_self_review_row_count = 0;
    end
end

function summary = latest_segment_summary(rows)
    if isempty(rows), summary = struct(); return; end
    row = rows(end, :);
    summary = struct( ...
        'prior_cycles', row.prior_cycles, ...
        'total_cycles', row.total_cycles, ...
        'mechanism_pass', row.mechanism_pass, ...
        'all_required_pass', row.all_required_pass, ...
        'periodic_steady_state', row.periodic_steady_state, ...
        'near_steady_state', row.near_steady_state, ...
        'endpoint_drift_K', row.endpoint_drift_K, ...
        'same_phase_temperature_drift_K', ...
            row.same_phase_temperature_drift_K, ...
        'same_phase_phase_drift', row.same_phase_phase_drift, ...
        'eq9_lift_K', row.eq9_lift_K, ...
        'eq10_SCP_W_per_g', row.eq10_SCP_W_per_g, ...
        'failed_gate_names', row.failed_gate_names{1}, ...
        'output_dir', row.output_dir{1});
end

function records = failure_gate_counts(rows)
    names = {};
    failed = find(~rows.mechanism_pass);
    for idx = failed(:).'
        value = strtrim(char(rows.failed_gate_names{idx}));
        if ~isempty(value), names = [names, strsplit(value, ';')]; %#ok<AGROW>
        end
    end
    records = frequency_records(names, 'gate');
end

function records = failure_signatures(rows)
    signatures = {};
    failed = find(~rows.mechanism_pass);
    for idx = failed(:).'
        value = strtrim(char(rows.failed_gate_names{idx}));
        if isempty(value), value = 'unspecified_mechanism_failure'; end
        signatures{end + 1} = value; %#ok<AGROW>
    end
    records = frequency_records(signatures, 'signature');
end

function records = frequency_records(values, label)
    if isempty(values)
        records = struct(label, {}, 'count', {});
        return;
    end
    [unique_values, ~, group] = unique(values);
    counts = accumarray(group(:), 1);
    records = struct(label, cell(numel(unique_values), 1), ...
        'count', num2cell(counts));
    for idx = 1:numel(unique_values)
        records(idx).(label) = unique_values{idx};
    end
end

function value = median_or_zero(values)
    if isempty(values), value = 0; else, value = median(values); end
end

function value = get_state_field(state, name, fallback)
    if isfield(state, name), value = state.(name); else, value = fallback; end
end

function value = summary_field(summary, name, fallback)
    if isfield(summary, name), value = summary.(name); else, value = fallback; end
end

function write_json(path, value)
    fid = fopen(path, 'w', 'n', 'UTF-8');
    assert(fid >= 0, 'HeatDriveECC:EfficiencyReviewWriteFailed', ...
        'Cannot open efficiency review: %s', path);
    cleanup = onCleanup(@() fclose(fid));
    fprintf(fid, '%s\n', jsonencode(value, 'PrettyPrint', true));
    clear cleanup
end

function digest = sha256_file(path)
    fid = fopen(path, 'rb');
    assert(fid >= 0, 'HeatDriveECC:HashOpenFailed', ...
        'Cannot open file for SHA-256: %s', path);
    cleanup = onCleanup(@() fclose(fid));
    md = java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(fid)
        md.update(fread(fid, 1048576, '*uint8'));
    end
    digest = upper(reshape(dec2hex(typecast(md.digest(), 'uint8'), 2).', 1, []));
    clear cleanup
end

function value = git_head(root_dir)
    [status, text_value] = system(sprintf( ...
        'git -C "%s" rev-parse HEAD', fileparts(root_dir)));
    if status == 0, value = strtrim(text_value); else, value = 'unavailable'; end
end
