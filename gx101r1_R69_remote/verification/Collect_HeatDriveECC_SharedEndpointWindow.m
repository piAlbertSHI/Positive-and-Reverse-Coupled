function result=Collect_HeatDriveECC_SharedEndpointWindow(repo,folder,input,point,model,contract,boundary,base,source_path,source_sha)
% Keep the restored full state and bounded logging epoch; collect five real
% two-cycle packets without changing any equation or retaining old checkpoints.
    assert(point.snapshotTime==1400 && base.command_horizon_contract.new_horizon_s==1600);
    prerequisite=fullfile(repo,'outputs_storage_audit','shared_endpoint_OP_C140_20261117_subset.json');
    passed=jsondecode(fileread(prerequisite));
    assert(passed.diagnostic_continuation_subset_pass && all(structfun(@logical,passed.checks)) && ...
        isequal(passed.window_s(:).',[1380 1400]) && ~passed.production_recovery_allowed);
    result=struct('schema','heatdrive_ecc_shared_ten_cycle_collection_v1', ...
        'execution_complete',false,'window_s',[1400 1500],'completed_packets',{{}}, ...
        'source_OP_sha256',source_sha,'source_OP_path',source_path, ...
        'prerequisite_subset_review_sha256',file_hash(prerequisite), ...
        'production_recovery_allowed',false,'source_OP_edited',false, ...
        'periodic_steady_state',false,'outer_solve_eligible',false, ...
        'command_horizon_s',1600,'logging_epoch_changed',false);
    options=evalin('base','EIGHTH_ROUND_OPTIONS'); %#ok<NASGU>
    context=fullfile(folder,'window_context.mat');
    save(context,'contract','options','boundary','-v7');
    context_sha=file_hash(context);
    current=point;initial=point.loggedStates;
    % The strict short restore is a probe, never the state used for the run.
    probe=sim(input.setModelParameter('StopTime','1400.1').setInitialState(point));
    assert(isempty(probe.ErrorMessage),'Strict C140 restore failed: %s',probe.ErrorMessage);
    write_json(fullfile(folder,'strict_restore_probe.json'),struct( ...
        'execution_complete',true,'stop_s',double(probe.tout(end)), ...
        'source_OP_sha256',source_sha,'source_state_edited',false, ...
        'probe_state_propagated',false,'checksum_policy','error/error'));
    clear probe
    wall=tic;
    latest=fullfile(folder,'latest_complete_operating_point.mat');
    for k=1:5
        start=1400+(k-1)*20;stop=start+20;
        packet=fullfile(folder,sprintf('packet_C%03d_C%03d',start/10+1,stop/10));mkdir(packet);
        assert(current.snapshotTime==start);
        HeatDriveECC_ObserverContext('register',model,fullfile(packet,'solver_time.json'));
        output=sim(input.setModelParameter('StopTime',num2str(stop,17)).setInitialState(current));
        assert(isempty(output.ErrorMessage),'Packet failed: %s',output.ErrorMessage);
        diagnostic_operating_point=output.interface_final_op;production_recovery_allowed=false; %#ok<NASGU>
        assert(diagnostic_operating_point.snapshotTime==stop);
        pending=fullfile(packet,'unreviewed_complete_operating_point.mat');
        save(pending,'diagnostic_operating_point','production_recovery_allowed','-v7.3');
        observations=fullfile(packet,'observations.mat');
        capture=Capture_HeatDriveECC_WindowInterfaceTrace(output,model,contract,observations,[start stop]);
        execution=struct('execution_complete',true,'production_recovery_allowed',false, ...
            'source_OP_edited',false,'state_projection_or_reset_used',false, ...
            'checksum_policy','error/error','context_sha256',context_sha, ...
            'observation_sha256',file_hash(observations),'context_path',context, ...
            'observation_path',observations,'actual_tout_last_s',double(output.tout(end)), ...
            'fixed_command_horizon_s',1600,'command_horizon_contract',base.command_horizon_contract, ...
            'window_s',[start stop],'capture',capture,'pending_OP_sha256',file_hash(pending));
        manifest=fullfile(packet,'execution.json');write_json(manifest,execution);
        gate=fullfile(packet,'packet_review.json');
        program=fullfile(repo,'verification','Review_HeatDriveECC_SharedWindowPacket.py');
        command=sprintf('python "%s" --context "%s" --observation "%s" --execution "%s" --start %.0f --stop %.0f --output "%s"', ...
            program,context,observations,manifest,start,stop,gate);
        [status,message]=system(command);assert(status==0,'Packet diagnostic gate failed: %s',message);
        review=jsondecode(fileread(gate));
        assert(review.diagnostic_continuation_subset_pass && all(structfun(@logical,review.checks)));
        retired_sha='';retired_bytes=0;
        if isfile(latest)
            retired_sha=file_hash(latest);entry=dir(latest);retired_bytes=entry.bytes;
        end
        % Replace only this run's previous accepted full OP, after its successor
        % has passed review. The original C140 and every evidence packet stay.
        [ok,message]=movefile(pending,latest,'f');assert(ok,message);
        loaded=load(latest,'diagnostic_operating_point','production_recovery_allowed');
        assert(~loaded.production_recovery_allowed && ...
            isequaln(loaded.diagnostic_operating_point.loggedStates,diagnostic_operating_point.loggedStates));
        current=loaded.diagnostic_operating_point;
        receipt=struct('window_s',[start stop],'manifest_path',manifest, ...
            'manifest_sha256',file_hash(manifest),'review_path',gate,'review_sha256',file_hash(gate), ...
            'accepted_OP_sha256',file_hash(latest),'retired_intermediate_OP_sha256',retired_sha, ...
            'retired_intermediate_OP_bytes',retired_bytes, ...
            'retirement_reason','Newer same-epoch complete OP passed diagnostic subset; original source retained');
        write_json(fullfile(packet,'checkpoint_retirement_receipt.json'),receipt);
        result.completed_packets{end+1}=receipt;
        write_json(fullfile(folder,sprintf('collection_progress_%d.json',k)),result);
        clear output loaded diagnostic_operating_point
    end
    assert(isequaln(initial,point.loggedStates) && strcmp(file_hash(source_path),source_sha));
    result.execution_complete=true;result.wall_seconds=toc(wall);
    result.latest_OP_path=latest;result.latest_OP_sha256=file_hash(latest);
    result.latest_snapshot_s=current.snapshotTime;result.context_path=context;
    result.context_sha256=context_sha;result.single_active_checkpoint_retained=true;
    result.reader_source_sha256=file_hash([mfilename('fullpath') '.m']);
    write_json(fullfile(folder,'collection_result.json'),result);
end

function write_json(path,value)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);
    cleanup=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function result=file_hash(path)
    digest=java.security.MessageDigest.getInstance('SHA-256');f=fopen(path,'rb');assert(f>=0);
    cleanup=onCleanup(@() fclose(f));
    while ~feof(f),digest.update(fread(f,1048576,'*uint8'));end
    result=upper(reshape(dec2hex(typecast(digest.digest(),'uint8'),2).',1,[]));
end
