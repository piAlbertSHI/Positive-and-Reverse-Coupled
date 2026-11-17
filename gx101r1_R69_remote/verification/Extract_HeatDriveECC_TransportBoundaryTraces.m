function [traces,metadata]=Extract_HeatDriveECC_TransportBoundaryTraces(log,model,tl,thermal)
% Separate source typing protects the frozen pressure-only observation epoch.
    assert(isa(log,'simscape.logging.Node'));
    kinds={'foundation.thermal_liquid.sources.pressure_source', ...
        'foundation.thermal_liquid.sources.flow_rate_source', ...
        'foundation.thermal.sources.temperature','foundation.thermal.sources.controlled_heat_flow'};
    blocks=[tl.blocks(:);thermal.blocks(:)];traces={};rows={};seen={};counts=zeros(1,4);
    for k=1:numel(blocks)
        b=blocks{k};index=find(strcmp(b.source_file,kinds));
        if isempty(index) || ismember(b.block_path,seen),continue;end
        seen{end+1}=b.block_path;counts(index)=counts(index)+1; %#ok<AGROW>
        node=simscape.logging.findNode(log,b.block_path);assert(~isempty(node));
        row=struct('block_path',b.block_path,'source_file',b.source_file, ...
            'parameters',struct(),'trace_names',{{}});
        dialog=fieldnames(get_param(b.block_path,'DialogParameters'));
        for j=1:numel(dialog)
            value=get_param(b.block_path,dialog{j});
            if ischar(value),row.parameters.(dialog{j})=value;end
        end
        names=node.childIds;
        for j=1:numel(names)
            [t,values,unit]=Read_HeatDriveECC_NativeSeries(node.child(names{j}));
            if isempty(t),continue;end
            assert(all(isfinite(t)) && all(isfinite(values),'all'));
            traces{end+1}=struct('block_path',b.block_path,'state_name',names{j}, ...
                'time_s',t(:),'values',values,'unit',unit,'channel_count',size(values,2)); %#ok<AGROW>
            row.trace_names{end+1}=names{j};
        end
        assert(~isempty(row.trace_names));rows{end+1}=row; %#ok<AGROW>
    end
    assert(isequal(counts,[1 2 3 43]) && numel(rows)==49, ...
        'Require exactly one SMA pressure source, two SE flow sources and 46 thermal sources.');
    metadata=struct('schema','heatdrive_ecc_typed_transport_boundary_v1', ...
        'source_count',49,'blocks',{rows},'source_selection',{kinds},'source_type_counts',counts, ...
        'trace_count',numel(traces),'physical_model_modified_by_observer',false, ...
        'complete_cycle_verified',false,'production_recovery_allowed',false);
end
