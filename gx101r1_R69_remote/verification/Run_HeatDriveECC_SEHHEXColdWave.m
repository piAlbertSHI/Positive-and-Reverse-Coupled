function result=Run_HeatDriveECC_SEHHEXColdWave(model,repo,job,folder,spec,inventory,tl,thermal,numerics)
% Solve the shared HHEX waveform without an algebraic loop or state edits.
    fixture=read_verified(job.fixture_execution_path,job.fixture_execution_sha256);
    facts=read_verified(job.fixture_contract_path,fixture.contract_sha256);
    cut=read_verified(fullfile(repo,job.interface_relative_path),facts.source_interface.sha256);
    assert(fixture.admitted_two_island_waveform_fixture && ~fixture.OP_saved && ...
        strcmp(facts.source_model.sha256,inventory.model_sha256) && cut.observed_conserving_cut.sides_separate && ...
        facts.capacity_J_K==cut.C27_shared_bus.shared_capacity_J_K);
    assert(strcmp(version('-release'),'2025b') && strcmp(numerics.after.LocalSolverChoice,'NE_BACKWARD_EULER_ADVANCER'));
    t=(job.cold_window_ticks(1):job.cold_window_ticks(2))'*.001;
    fprintf('HHEX_SETUP_BEGIN verified interface and native cold inputs\n');
    [hhex,boundary]=split_hhex(model,cut,thermal,numerics.solver_path);
    [point,inventory,T0]=move_initial_target(inventory,cut.compiled_stock.block_path);
    fprintf('HHEX_SETUP_COMPLETE two island boundary and original cold inventory\n');
    assignin('base','cold_public_targets',point);
    C=facts.capacity_J_K;G=sum(facts.conductance_W_K);tv=repmat(T0,numel(t),1);dt=diff(t);
    set_param(model,'SaveFinalState','off','SaveOperatingPoint','off');
    result=struct('topology_change',boundary,'single_external_storage_J_K',C,'cold_T0_K',T0, ...
        'modified_public_target_count',1,'remaining_original_public_targets',numel(inventory.retained_public_targets), ...
        'provenance_fixture_sha256',job.fixture_execution_sha256,'last_trial_completed',false, ...
        'converged_and_retained',false,'used_native_periodic_or_cold_OP',false,'full_cycle_executed',false, ...
        'outer_eligible',false,'trials',{{}},'failure','');
    for k=1:job.max_trials
        arm=fullfile(folder,sprintf('trial_%d',k));mkdir(arm);
        r=struct('trial',k,'clock_s',[t(1) t(end)],'source_waveform_span_K',max(tv)-min(tv), ...
            'complete',false,'energy_converged',false,'failure','');
        try
            HeatDriveECC_ObserverContext('register',model,fullfile(arm,'solver_time.json'));
            observer=onCleanup(@() HeatDriveECC_ObserverContext('clear',model));
            i=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on','StopTime','0.2');
            i=i.setVariable('cold_public_targets',point).setVariable('HHEX_trial_temperature',timeseries(tv,t));
            fprintf('SCIENTIFIC_SEGMENT_START HHEX native cold trial %d\n',k);
            a=tic;out=sim(i);r.sim_wall_s=toc(a);meta=out.SimulationMetadata;
            r.stop_event=meta.ExecutionInfo.StopEvent;r.sim_error_message=out.ErrorMessage;
            timing=meta.TimingInfo;r.execution_s=timing.ExecutionElapsedWallTime;r.initialization_s=timing.InitializationElapsedWallTime;
            assert(strcmp(r.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage),'%s',out.ErrorMessage);
            r.complete=true;
            [T,Q,src]=bus_readback(out.simlog,hhex,t);
            r.max_two_side_power_residual_W=max(abs([Q(:,1),sum(Q(:,2:3),2)]-src),[],'all');
            r.max_temperature_application_error_K=max(abs(T-tv),[],'all');
            delta=C*diff(T(:,2))+dt.*sum(Q(2:end,:),2);
            r.BE_closure_J=sum(delta);r.BE_max_step_error_J=max(abs(delta));
            trace=fullfile(arm,'interface_trace.mat');save(trace,'t','T','Q','src','delta','tv','-v7');
            r.interface_trace=struct('path',trace,'sha256',file_hash(trace));
            v=facts.software_fidelity;
            r.energy_converged=r.max_two_side_power_residual_W<=1e-8 && r.max_temperature_application_error_K<=v.temperature_K && ...
                abs(r.BE_closure_J)<=v.closure_J && r.BE_max_step_error_J<=v.closure_J;
            next=tv;drive=G*tv-sum(Q,2);
            for j=2:numel(next),next(j)=(C*next(j-1)+dt(j-1)*drive(j))/(C+dt(j-1)*G);end
            r.max_next_interface_correction_K=max(abs(next-tv));
            if r.energy_converged
                [result.packets,result.original_source_boundary,result.capture_errors]= ...
                    Capture_HeatDriveECC_SECyclePackets(out,model,spec,inventory,tl,thermal,arm);
                assert(isempty(result.capture_errors) && numel(fieldnames(result.packets))==4);
                result.converged_and_retained=true;
            end
            clear out observer
            tv=next;
        catch ex
            clear observer
            r.failure=getReport(ex,'extended','hyperlinks','off');result.failure=r.failure;
        end
        result.trials{end+1}=r; %#ok<AGROW>
        result.last_trial_completed=r.complete;
        if ~isempty(r.failure) || result.converged_and_retained,return;end
    end
    result.failure='The registered three-trial native HHEX waveform limit was reached without the unchanged closure limits.';
end

function [parent,r]=split_hhex(model,proof,thermal,solver)
    root=proof.compiled_stock.block_path;parent=get_param(root,'Parent');
    side=[parent '/HotSinkSMAFluidLink'];key=[side ':A'];
    assert(strcmp(proof.observed_conserving_cut.detached_interface,key));
    a=[{key};proof.observed_conserving_cut.detached_interface_wire_ports(:)];
    handles=cellfun(@(n)current_handle(thermal,n),a);
    anchor=root_line(get_param(handles(1),'Line'));
    [points,seen]=wire_points(anchor);
    assert(isequal(sort(points),sort(handles(:))),'The actual HHEX wire net differs from the proof.');
    blocks={side,[parent '/HotSinkFluidLink'],[parent '/HotSinkAmbientLink'],[parent '/HotSinkTempSensor']};
    assert(strcmp(get_param(root,'SourceFile'),'foundation.thermal.elements.mass'));
    % Physical line APIs can return peers and the queried handle itself, not a tree.
    for step=1:numel(seen)
        lines=arrayfun(@(h)get_param(h,'Line'),handles);
        live=find(lines>0,1);if isempty(live),break;end
        remaining=root_line(lines(live));endpoints=wire_points(remaining);
        assert(~isempty(endpoints) && all(ismember(endpoints,handles)));
        delete_line(remaining);
    end
    assert(all(arrayfun(@(h)get_param(h,'Line'),handles)<0),'The registered HHEX net was not fully isolated.');
    delete_block(root);
    for k=1:numel(blocks),assert(get_param(current_handle(thermal,[blocks{k} ':A']),'Line')<0);end
    add_block('simulink/Sources/From Workspace',[parent '/HHEXTrial'], ...
        'VariableName','HHEX_trial_temperature','Interpolate','off','SampleTime','.001','OutputAfterFinalValue','Holding final value');
    src1=make_source(parent,'HHEX_SMA_wave');src2=make_source(parent,'HHEX_SE_wave');
    simscape.addConnection(src1,'B',blocks{1},'A','autorouting','off');
    for k=2:4,simscape.addConnection(src2,'B',blocks{k},'A','autorouting','off');end
    new_solver=[parent '/HHEX_SMA_Solver'];add_block(solver,new_solver);
    simscape.addConnection(src1,'B',new_solver,only_port(new_solver),'autorouting','off');
    required={'UseLocalSolver','LocalSolverChoice','LocalSolverSampleTime','DoFixedCost', ...
        'ConsistencyTolSource','ConsistencyAbsTol','ConsistencyRelTol','ResidualTolerance'};
    for k=1:numel(required),assert(isequal(get_param(solver,required{k}),get_param(new_solver,required{k})));end
    assert(strcmp(bdroot(parent),model));
    r=struct('removed_stock',root,'kept_original_thermal_links',{blocks(1:3)}, ...
        'original_net_port_count',numel(points),'original_net_distinct_segments',numel(seen), ...
        'two_native_solvers_requested',true,'SMA_solver',new_solver,'SE_solver',solver, ...
        'two_same_wave_T_sources',{{src1,src2}},'ambient_block_preserved',true,'model_file_saved',false);
end

function src=make_source(parent,tag)
    src=[parent '/' tag];ref=[src '_Ref'];converter=[src '_PS'];
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source',src);
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference',ref);
    add_block('nesl_utility/Simulink-PS Converter',converter,'Unit','K','FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(parent,'HHEXTrial/1',[tag '_PS/1']);
    simscape.addConnection(converter,only_port(converter),src,'S','autorouting','off');
    simscape.addConnection(src,'A',ref,only_port(ref),'autorouting','off');
end

function [op,i,T]=move_initial_target(i,path)
    all=i.retained_public_targets;remove=strcmp({all.block_path},path);
    assert(sum(remove)==1 && strcmp(all(remove).state_name,'T') && strcmp(all(remove).unit,'K'));
    T=all(remove).value;i.retained_public_targets=all(~remove);
    c=i.control_volumes;b=strcmp({c.storage_blocks.block_path},path);
    m=strcmp(c.storage_paths,path);type=strcmp(c.type_names,'Thermal Mass');
    assert(sum(b)==1 && sum(m)==1 && sum(type)==1);
    c.storage_blocks=c.storage_blocks(~b);c.storage_paths=c.storage_paths(~m);
    c.type_counts(type)=c.type_counts(type)-1;i.control_volumes=c;
    op=simscape.op.OperatingPoint;
    for q=i.retained_public_targets(:).',op=set(op,q.path,simscape.op.Target(q.value,q.unit,q.priority));end
    assert(~hasPrivateData(op));
end

function [T,Q,S]=bus_readback(log,parent,t)
    drive={ [parent '/HHEX_SMA_wave'],[parent '/HHEX_SE_wave'] };
    T=[series(log,drive{1},'T','K',t),series(log,drive{2},'T','K',t)];
    S=-[series(log,drive{1},'Q','W',t),series(log,drive{2},'Q','W',t)];
    Q=[series(log,[parent '/SMAHotPipe'],'Q_H','W',t),series(log,[parent '/HotPipe'],'Q_H','W',t), ...
        series(log,[parent '/AmbientTempSource'],'Q','W',t)];
end

function v=series(log,path,name,target,t)
    node=simscape.logging.findNode(log,path);assert(~isempty(node),'Missing actual native path: %s',path);
    [ts,v,unit]=Read_HeatDriveECC_NativeSeries(node.child(name));
    assert(isequal(size(v),size(t)) && numel(ts)==numel(t) && max(abs(ts(:)-t))<=16*eps(.2));
    if strcmp(unit,target),return;end
    if strcmp(target,'W') && strcmp(unit,'kW'),v=v*1000;return;end
    assert(strcmp(target,'W') && strcmp(unit,'kg*m^2/s^3'),'Observed unit is not the required %s.',target);
end

function h=current_handle(topology,key)
    v=topology.vertices;n=find(strcmp({v.key},key));assert(isscalar(n));row=v(n);
    p=get_param(row.block_path,'PortHandles');h=p.(row.side)(row.index);
end

function r=root_line(line)
    r=line;assert(r>0);
    seen=[];
    while true
        assert(numel(seen)<16 && ~ismember(r,seen),'Unexpected physical line parent cycle.');
        seen(end+1)=r; %#ok<AGROW>
        p=get_param(r,'LineParent');if p<=0,return;end
        r=p;
    end
end

function [h,seen]=wire_points(line)
    pending=line;h=[];seen=[];
    while ~isempty(pending)
        a=pending(end);pending(end)=[];
        if ismember(a,seen),continue;end
        assert(numel(seen)<16,'Unexpectedly large physical adjacency for this registered HHEX net.');
        seen(end+1)=a; %#ok<AGROW>
        v=[get_param(a,'SrcPortHandle');reshape(get_param(a,'DstPortHandle'),[],1)];
        h=union(h,v(v>0));children=get_param(a,'LineChildren');children=children(children>0);
        pending=[pending(:);children(:)]; %#ok<AGROW>
    end
    h=h(:);
end

function name=only_port(block)
    q=simscape.connectionPortProperties(block);assert(isscalar(q));name=q.Name;
end

function r=read_verified(path,digest)
    assert(strcmp(file_hash(path),digest),'Changed input: %s',path);r=jsondecode(fileread(path));
end

function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);c=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
