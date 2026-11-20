function result=Review_HeatDriveECC_SENativeThermalWindow(index_file,digest,output)
% Re-evaluate the original periodicity gate on accepted native observations only.
    assert(~isfile(output) && strcmp(file_hash(index_file),digest));
    w=jsondecode(fileread(index_file));
    split=strcmp(w.schema,'ecc_se_native_rolling_window_split_tail_v1');
    assert((strcmp(w.schema,'ecc_se_native_rolling_window_index_v1') || split) && ...
        w.sample_step_s==.001 && ~w.production_recovery_allowed);
    bounds=w.absolute_ticks(:).';assert(diff(bounds)==100000 && mod(bounds(1),10000)==0);
    edges=bounds(1):10000:bounds(2);
    if split
        tail=w.last_cycle_ticks(:).';
        assert(numel(tail)==4 && isequal(tail([1 end]),edges(end-1:end)) && ...
            all(tail==round(tail)) && all(diff(tail)>=2500 & diff(tail)<=4000));
        edges=[edges(1:end-1) tail(2:end)];
    end
    assert(numel(w.segments)==numel(edges)-1);
    opt=w.options;
    assert(strcmp(file_hash(opt.path),opt.sha256));s=load(opt.path,'options');options=s.options;
    assert(options.schedule.tau_cycle_s==10 && options.simulation.fixed_step_s==.001);options.cycle_count=10;
    model='heatdrive_ecc_coupled_se21';
    table={'SMA_T_21_K','workspace',model,'SMA_Tx21_internal',1:21;
           'SE_T_21_K','workspace',model,'SE_Tx21_internal',1:21;
           'SHEX_T_K','storage',w.sink_paths.SHEX,'T',1;
           'HHEX_T_K','storage',w.sink_paths.HHEX,'T',1;
           'CHEX_T_K','storage',w.sink_paths.CHEX,'T',1;
           'xM_SMA_21','workspace',model,'ECC_constitutive21_output',43:63;
           'xM_SE_21','workspace',model,'ECC_constitutive21_output',64:84};
    physical=struct();max_roundoff=0;
    for j=1:size(table,1)
        physical.(table{j,1})=zeros(100001,numel(table{j,5}));
    end
    for i=1:numel(w.segments)
        item=w.segments(i);
        first=edges(i);last=edges(i+1);expected=(first:last)'*.001;
        assert(isequal(item.absolute_ticks(:).',[first last]));
        bank=struct();
        for g={'workspace','storage'}
            p=item.packets.(g{1});assert(strcmp(file_hash(p.path),p.sha256));
            x=load(p.path,'packet');p=x.packet;
            assert(strcmp(p.schema,'heatdrive_ecc_shared_clock_trace_columns_v1') && ...
                ~p.time_interpolation_performed && ~p.state_values_modified && p.not_an_OP_or_restart_state);
            bank.(g{1})=p;
        end
        for j=1:size(table,1)
            [field,g,path,name,keep]=deal(table{j,:});
            [time,data]=channel(bank.(g),path,name);
            assert(numel(time)==numel(expected) && all(isfinite(time)) && all(diff(time)>0) && all(isfinite(data),'all'));
            drift=max(abs(time-expected));assert(drift<=16*eps(expected(end)));max_roundoff=max(max_roundoff,drift);
            data=data(:,keep);rows=1+(first:last)-bounds(1);
            if i>1
                assert(isequal(typecast(physical.(field)(rows(1),:),'uint64'),typecast(data(1,:),'uint64')), ...
                    'A measured stored endpoint differs from the next entry.');
                rows=rows(2:end);data=data(2:end,:);
            end
            physical.(field)(rows,:)=data;
        end
    end
    physical.time_s=(0:100000)'*.001;
    physical.cycle_index=HeatDriveECC_CycleStageFromTime(physical.time_s,options);
    stats=Evaluate_HeatDriveECC_Periodicity(physical,options);
    result=struct('schema','ecc_se_native_original_thermal_recheck_v1','index_sha256',digest, ...
        'absolute_ticks',bounds,'sample_count',numel(physical.time_s),'maximum_native_clock_roundoff_s',max_roundoff, ...
        'original_evaluator_sha256',file_hash(which('Evaluate_HeatDriveECC_Periodicity')), ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'joined_values_not_interpolated_or_edited',true,'original_evaluator_interpolation_retained',true, ...
        'source_state_loaded',false,'simulation_executed',false,'original_statistics',stats, ...
        'production_recovery_allowed',false,'table4_eligible',false);
    f=fopen(output,'w','n','UTF-8');assert(f>=0);cl=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(result,'PrettyPrint',true));clear cl
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('file',output,'sha256',file_hash(output), ...
        'periodic_steady_state',stats.periodic_steady_state)));
end

function [time,data]=channel(packet,path,name)
    hit=packet.rows(cellfun(@(r)strcmp(r.block_path,path) && strcmp(r.state_name,name),packet.rows));
    assert(isscalar(hit),'Missing unique measured channel %s/%s',path,name);
    r=hit{1};g=packet.time_grids{r.grid_index};time=g.time_s(:);data=r.values;
    assert(g.grid_index==r.grid_index && size(data,1)==numel(time) && size(data,2)==r.channel_count);
end

function hex=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);cl=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    hex=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
