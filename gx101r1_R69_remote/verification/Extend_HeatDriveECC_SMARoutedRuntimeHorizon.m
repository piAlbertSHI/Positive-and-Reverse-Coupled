function receipt = Extend_HeatDriveECC_SMARoutedRuntimeHorizon(horizon_s, period_s)
% Extend the existing route command timeseries without changing its waveform.
% The runtime loader provides two identical 10 s cycles (0..20 s).  Long
% segments must expose the same command contract over their full horizon;
% holding the final zero sample would silently stop the physical cycle.
    if nargin < 1 || isempty(horizon_s), horizon_s = 200.0; end
    if nargin < 2 || isempty(period_s), period_s = 10.0; end
    assert(isnumeric(horizon_s) && isscalar(horizon_s) && isfinite(horizon_s) && ...
        horizon_s > 0 && abs(horizon_s / period_s - round(horizon_s / period_s)) < 1e-12, ...
        'Horizon must be a positive integer number of command periods.');
    assert(isnumeric(period_s) && isscalar(period_s) && isfinite(period_s) && period_s > 0, ...
        'Command period must be positive.');

    names = {'SE_compliant_requested_velocity', ...
        'SE_PhaseSynchronousValve_1', 'SE_PhaseSynchronousValve_2', ...
        'SE_PhaseSynchronousValve_3', 'SE_PhaseSynchronousValve_4', ...
        'SE_PhaseSynchronousValve_5', 'SE_PhaseSynchronousValve_6'};
    cycles = round(horizon_s / period_s);
    records = struct('name', {}, 'source_sample_count', {}, ...
        'extended_sample_count', {}, 'period_s', {}, 'horizon_s', {}, ...
        'two_cycle_repeatable', {});

    for name_index = 1:numel(names)
        name = names{name_index};
        value = evalin('base', name);
        assert(isa(value, 'timeseries'), ...
            'Runtime command is not a timeseries: %s', name);
        source_time = double(value.Time(:));
        source_data = double(value.Data);
        if size(source_data, 1) ~= numel(source_time) && ...
                size(source_data, 2) == numel(source_time)
            source_data = source_data.';
        end
        assert(size(source_data, 1) == numel(source_time) && ...
            numel(source_time) >= 3 && all(diff(source_time) > 0), ...
            'Invalid runtime command clock: %s', name);
        assert(abs(source_time(1)) <= 1e-12 && ...
            abs(source_time(end) - 2 * period_s) <= 1e-9, ...
            'Runtime command does not expose the expected two-cycle horizon: %s', name);

        first_mask = source_time <= period_s + 1e-12;
        first_time = source_time(first_mask);
        first_data = source_data(first_mask, :);
        second_time = first_time + period_s;
        second_data = interp1(source_time, source_data, second_time, 'linear');
        repeatable = max(abs(second_data(:) - first_data(:))) <= 1e-12;
        assert(repeatable, ...
            'The two-cycle runtime command is not periodic: %s', name);

        time = zeros(1 + cycles * (numel(first_time) - 1), 1);
        data = zeros(size(time, 1), size(first_data, 2));
        cursor = 1;
        for cycle_index = 0:(cycles - 1)
            count = numel(first_time);
            span = cursor:(cursor + count - 2);
            time(span) = first_time(1:end-1) + cycle_index * period_s;
            data(span, :) = first_data(1:end-1, :);
            cursor = cursor + count - 1;
        end
        time(end) = horizon_s;
        data(end, :) = first_data(end, :);
        extended = timeseries(data, time, 'Name', name);
        assignin('base', name, extended);
        records(end + 1) = struct('name', name, ... %#ok<AGROW>
            'source_sample_count', numel(source_time), ...
            'extended_sample_count', numel(time), 'period_s', period_s, ...
            'horizon_s', horizon_s, 'two_cycle_repeatable', repeatable);
    end
    receipt = struct('schema', 'ecc_sma_routed_runtime_horizon_extension_v1', ...
        'period_s', period_s, 'horizon_s', horizon_s, 'cycles', cycles, ...
        'waveform_contract', 'bitwise periodic first-cycle samples; no state or parameter reset', ...
        'records', records);
end
