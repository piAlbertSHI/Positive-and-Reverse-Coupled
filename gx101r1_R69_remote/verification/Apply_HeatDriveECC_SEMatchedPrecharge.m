function [kept,request,record]=Apply_HeatDriveECC_SEMatchedPrecharge(model,kept,spec,case2)
% Apply only explicit cold EOS targets and the six SE valve command inputs.
    assert(strcmp(file_hash(spec.matched_precharge_path),spec.matched_precharge_sha256));
    r=jsondecode(fileread(spec.matched_precharge_path));
    assert(strcmp(r.schema,'ecc_se_matched_cold_precharge_recipe_v1') && r.public_initialization_only && ...
        ~r.private_Operating_Point_loaded && ~r.native_C1_admission && spec.cold_preflight_s==.020 && ...
        all([r.pistons.initial_wall_offset_m3]==0) && r.wall_tau_s==1);
    assert(strcmp(file_hash(r.candidate_path),r.candidate_sha256));
    assert(numel(r.matched_SE_pipe_EOS_targets)==23 && numel(kept)==150);
    modified=false(size(kept));
    for entry=r.matched_SE_pipe_EOS_targets(:).'
        i=find(strcmp({kept.block_path},entry.block_path) & strcmp({kept.state_name},'u_I'));
        assert(isscalar(i) && ~modified(i) && isequaln(kept(i),entry.original) && ...
            strcmp(entry.new_energy_target.path,entry.original.path) && entry.keep_nominal_pipe_mass_heat_capacity_and_geometry);
        kept(i).value=entry.new_energy_target.value;modified(i)=true;
    end
    unmodified=kept(~modified);assert(isequaln(unmodified(:),r.retained_unmodified_public_targets(:)));
    leaf=[model '/SE_CompliantSharedPiston'];
    assert(strcmp(get_param(leaf,'SourceFile'),'ecc_se_rate.damped_piston'), 'Expected the qualified damped body.');
    set_param(leaf,'stroke',num(r.physical_stroke_limit_m),'stroke_unit','m');
    for side=r.pistons(:).'
        s=side.side;
        assert(ismember(s,{'A','B'}) && strcmp(get_param(leaf,['T_start_' s '_unit']),'K') && ...
            str2double(get_param(leaf,['T_start_' s]))==side.temperature_K && ...
            abs(str2double(get_param(leaf,['reference_mass_' s]))-side.mass_kg)<1e-15 && ...
            abs(str2double(get_param(leaf,['auxiliary_C_' s]))-side.unchanged_auxiliary_heat_capacity_J_K)<1e-12);
        set_param(leaf,['p_start_' s],num(side.pressure_Pa),['p_start_' s '_unit'],'Pa', ...
            ['charge_volume_' s],num(side.charge_volume_m3),['charge_volume_' s '_unit'],'m^3', ...
            ['energy_start_' s],num(side.extensive_energy_target_J),['energy_start_' s '_unit'],'J');
    end
    t=(0:10000)'*.001;v=zeros(size(t));q=zeros(numel(t),6);
    assert(isequal([r.velocity_programs.stage],[2 4]) && isequal([r.velocity_programs.start_s],[3.5 8.5]));
    for k=1:2
        p=r.velocity_programs(k);local=t-p.start_s;
        v_k=interp1(p.knot_local_time_s(:),p.requested_signed_velocity_m_s(:),local,'linear',0.);
        assert(abs(sum(v_k)*.001-p.expected_signed_travel_m)<1e-11);
        v=v+v_k;f=max(0.,min(1.,min(local/r.two_openings_s(1),(1.5-local)/r.two_openings_s(2))));
        q(:,3*k-2:3*k)=repmat(f,1,3);
    end
    assert(all(~(q(:,1)>0. & q(:,4)>0.)) && abs(sum(v)*.001)<1e-11 && max(cumsum(v)*.001)<r.physical_stroke_limit_m);
    pos=all(q(:,1:3)>=.999,2) & all(q(:,4:6)<=.001,2);
    neg=all(q(:,4:6)>=.999,2) & all(q(:,1:3)<=.001,2);
    assert(all(pos(v>1e-12)) && all(neg(v<-1e-12)) && all(abs(v(t<=spec.cold_preflight_s))<1e-12));
    request=timeseries(v,t);

    wires=fullfile(fileparts(case2.model_path),'native_wire_change.json');
    assert(strcmp(file_hash(wires),case2.wire_change_sha256));
    w=jsondecode(fileread(wires));taps=w.valve_signal_witness;old={};after={};paths={};
    for k=1:6
        row=taps(k);converter=row.physical_signal_from;assert(strcmp(row.drive_input,sprintf('l%d',k)));
        h=get_param(converter,'PortHandles');assert(isscalar(h.Inport) && isscalar(h.RConn));
        before=physical_peers(converter);owners=arrayfun(@(p)get_param(p,'Parent'),before,'UniformOutput',false);
        assert(isequal(sort(owners(:)),sort({[model '/' row.valve];[model '/SE_SharedMechanicalDrive']})));
        line=get_param(h.Inport,'Line');assert(line>0 && isequal(get_param(line,'DstPortHandle'),h.Inport));
        source=getfullname(get_param(line,'SrcBlockHandle'));
        variable=sprintf('SE_PhaseSynchronousValve_%d',k);path=[model '/' variable];
        assignin('base',variable,timeseries(q(:,k),t));
        add_block('simulink/Sources/From Workspace',path,'VariableName',variable,'Interpolate','on', ...
            'OutputAfterFinalValue','Holding final value');
        ports=get_param(path,'PortHandles');delete_line(line);add_line(model,ports.Outport,h.Inport,'autorouting','on');
        changed=get_param(h.Inport,'Line');assert(strcmp(getfullname(get_param(changed,'SrcBlockHandle')),path) && ...
            isequal(before,physical_peers(converter)));
        old{end+1}=source;after{end+1}=path;paths{end+1}=converter; %#ok<AGROW>
    end
    record=struct('recipe_sha256',spec.matched_precharge_sha256,'source_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'exclusive_SE_valve_input_replacements',{paths},'before_simulink_sources',{old},'after_simulink_sources',{after}, ...
        'physical_PS_fanout_unchanged',true,'preserved_unmodified_public_coordinates',nnz(~modified), ...
        'matched_SE_pipe_EOS_coordinates',nnz(modified),'intended_pressure_stroke_contract',r.pistons, ...
        'new_geometry_max_stroke_m',r.physical_stroke_limit_m,'commanded_full_program_peak_stroke_m',max(cumsum(v)*.001), ...
        'diagnostic_prelude_only',true,'cycle_or_restart_qualified',false);
end

function peers=physical_peers(block)
    p=get_param(block,'PortConnectivity');r=p(strcmp({p.Type},'RConn1'));
    assert(isscalar(r));peers=sort(r.DstPort(:));assert(numel(peers)==2);
end
function x=num(v),x=sprintf('%.17g',v);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);cl=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
