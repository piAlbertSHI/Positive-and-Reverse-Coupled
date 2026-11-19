function result=Run_HeatDriveECC_SEHHEXColdWave(model,repo,job,folder,spec,inventory,tl,thermal,numerics)
% Solve the shared HHEX waveform without an algebraic loop or state edits.
    fixture=read_verified(job.fixture_execution_path,job.fixture_execution_sha256);
    facts=read_verified(job.fixture_contract_path,fixture.contract_sha256);
    cut=read_verified(fullfile(repo,job.interface_relative_path),facts.source_interface.sha256);
    assert(fixture.admitted_two_island_waveform_fixture && ~fixture.OP_saved && ...
        strcmp(facts.source_model.sha256,inventory.model_sha256) && cut.observed_conserving_cut.sides_separate && ...
        facts.capacity_J_K==cut.C27_shared_bus.shared_capacity_J_K);
    assert(strcmp(version('-release'),'2025b') && strcmp(numerics.after.LocalSolverChoice,'NE_BACKWARD_EULER_ADVANCER'));
    t=(job.cold_window_ticks(1):job.cold_window_ticks(2))'*job.step_s;
    full_cycle=strcmp(job.schema,'ecc_se_hhex_wave_c1_registration_v1');
    fprintf('HHEX_SETUP_BEGIN verified interface and native cold inputs\n');
    [hhex,boundary]=split_hhex(model,cut,thermal,numerics.solver_path);
    [point,inventory,T0]=move_initial_target(inventory,cut.compiled_stock.block_path);
    fprintf('HHEX_SETUP_COMPLETE two island boundary and original cold inventory\n');
    assignin('base','cold_public_targets',point);
    C=facts.capacity_J_K;G=sum(facts.conductance_W_K);tv=repmat(T0,numel(t),1);dt=diff(t);
    init=struct('type','original_constant_cold_target','imposed_physical_parameters_changed',false);
    if strcmp(job.schema,'ecc_se_hhex_wave_cold_ambient_corrector_v1')
        [tv,G,init]=corrected_trial(job,inventory,facts,t,T0);
    elseif full_cycle
        [tv,G,init]=native_trace_guess(job,repo,inventory,facts,cut.compiled_stock.block_path,t,T0);
    end
    set_param(model,'SaveFinalState','off','SaveOperatingPoint','off');
    result=struct('topology_change',boundary,'single_external_storage_J_K',C,'cold_T0_K',T0, ...
        'numerical_preconditioner_W_K',G,'waveform_initialization',init, ...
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
            i=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on','StopTime',sprintf('%.17g',t(end)));
            i=i.setVariable('cold_public_targets',point).setVariable('HHEX_trial_temperature',timeseries(tv,t));
            fprintf('SCIENTIFIC_SEGMENT_START HHEX native cold trial %d\n',k);
            a=tic;out=sim(i);r.sim_wall_s=toc(a);meta=out.SimulationMetadata;
            r.stop_event=meta.ExecutionInfo.StopEvent;r.sim_error_message=out.ErrorMessage;
            timing=meta.TimingInfo;r.execution_s=timing.ExecutionElapsedWallTime;r.initialization_s=timing.InitializationElapsedWallTime;
            assert(strcmp(r.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage),'%s',out.ErrorMessage);
            r.complete=true;
            result.full_cycle_executed=full_cycle;
            [T,Q,src]=bus_readback(out.simlog,hhex,t);
            r.max_two_side_power_residual_W=max(abs([Q(:,1),sum(Q(:,2:3),2)]-src),[],'all');
            r.max_temperature_application_error_K=max(abs(T-tv),[],'all');
            delta=C*diff(T(:,2))+dt.*sum(Q(2:end,:),2);
            r.BE_closure_J=sum(delta);r.BE_max_step_error_J=max(abs(delta));
            r.BE_max_prefix_error_J=max(abs(cumsum(delta)));
            if full_cycle
                edges=[0;job.phase_end_ticks(:)];
                r.BE_phase_residual_J=arrayfun(@(k)sum(delta(edges(k)+1:edges(k+1))),1:numel(edges)-1);
            end
            trace=fullfile(arm,'interface_trace.mat');save(trace,'t','T','Q','src','delta','tv','-v7');
            r.interface_trace=struct('path',trace,'sha256',file_hash(trace));
            v=facts.software_fidelity;
            r.energy_converged=r.max_two_side_power_residual_W<=1e-8 && r.max_temperature_application_error_K<=v.temperature_K && ...
                abs(r.BE_closure_J)<=v.closure_J && r.BE_max_step_error_J<=v.closure_J;
            next=correct_wave(tv,Q,C,G,dt);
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
    result.failure='The registered native HHEX waveform limit was reached without the unchanged closure limits.';
end

function [tv,G,record]=native_trace_guess(job,repo,inventory,facts,path,t,T0)
    prior=read_verified(fullfile(repo,job.short_review_relative_path),job.short_review_sha256);
    assert(strcmp(prior.schema,'ecc_se_hhex_cold_wave_readback_v1') && ...
        prior.short_scope_subchecks_pass && ~prior.full_cycle_gates_evaluated);
    % This one scalar trace is a numerical trial, never an initial state or an output substitute.
    witness=inventory.packets.storage;
    assert(strcmp(file_hash(witness.path),witness.sha256));
    x=load(witness.path,'packet');packet=x.packet;
    assert(strcmp(packet.schema,'heatdrive_ecc_shared_clock_trace_columns_v1') && ...
        ~packet.time_interpolation_performed && ~packet.state_values_modified && packet.not_an_OP_or_restart_state);
    rows=[packet.rows{:}];
    row=rows(strcmp({rows.block_path},path) & strcmp({rows.state_name},'T'));
    assert(isscalar(row) && strcmp(row.unit,'K') && row.channel_count==1);
    clock=packet.time_grids{row.grid_index};
    assert(clock.grid_index==row.grid_index && clock.time_s(1)==0 && numel(clock.time_s)>=numel(t));
    n=(1:numel(t)).';assert(max(abs(clock.time_s(n)-t))<=16*eps(t(end)));
    tv=row.values(n);
    assert(all(isfinite(tv)) && tv(1)==T0);
    G=facts.conductance_W_K(3);
    record=struct('type','frozen_native_first_C1_HHEX_temperature_guess_only', ...
        'reference_observation',witness,'temperature_path',path,'reference_clock_s',[t(1) t(end)], ...
        'loaded_operating_point',false,'imposed_physical_parameters_changed',false);
end

function [wave,G,record]=corrected_trial(job,inventory,facts,t,T0)
    prior=read_verified(job.prior_execution_path,job.prior_execution_sha256);
    assert(strcmp(prior.schema,'ecc_se_hhex_wave_cold_execution_v1') && ...
        strcmp(prior.registration_sha256,job.prior_registration_sha256) && strcmp(prior.model_sha256,inventory.model_sha256) && ...
        isequal(prior.window_s(:).',[0 .2]) && ~prior.used_complete_operating_point && ~prior.collection_complete);
    z=prior.hhex_wave;assert(z.last_trial_completed && ~z.converged_and_retained && z.cold_T0_K==T0 && ...
        z.single_external_storage_J_K==facts.capacity_J_K && numel(z.trials)==3);
    if iscell(z.trials),q=z.trials{end};else,q=z.trials(end);end
    assert(q.trial==3 && q.complete && ~q.energy_converged && strcmp(file_hash(q.interface_trace.path),q.interface_trace.sha256));
    x=load(q.interface_trace.path,'t','tv','Q');
    assert(isequal(t,x.t) && x.tv(1)==T0 && isequal(size(x.Q),[numel(t) 3]));
    G=facts.conductance_W_K(3);
    wave=correct_wave(x.tv,x.Q,facts.capacity_J_K,G,diff(t));
    record=struct('type','ambient_derivative_residual_correction_only','prior_observation',q.interface_trace, ...
        'maximum_correction_K',max(abs(wave-x.tv)),'loaded_only_time_temperature_heat_columns',true, ...
        'loaded_operating_point',false,'imposed_physical_parameters_changed',false);
end

function next=correct_wave(tv,Q,C,G,dt)
    next=tv;q=sum(Q,2);
    for j=2:numel(next)
        next(j)=next(j-1)+dt(j-1)*(G*(tv(j)-next(j-1))-q(j))/(C+dt(j-1)*G);
    end
end

function [parent,r]=split_hhex(model,proof,thermal,solver)
    root=proof.compiled_stock.block_path;parent=get_param(root,'Parent');
    side=[parent '/HotSinkSMAFluidLink'];key=[side ':A'];
    assert(strcmp(proof.observed_conserving_cut.detached_interface,key));
    a=[{key};proof.observed_conserving_cut.detached_interface_wire_ports(:)];
    ids=cellfun(@(n)vertex_index(thermal,n),a);v=thermal.vertices(ids);
    handles=arrayfun(@current_handle,v);handles=handles(:);
    for k=1:numel(ids)
        witness=thermal.port_connectivity(ids(k));
        [found,local]=ismember(witness.destination_indices(:),ids);
        assert(all(found) && isequal(sort(physical_peers(v(k))),sort(handles(local))), ...
            'Live typed HHEX connectivity differs from its frozen counterpart.');
    end
    blocks={side,[parent '/HotSinkFluidLink'],[parent '/HotSinkAmbientLink'],[parent '/HotSinkTempSensor']};
    assert(strcmp(get_param(root,'SourceFile'),'foundation.thermal.elements.mass'));
    % Re-query live endpoints: deleting an undirected segment invalidates old handles.
    line_count=0;
    for step=1:numel(handles)
        lines=arrayfun(@(h)get_param(h,'Line'),handles);
        live=find(lines>0,1);if isempty(live),break;end
        assert(all(ismember(physical_peers(v(live)),handles)));
        delete_line(root_line(lines(live)));line_count=line_count+1;
    end
    assert(all(arrayfun(@(h)get_param(h,'Line'),handles)<0),'The registered HHEX net was not fully isolated.');
    delete_block(root);
    for k=1:numel(blocks),assert(isempty(physical_peers(thermal.vertices(vertex_index(thermal,[blocks{k} ':A'])))));end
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
        'original_net_port_count',numel(handles),'original_net_deleted_line_objects',line_count, ...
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
    c=i.control_volumes;blocks=c.storage_blocks;
    if isstruct(blocks),blocks=num2cell(blocks);end
    b=cellfun(@(r)strcmp(r.block_path,path),blocks);
    m=strcmp(c.storage_paths,path);type=strcmp(c.type_names,'Thermal Mass');
    assert(sum(b)==1 && sum(m)==1 && sum(type)==1);
    c.storage_blocks=blocks(~b);c.storage_paths=c.storage_paths(~m);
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
    assert(isequal(size(v),size(t)) && numel(ts)==numel(t) && max(abs(ts(:)-t))<=16*eps(t(end)));
    if strcmp(unit,target),return;end
    if strcmp(target,'W') && strcmp(unit,'kW'),v=v*1000;return;end
    assert(strcmp(target,'W') && strcmp(unit,'kg*m^2/s^3'),'Observed unit is not the required %s.',target);
end

function n=vertex_index(topology,key)
    n=find(strcmp({topology.vertices.key},key));assert(isscalar(n));
end

function h=current_handle(row)
    p=get_param(row.block_path,'PortHandles');h=p.(row.side)(row.index);
end

function h=physical_peers(row)
    p=get_param(row.block_path,'PortConnectivity');p=p(strcmp({p.Type},[row.side num2str(row.index)]));
    assert(isscalar(p));h=p.DstPort(:);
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
