function record=Apply_HeatDriveECC_PrescribedSETransport(model,options)
% Replace only the SE actuator boundary; retained port nets are reverified.
    envelope=evalin('base','SE_distributed_pressure_envelope_command');
    valves=evalin('base','L_valve_command');
    [commands,record]=Build_HeatDriveECC_PrescribedSETransport(options,envelope,valves);
    old=Export_HeatDriveECC_TLConnectivity(model);
    scratch='ecc_prescribed_transport_map';assert(~bdIsLoaded(scratch));new_system(scratch);
    cleanup=onCleanup(@() close_system(scratch,0));rows=cell(1,2);stages=[2 4];
    load_system('fl_lib');
    library='fl_lib/Thermal Liquid/Sources/Flow Rate Source (TL)';
    assert(strcmp(get_param(library,'SourceFile'),'foundation.thermal_liquid.sources.flow_rate_source'));
    for k=1:2
        stage=stages(k);source=sprintf('%s/SE_Stage%d_PistonPressureSource',model,stage);
        assert(strcmp(get_param(source,'SourceFile'),'foundation.thermal_liquid.sources.pressure_source') && ...
            strcmp(get_param(source,'power_spec'),'foundation.enum.power_spec.none'));
        area=get_param(source,'area');area_unit=get_param(source,'area_unit');
        temporary=sprintf('%s/PrescribedSETransport%d_Temporary',model,stage);
        add_block(library,temporary,'Position',get_param(source,'Position'), ...
            'source_type','foundation.enum.constant_controlled.controlled', ...
            'flow_type','foundation.enum.mass_volumetric_flow.mass', ...
            'power_spec','foundation.enum.power_spec.none','area',area,'area_unit',area_unit);
        ports=Map_HeatDriveECC_PhysicalPortHandles(temporary,scratch);
        rebuilt=cell(1,2);faces={'A','B'};
        for j=1:2
            p=ports(cellfun(@(r)strcmp(r.name,faces{j}),ports));assert(isscalar(p));
            rebuilt{j}=replace_net_leaf(model,old,[source ':' faces{j}],p{1}.handle);
        end
        delete_block(source);set_param(temporary,'Name',sprintf('SE_Stage%d_PistonPressureSource',stage));
        variable=sprintf('SE_prescribed_transport_stage%d_command',stage);
        assignin('base',variable,commands{k});
        from=sprintf('%s/PrescribedSETransport%d_FromWorkspace',model,stage);
        converter=sprintf('%s/PrescribedSETransport%d_SimulinkPS',model,stage);
        add_block('simulink/Sources/From Workspace',from,'VariableName',variable, ...
            'Interpolate','on','OutputAfterFinalValue','Holding final value', ...
            'Position',[-1600 2600+100*k -1400 2630+100*k]);
        add_block('nesl_utility/Simulink-PS Converter',converter,'Unit','kg/s', ...
            'Position',[-1340 2600+100*k -1240 2630+100*k]);
        ports=Map_HeatDriveECC_PhysicalPortHandles(source,scratch);
        M=ports(cellfun(@(r)strcmp(r.name,'M'),ports));assert(isscalar(M));
        fp=get_param(from,'PortHandles');cp=get_param(converter,'PortHandles');
        assert(numel(cp.RConn)==1);add_line(model,fp.Outport(1),cp.Inport(1),'autorouting','on');
        add_line(model,cp.RConn(1),M{1}.handle,'autorouting','on');
        rows{k}=struct('block_path',source,'legacy_block_name_does_not_define_source_type',true, ...
            'before_source_file','foundation.thermal_liquid.sources.pressure_source', ...
            'after_source_file',get_param(source,'SourceFile'),'command_variable',variable, ...
            'same_A_B_wire_neighbor_keys',{rebuilt},'area',area,'area_unit',area_unit, ...
            'added_blocks',{{from,converter}},'power_spec',get_param(source,'power_spec'));
    end
    new=Export_HeatDriveECC_TLConnectivity(model);
    assert(isequal(net_partition(old),net_partition(new)), ...
        'Changing the actuator must not rewire any retained thermal-liquid face.');
    record.replacements=rows;record.retained_TL_wire_partition_identical=true;
    record.exact_hardware_piston_or_pressure_feasibility_verified=false;
end

function neighbors=replace_net_leaf(model,topology,key,new_handle)
    vertices=topology.vertices;index=find(cellfun(@(r)strcmp(r.key,key),vertices));assert(isscalar(index));
    edges=topology.edges;wire=cellfun(@(r)strcmp(r.kind,'physical_wire_net'),edges);
    labels=conncomp(graph(cellfun(@(r)r.a,edges(wire)),cellfun(@(r)r.b,edges(wire)),[],numel(vertices)));
    ids=find(labels==labels(index));other=vertices(setdiff(ids,index));assert(~isempty(other));
    for k=1:numel(ids)
        live=cellfun(@(r)get_param(r.handle,'Line'),vertices(ids));hit=find(live>0,1);
        if isempty(hit),break;end
        line=live(hit);parent=get_param(line,'LineParent');
        while parent>0,line=parent;parent=get_param(line,'LineParent');end
        delete_line(line);
    end
    assert(all(cellfun(@(r)get_param(r.handle,'Line')<0,vertices(ids))));
    for k=2:numel(other),add_line(model,other{1}.handle,other{k}.handle,'autorouting','on');end
    add_line(model,other{1}.handle,new_handle,'autorouting','on');
    neighbors=sort(cellfun(@(r)r.key,other,'UniformOutput',false));
end

function partition=net_partition(topology)
    edges=topology.edges;wire=cellfun(@(r)strcmp(r.kind,'physical_wire_net'),edges);
    labels=conncomp(graph(cellfun(@(r)r.a,edges(wire)),cellfun(@(r)r.b,edges(wire)),[],numel(topology.vertices)));
    keys=cellfun(@(r)r.key,topology.vertices,'UniformOutput',false);partition={};
    for k=unique(labels),partition{end+1}=strjoin(sort(keys(labels==k)),'|');end %#ok<AGROW>
    partition=sort(partition);
end
