function record=Capture_HeatDriveECC_WindowInterfaceTrace(output,model,contract,destination,window_s)
% Separate exporter: the original StateInterfaceTrace source is hash-frozen
% by existing OP epochs and must not acquire new optional behavior.
    assert(numel(window_s)==2 && window_s(2)>window_s(1));
    assert(isempty(output.ErrorMessage),'State-interface simulation failed: %s',output.ErrorMessage);
    [native,~]=Extract_HeatDriveECC_NativeStorageTraces(output.simlog,model,false, ...
        contract.endpoint_chamber_paths,contract.endpoint_buffer_paths,contract);
    native_packet=Pack_HeatDriveECC_TraceColumns(retain_window(native,window_s)); %#ok<NASGU>
    [boundary,~]=Extract_HeatDriveECC_BoundaryTraces(output.simlog,model,contract.tl_topology,contract.thermal_topology);
    source_packet=Pack_HeatDriveECC_TraceColumns(retain_window(boundary,window_s)); %#ok<NASGU>
    observations={};available=output.who;
    assert(isempty(setdiff(contract.required_workspace_variables,available)));
    for k=1:numel(contract.workspace_variables)
        name=contract.workspace_variables{k};if ~ismember(name,available),continue;end
        v=output.get(name);
        if isstruct(v) && isfield(v,'time') && isfield(v,'signals')
            t=double(v.time(:));data=squeeze(double(v.signals.values));
        elseif isa(v,'timeseries'),t=double(v.Time(:));data=squeeze(double(v.Data));
        else,continue;end
        if isvector(data),data=data(:);
        elseif size(data,1)~=numel(t) && size(data,2)==numel(t),data=data.';end
        assert(size(data,1)==numel(t) && all(isfinite(data),'all'));
        observations{end+1}=struct('block_path',model,'state_name',name,'time_s',t, ...
            'values',data,'channel_count',size(data,2),'unit','model-signal'); %#ok<AGROW>
    end
    workspace_packet=Pack_HeatDriveECC_TraceColumns(retain_window(observations,window_s)); %#ok<NASGU>
    state_observation=Extract_HeatDriveECC_ObservedStates(output.interface_state_history,10,2);
    state_packet=Pack_HeatDriveECC_TraceColumns(retain_window(state_observation.states,window_s)); %#ok<NASGU>
    record=struct('native_trace_count',numel(native),'workspace_trace_count',numel(observations), ...
        'source_trace_count',numel(boundary),'logged_public_state_groups',state_observation.logged_state_group_count, ...
        'retained_window_s',window_s,'time_interpolation_performed',false, ...
        'all_vendor_private_state_fields_exposed',false,'observations_are_not_a_restart_state',true);
    assert(~isfile(destination));save(destination,'native_packet','source_packet','workspace_packet','state_packet','record','-v7');
end

function rows=retain_window(rows,window_s)
    for k=1:numel(rows)
        is_cell=iscell(rows);
        if is_cell,row=rows{k};else,row=rows(k);end
        time=double(row.time_s(:));
        selected=time>=window_s(1)-1e-9 & time<=window_s(2)+1e-9;
        assert(any(selected) && abs(time(find(selected,1))-window_s(1))<=1e-9 && ...
            abs(time(find(selected,1,'last'))-window_s(2))<=1e-9, ...
            'Missing actual retained-window endpoint: %s/%s',row.block_path,row.state_name);
        row.time_s=time(selected);row.values=row.values(selected,:);
        if is_cell,rows{k}=row;else,rows(k)=row;end
    end
end
