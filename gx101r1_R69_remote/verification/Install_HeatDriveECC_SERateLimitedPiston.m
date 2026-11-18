function result=Install_HeatDriveECC_SERateLimitedPiston(repo,model,folder,spec,plan)
% Replace only the piston body; retain each named conserving net and mask value.
    verify(spec.rate_limit_plan_path,spec.rate_limit_plan_sha256);
    rate=jsondecode(fileread(spec.rate_limit_plan_path));
    assert(strcmp(rate.schema,'ecc_se_independent_rate_limited_body_v1') && ...
        rate.time_constant_s>0 && rate.sampling_seconds==plan.step_s && ...
        isequal(rate.preserved_static_compliance_m3_Pa,plan.compliance_m3_Pa) && ...
        ~rate.recovery_source && ~rate.production_claim);
    verify(rate.baseline_execution_path,rate.baseline_execution_sha256);
    verify(rate.baseline_readback_path,rate.baseline_readback_sha256);
    e=jsondecode(fileread(rate.baseline_execution_path));
    r=jsondecode(fileread(rate.baseline_readback_path));
    assert(e.collection_complete && ~e.OP_imported_or_saved && r.C1_observed_scope_pass && ...
        strcmp(r.execution_sha256,rate.baseline_execution_sha256) && ...
        strcmp(e.packets.drive.sha256,rate.baseline_drive_sha256) && ...
        strcmp(e.r8_execution_sha256,spec.r8_execution_sha256) && ...
        strcmp(e.r8_readback_sha256,spec.r8_readback_sha256));
    src=fullfile(repo,'verification','simscape_SE_rate_limited','+ecc_se_rate','damped_piston.ssc');
    assert(strcmpi(char(java.io.File(src).getCanonicalPath()),char(java.io.File(rate.component_path).getCanonicalPath())));
    verify(src,rate.component_sha256);
    build=fullfile(folder,'component_build');package=fullfile(build,'+ecc_se_rate');
    mkdir(package);copyfile(src,package);cd(build);
    ssc_build('ecc_se_rate');addpath(build);cd(folder);
    lib='ecc_se_rate_lib';load_system(lib);
    libpath=get_param(lib,'FileName');
    blocks=setdiff(find_system(lib,'SearchDepth',1,'Type','Block'),{lib});
    source='ecc_se_rate.damped_piston';
    selected=blocks(cellfun(@(x)strcmp(get_param(x,'SourceFile'),source),blocks));
    assert(isscalar(selected));

    leaf='SE_CompliantSharedPiston';piston=[model '/' leaf];
    assert(strcmp(get_param(piston,'SourceFile'),'ecc_se_compliance.compliant_piston'));
    mask_names={'piston_area','dead_volume','stroke','port_area','x_start','p_start_A','p_start_B', ...
        'T_start_A','T_start_B','charge_volume_A','charge_volume_B','compliance_A','compliance_B', ...
        'auxiliary_C_A','auxiliary_C_B','reference_mass_A','reference_mass_B','energy_start_A','energy_start_B'};
    original=struct();pairs={};
    for key=mask_names
        for name={key{1},[key{1} '_unit']}
            original.(name{1})=get_param(piston,name{1});
            pairs=[pairs,{name{1},original.(name{1})}]; %#ok<AGROW>
        end
    end
    scratch='ecc_se_rate_ports';assert(~bdIsLoaded(scratch));new_system(scratch);
    cleanup=onCleanup(@() close_system(scratch,0));
    before=port_witness(piston,scratch);
    assert(isequal(sort(fieldnames(before)),{'A';'B';'C';'HA';'HB';'R'}));
    position=get_param(piston,'Position');
    hit=replace_block(model,'Name',leaf,selected{1},'noprompt');
    assert(isscalar(hit) && strcmp(hit{1},piston) && strcmp(get_param(piston,'SourceFile'),source));
    set_param(piston,'Position',position,pairs{:},'relaxation_time',sprintf('%.17g',rate.time_constant_s), ...
        'relaxation_time_unit','s');
    for key=fieldnames(original).',assert(strcmp(get_param(piston,key{1}),original.(key{1})));end
    after=port_witness(piston,scratch);
    assert(isequaln(before,after),'Piston replacement changed a named, typed conserving connection.');
    result=struct('schema','ecc_se_native_wall_installation_v1','plan_sha256',spec.rate_limit_plan_sha256, ...
        'source',source,'source_sha256',rate.component_sha256,'time_constant_s',rate.time_constant_s, ...
        'installer_sha256',file_hash([mfilename('fullpath') '.m']),'library_path',libpath, ...
        'library_sha256',file_hash(libpath),'unchanged_mask_values',original, ...
        'unchanged_typed_neighbors',before,'cold_wall_offsets_m3',[0 0]);
    clear cleanup
end

function result=port_witness(piston,scratch)
    result=struct();
    for row=Map_HeatDriveECC_PhysicalPortHandles(piston,scratch)
        p=row{1};assert(strcmp(p.interface_type,'Domain') && ~isempty(p.domain));
        hs=peers(piston,[p.side num2str(p.index)]);labels=cell(size(hs));
        for i=1:numel(hs)
            block=get_param(hs(i),'Parent');h=get_param(block,'PortHandles');
            left=find(h.LConn==hs(i));right=find(h.RConn==hs(i));
            assert(numel(left)+numel(right)==1,'Unexpected piston peer handle.');
            if ~isempty(left),type=['LConn' num2str(left)];else,type=['RConn' num2str(right)];end
            assert(ismember(p.handle,peers(block,type)),'Nonreciprocal piston conserving neighbor.');
            labels{i}=[block ':' type];
        end
        result.(p.name)=struct('domain',p.domain,'neighbors',{sort(labels)});
    end
end
function h=peers(block,type)
    x=get_param(block,'PortConnectivity');x=x(strcmp({x.Type},type));
    assert(isscalar(x));h=x.DstPort(:);assert(all(h>0) && numel(h)==numel(unique(h)));
end
function verify(path,d),assert(strcmp(file_hash(path),d),'Changed input: %s',path);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0,'Cannot read %s',path);cl=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
