function record=Verify_HeatDriveECC_SharedWindowPublicStatistics(root,python_review,output)
% Evaluate the original MATLAB predicates on the same measured packet join.
    assert(~isfile(output));
    collection=jsondecode(fileread(fullfile(root,'collection_result.json')));
    expected=jsondecode(fileread(python_review));
    configured=load(collection.context_path,'options');options=configured.options;
    options.cycle_count=10;options.schedule.total_time_s=100;
    names={'SMA_Tx21_internal','SE_Tx21_internal','SHEX_hot_sink_temp_out', ...
        'hot_sink_temp_out','cold_sink_temp_out','ECC_constitutive21_output'};
    joined=cell(1,6);time=[];
    packets=collection.completed_packets;
    for k=1:numel(packets)
        if iscell(packets),receipt=packets{k};else,receipt=packets(k);end
        manifest=jsondecode(fileread(receipt.manifest_path));
        assert(strcmp(file_hash(manifest.observation_path),manifest.observation_sha256));
        saved=load(manifest.observation_path,'workspace_packet');packet=saved.workspace_packet;
        clock=(receipt.window_s(1)*1000:receipt.window_s(2)*1000).'*0.001;
        for n=1:numel(names)
            selected=[];
            for j=1:numel(packet.rows)
                row=packet.rows{j};
                if strcmp(row.state_name,names{n}),selected=row;break;end
            end
            assert(~isempty(selected));grid=packet.time_grids{selected.grid_index};
            [original,indices]=unique(grid.time_s(:),'last');
            tolerance=max(2e-14,8*eps(max(abs(clock),1)));
            [~,~,bin]=histcounts(clock+tolerance,[original;Inf]);
            assert(all(bin>0));ix=indices(bin);
            assert(all(abs(grid.time_s(ix)-clock)<=tolerance));
            values=selected.values(ix,:);
            if n==6,values=values(:,43:84);end
            if k>1
                assert(isequaln(joined{n}(end,:),values(1,:)));
                values=values(2:end,:);
            end
            joined{n}=[joined{n};values]; %#ok<AGROW>
        end
        if k>1,clock=clock(2:end);end
        time=[time;clock]; %#ok<AGROW>
    end
    assert(numel(time)==100001);
    fields={'SMA_T_21_K','SE_T_21_K','SHEX_T_K','HHEX_T_K','CHEX_T_K'};
    for n=1:5,physical.(fields{n})=joined{n};end
    physical.xM_SMA_21=joined{6}(:,1:21);physical.xM_SE_21=joined{6}(:,22:42);
    physical.time_s=time-1400;
    physical.cycle_index=HeatDriveECC_CycleStageFromTime(physical.time_s,options);
    statistics=Evaluate_HeatDriveECC_Periodicity(physical,options);
    python=expected.public_temperature_phase_periodicity.statistics;
    names=fieldnames(python);maximum=0;comparison=struct();
    for n=1:numel(names)
        actual=statistics.(names{n});reference=python.(names{n});
        difference=abs(double(actual)-double(reference));
        comparison.(names{n})=struct('MATLAB_value',actual, ...
            'Python_value',reference,'absolute_difference',difference);
        maximum=max(maximum,difference);
    end
    decision_equal=statistics.periodic_steady_state==python.periodic_steady_state;
    record=struct('schema','heatdrive_ecc_shared_public_statistics_equivalence_v1', ...
        'original_MATLAB_statistics',statistics,'Python_decision_matches_original_MATLAB',decision_equal, ...
        'per_field_arithmetic_comparison',comparison,'bitwise_statistic_equivalence_claimed',false, ...
        'maximum_statistic_difference',maximum,'physical_tolerances_changed',false, ...
        'absolute_window_s',[1400 1500],'time_shift_for_analysis_only_s',1400, ...
        'common_actual_samples',numel(time),'simulation_executed',false, ...
        'operating_point_loaded',false,'production_recovery_allowed',false, ...
        'review_sha256',file_hash(python_review), ...
        'MATLAB_evaluator_sha256',file_hash(which('Evaluate_HeatDriveECC_Periodicity')));
    f=fopen(output,'w','n','UTF-8');assert(f>=0);cleanup=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(record,'PrettyPrint',true));disp(jsonencode(record));
    assert(decision_equal,'Independent MATLAB public-periodic decision differs.');
end

function h=file_hash(path)
    d=java.security.MessageDigest.getInstance('SHA-256');f=fopen(path,'rb');assert(f>=0);
    c=onCleanup(@() fclose(f));while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
