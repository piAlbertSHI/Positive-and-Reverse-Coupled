function record=Export_HeatDriveECC_BlockCostProfile(output)
% Public Simulink profiler trees only; no solver internals or physical state.
    data=output.SimulationMetadata.TimingInfo.ProfilerData;
    assert(isa(data,'Simulink.profiler.Data'),'No public Simulink profiler result.');
    record=struct('schema','heatdrive_ecc_public_block_cost_profile_v1', ...
        'profiler_class',class(data),'run',char(data.run),'block_rows',{walk_blocks(data.rootUINode,0)}, ...
        'execution_rows',{walk_execution(data.rootExecNode,0)}, ...
        'profiling_changes_runtime_overhead',true,'raw_profile_is_not_numerical_or_physical_validation',true);
end
function rows=walk_blocks(nodes,depth)
    rows={};
    for k=1:numel(nodes)
        node=nodes(k);
        rows{end+1}=struct('path',char(node.path),'depth',depth,'total_time_s',double(node.totalTime), ...
            'self_time_s',double(node.selfTime),'calls',double(node.numberOfCalls)); %#ok<AGROW>
        rows=[rows,walk_blocks(node.children,depth+1)]; %#ok<AGROW>
    end
end
function rows=walk_execution(nodes,depth)
    rows={};
    for k=1:numel(nodes)
        node=nodes(k);
        rows{end+1}=struct('path',char(node.objectPath),'location',char(node.location),'depth',depth, ...
            'total_time_s',double(node.totalTime),'self_time_s',double(node.selfTime), ...
            'calls',double(node.numberOfCalls)); %#ok<AGROW>
        rows=[rows,walk_execution(node.children,depth+1)]; %#ok<AGROW>
    end
end
