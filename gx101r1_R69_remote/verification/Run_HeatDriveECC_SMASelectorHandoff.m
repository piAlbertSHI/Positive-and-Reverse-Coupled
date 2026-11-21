function r=Run_HeatDriveECC_SMASelectorHandoff(repo,input,sha)
% Close the actual SMA liquid circuit without an external pressure reservoir.
    assert(strcmp(file_hash(input),sha) && strcmp(version('-release'),'2025b'));
    b=jsondecode(fileread(input));root=fileparts(input);cd(root);addpath(fullfile(repo,'verification'));
    [status,git]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    r=struct('schema','ecc_sma_selector_handoff_execution_v1','inputs_sha256',sha, ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'producer_commit',strtrim(git), ...
        'pid',feature('getpid'),'sim_calls',0,'models',{{}},'packets',{{}},'failure','', ...
        'complete',false,'source_model_integrated',false,'used_operating_point',false);
    try
        for x=[b.source_model; b.tape; b.installed(:)].'
            assert(strcmp(file_hash(x.path),x.sha256));
        end
        d=load(b.tape.path);gen=Simulink.fileGenControl('getConfig');
        guard=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen)); %#ok<NASGU>
        Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
            'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
        build=fullfile(root,'build');mkdir(build);addpath(build);cd(build);
        for x=b.components(:).'
            assert(strcmp(file_hash(x.path),x.sha256));
            pkg=['+' x.package];mkdir(pkg);[~,n,e]=fileparts(x.path);target=fullfile(pkg,[n e]);copyfile(x.path,target);
            assert(strcmp(file_hash(target),x.sha256));ssc_build(x.package);
        end
        cd(root);[~,source]=fileparts(b.source_model.path);assert(~bdIsLoaded(source));load_system(b.source_model.path);
        source_guard=onCleanup(@() close_system(source,0));
        % Only public numeric parameters and the five signed commands enter the bench.
        for n=fieldnames(b.scalars).',assignin('base',n{1},b.scalars.(n{1}));end
        for n={'SMA_L_valve_command','SMA_mdot_target_command','SMA_pressure_bias_command', ...
               'SMA_pressure_feedback_enable_command','SMA_pressure_feedback_reset_command'}
            k=n{1};assignin('base',k,timeseries(d.([k '_y']),d.([k '_t'])));
        end
        load_system('ecc_inventory_lib');stock=find_system('ecc_inventory_lib','SearchDepth',1, ...
            'BlockType','SimscapeBlock','SourceFile','ecc_inventory.conservative_chamber');assert(isscalar(stock));
        roles=b.active_arms;models=cell(size(roles));
        for j=1:numel(roles)
            model=['se21_sma_selector_' roles{j}];models{j}=model;assert(~bdIsLoaded(model));new_system(model);
            assemble(model,roles{j},source,stock{1},b,d);
            set_param(model,'SolverType','Fixed-step','Solver','ode3','StartTime',scalar(b.start_abs_s), ...
                'StopTime',scalar(b.stop_abs_s),'FixedStep',scalar(b.steps_s(1)), ...
                'ReturnWorkspaceOutputs','on','SimscapeLogType','all','SimscapeLogName','simlog', ...
                'SimscapeLogLimitData','off','SimscapeLogToSDI','off','LoadInitialState','off', ...
                'SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
            if ~isempty(b.projection)
                assert(strcmp(roles{j},'split38'));
                r.initialization=match_initial_pipe_stock(model,b,d);
                assert(r.initialization.converged,'The fresh native pipe-energy projection did not converge.');
            end
            path=fullfile(root,[model '.slx']);save_system(model,path);
            graph=fullfile(root,[model '_topology.json']);write_json(graph,Export_HeatDriveECC_TLConnectivity(model));
            r.models{end+1}=struct('arm',roles{j},'name',model,'model',artifact(path),'topology',artifact(graph));
        end
        clear source_guard
        for step=b.steps_s(:).'
            for j=1:numel(roles)
                arm=roles{j};model=models{j};wide=strcmp(arm,'split38');prefix=[model '/'];
                set_param(model,'FixedStep',scalar(step));set_param([prefix 'Solver'],'LocalSolverSampleTime',scalar(step));
                r.sim_calls=r.sim_calls+1;fprintf('SELECTOR_ARM=%s END=%.6f STEP=%.7f\n',arm,b.stop_abs_s,step);
                timer=tic;out=sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on'));duration=toc(timer);
                assert(isempty(out.ErrorMessage) && strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'), ...
                    'Native arm %s step %.7f: %s',arm,step,out.ErrorMessage);
                columns={};tags={};logs=out.get('simlog');
                for row=b.blocks(:).'
                    if strcmp(row.kind,'other'),continue;end
                    names={row.name};
                    if wide && strcmp(row.kind,'common')
                        side=strrep(row.name,'Common','');names=[names {[side 'Hot'],[side 'Cold']}]; %#ok<AGROW>
                    end
                    for name=names
                        keys={'p_I','T_I','Q_H','mdot_A','mdot_B','Phi_A','Phi_B'};primitives={};
                        if strcmp(row.kind,'pipe')
                            keys=[keys {'u_I'}]; %#ok<AGROW>
                        else
                            keys=[keys {'stored_mass','stored_energy'}]; %#ok<AGROW>
                            if strcmp(row.kind,'routed'),primitives={'mass_offset','energy_offset'};
                            else,primitives={'stored_mass','stored_energy'};end
                        end
                        [c,t]=native(logs,[prefix name{1}],name{1},keys,primitives);
                        columns=[columns c];tags=[tags t]; %#ok<AGROW>
                    end
                end
                columns=[columns native(logs,[prefix 'Pump'],'Pump',{'mdot_A','mdot_B','q_A','power','Phi_A','Phi_B'}, {})]; %#ok<AGROW>
                keys={'LoopFlow_kg_s','PressureCommand_MPa','PI_MPa','Enable','Reset','Bias_MPa','Target','ValveCommands','Lag'};
                units={'kg/s','MPa','MPa','1','1','MPa','kg/s','1','kg/s'};
                for k=1:6,keys{end+1}=sprintf('V%dFlow',k);units{end+1}='kg/s';end %#ok<AGROW>
                nets=b.route_nets.(arm);
                for k=1:numel(nets),keys{end+1}=nets(k).key;units{end+1}='Pa';end %#ok<AGROW>
                for k=1:numel(keys)
                    x=out.get(keys{k});v=x.Data;
                    if ~x.IsTimeFirst,v=permute(v,[ndims(v),1:ndims(v)-1]);end
                    columns{end+1}=trace(model,keys{k},units{k},x.Time,v); %#ok<AGROW>
                end
                packet=Pack_HeatDriveECC_TraceColumns(columns); %#ok<NASGU>
                p=fullfile(root,sprintf('%s_%dus.mat',arm,round(step*1e6)));save(p,'packet','-v7');q=artifact(p);
                q.step_s=step;q.arm=arm;q.wall_s=duration;q.columns=numel(columns);q.tags=tags;
                r.packets{end+1}=q;clear logs out packet columns tags
            end
        end
        for j=1:numel(models),close_system(models{j},0);end
        r.complete=true;
    catch error_info
        r.failure=getReport(error_info,'extended','hyperlinks','off');
    end
    output=fullfile(root,'execution.json');write_json(output,r);
    fprintf('FINAL_JSON=%s\n',jsonencode(artifact(output)));
    assert(r.complete,'HeatDriveECC:SMASelectorHandoffFailed','%s',r.failure);
end

function evidence=match_initial_pipe_stock(model,b,d)
% Solve native algebraic pressure at entry, then use the EOS to prescribe the same u.
    rows=b.blocks(strcmp({b.blocks.kind},'pipe'));rule=b.projection;
    evidence=struct('converged',false,'probes',{{}},'maximum_preintegration_pipe_U_error_J',Inf, ...
        'maximum_temperature_departure_K',0,'rejected_trajectory_used_for_initialization',false);
    for k=1:rule.maximum_checks
        probe=Simulink.SimulationInput(model).setModelParameter('StopTime', ...
            scalar(b.start_abs_s+b.steps_s(1)),'CaptureErrors','on');
        out=sim(probe);
        assert(isempty(out.ErrorMessage) && strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'), ...
            'Initial-state-only integration failed: %s',out.ErrorMessage);
        names={};P=[];T=[];U=[];target=[];Tnext=[];
        for x=rows(:).'
            node=simscape.logging.findNode(out.simlog,[model '/' x.name]);
            p=initial(node,'p_I','Pa',b.start_abs_s);
            t=initial(node,'T_I','K',b.start_abs_s);
            u=initial(node,'u_I','J/kg',b.start_abs_s);
            curve=interp1(d.init_p_grid_Pa,d.init_u_grid_J_kg.',p,'linear');
            assert(all(isfinite(curve)) && all(diff(curve)>0));
            required=interp1(curve(:),d.init_T_grid_K,x.U0_J/x.nominal_mass_kg,'linear');
            assert(isfinite(required) && abs(required-x.T0_K)<=rule.max_derived_temperature_change_K, ...
                'Unphysical or out of range thermal departure at %s',x.name);
            names{end+1}=x.name;P(end+1)=p;T(end+1)=t;U(end+1)=u*x.nominal_mass_kg; %#ok<AGROW>
            target(end+1)=x.U0_J;Tnext(end+1)=required; %#ok<AGROW>
        end
        clear out
        err=max(abs(U-target));dT=max(abs(T-[rows.T0_K]));
        fprintf('CONSERVATIVE_PIPE_ENTRY_CHECK=%d MAX_U_ERROR_J=%.9g MAX_DT_K=%.9g\n',k,err,dT);
        evidence.probes{end+1}=struct('pipe_names',{names},'actual_p_Pa',P,'actual_T_K',T,'actual_U_J',U, ...
            'target_U_J',target,'EOS_temperature_at_native_p_K',Tnext);
        if err<rule.precheck_energy_limit_J && dT<=rule.max_derived_temperature_change_K
            evidence.converged=true;evidence.maximum_preintegration_pipe_U_error_J=err;
            evidence.maximum_temperature_departure_K=dT;return
        end
        if k<rule.maximum_checks
            for j=1:numel(names),set_param([model '/' names{j}],'T0',scalar(Tnext(j)));end
        end
    end
end

function a=initial(node,name,target,t0)
    [t,v,u]=Read_HeatDriveECC_NativeSeries(node.child(name));
    assert(~isempty(t) && abs(t(1)-t0)<1e-10,'Expected fresh initialized first sample.');
    a=value(simscape.Value(v(1),u),target);
end

function assemble(model,role,source,stock,b,d)
    wide=strcmp(role,'split38');p=[model '/'];lf='fl_lib/Thermal Liquid/';th='fl_lib/Thermal/';
    ref=[p 'ThermalReference'];add_block([th 'Thermal Elements/Thermal Reference'],ref);
    for x=b.blocks(:).'
        path=[p x.name];
        if wide && strcmp(x.kind,'common')
            side=strrep(x.name,'Common','');parts={x.name,[side 'Hot'],[side 'Cold']};
            for k=1:3
                name=parts{k};fraction=.25;if k==1,fraction=.5;end
                configure_stock([p name],stock,x,b.split,fraction);
                connect_heat(model,ref,name,role,d.absolute_s,d.heat_W(:,x.heat_column));
                if k>1,add_fitting([p name 'Loss'],b.split);end
            end
        else
            add_block(x.old_path,path);
            assert(strcmp(get_param(path,'SourceFile'),x.source_file));
            switch x.kind
                case 'pipe'
                    set_param(path,'T0',scalar(x.T0_K),'T0_unit','K'); % Nominal pressure/density untouched.
                case 'routed'
                    set_param(path,'cold_mass',scalar(x.M0_kg),'cold_mass_unit','kg', ...
                        'cold_energy',scalar(x.U0_J),'cold_energy_unit','J', ...
                        'cold_temperature',scalar(x.T0_K),'cold_temperature_unit','K');
                case 'common'
                    set_param(path,'p_I',scalar(x.p0_Pa),'p_I_unit','Pa','p_I_specify','on','p_I_priority','High', ...
                        'T_I',scalar(x.T0_K),'T_I_unit','K','T_I_specify','on','T_I_priority','High');
            end
            if x.heat_column>0,connect_heat(model,ref,x.name,role,d.absolute_s,d.heat_W(:,x.heat_column));end
        end
    end
    add_block(b.settings_source,[p 'Fluid']);add_block(b.solver_source,[p 'Solver']);
    simscape.addConnection([p 'Pump'],'B',[p 'Solver'],only([p 'Solver']));
    simscape.addConnection([p 'Pump'],'B',[p 'Fluid'],only([p 'Fluid']));
    for k=1:6
        n=sprintf('V%d',k);meter=[p n 'Meter'];
        add_block([lf 'Sensors/Flow Rate Sensor (TL)'],meter,'mass_flow_measure','true', ...
            'volumetric_flow_measure','false','energy_flow_measure','false');
        ps_out(model,[n 'Sample'],meter,'M','kg/s');watch(model,[n 'Flow'],[n 'Sample/1']);
    end
    nets=b.route_nets.(role);
    for x=nets(:).'
        ports=x.ports;a=split_face(ports{1});
        for j=2:numel(ports)
            z=split_face(ports{j});simscape.addConnection([p a{1}],a{2},[p z{1}],z{2});
        end
        probe(model,x.key,[p a{1}],a{2});
    end
    for j=1:numel(b.controls)
        name=b.controls{j};add_block([source '/' name],[p name]);
    end
    for x=b.pi_wires(:).'
        for j=1:numel(x.origins),add_line(model,[x.origins{j} '/1'],[x.dest '/' num2str(j)],'autorouting','on');end
    end
    simscape.addConnection([p 'LoopFlow'],'M',[p 'FlowSensor_SMA_stage13_loop_PS'],only([p 'FlowSensor_SMA_stage13_loop_PS']));
    simscape.addConnection([p 'SMAPressurePI_SimulinkPS'],only([p 'SMAPressurePI_SimulinkPS']),[p 'Pump'],'P');
    add_block([source '/SMAValveCommandFromWorkspace'],[p 'SMAValveCommandFromWorkspace']);
    add_block([source '/SMA_Demux'],[p 'SMA_Demux']);add_line(model,'SMAValveCommandFromWorkspace/1','SMA_Demux/1');
    for j=1:6
        name=sprintf('SMAValveCmdPS%d',j);valve=sprintf('V%d',j);add_block([source '/' name],[p name]);
        add_line(model,['SMA_Demux/' num2str(j)],[name '/1']);simscape.addConnection([p name],only([p name]),[p valve],'L');
    end
    taps={'LoopFlow_kg_s','FlowSensor_SMA_stage13_loop_PS';'PressureCommand_MPa','SMAPressurePI_Saturation'; ...
          'PI_MPa','SMAPressurePI_Integrator';'Enable','SMAPressureFeedbackEnableFromWorkspace'; ...
          'Reset','SMAPressureFeedbackResetFromWorkspace';'Bias_MPa','SMAPressureBiasFromWorkspace'; ...
          'Target','SMAFlowTargetFromWorkspace';'ValveCommands','SMAValveCommandFromWorkspace'; ...
          'Lag','SMAPressurePI_ErrorLag'};
    for j=1:size(taps,1),watch(model,taps{j,1},[taps{j,2} '/1']);end
end

function configure_stock(path,stock,x,s,fraction)
    add_block(stock,path,'volume',scalar(fraction*s.volume_per_side_m3),'volume_unit','m^3', ...
        'length',scalar(fraction*s.length_per_side_m),'length_unit','m','area',scalar(s.area_m2),'area_unit','m^2', ...
        'Dh',scalar(s.diameter_m),'Dh_unit','m','roughness',scalar(s.roughness_m),'roughness_unit','m', ...
        'friction_scale','1','convection_length',scalar(s.diameter_m),'convection_length_unit','m', ...
        'p_I',scalar(x.p0_Pa),'p_I_unit','Pa','p_I_specify','on','p_I_priority','High', ...
        'T_I',scalar(x.T0_K),'T_I_unit','K','T_I_specify','on','T_I_priority','High');
end
function add_fitting(path,s)
    library='SimscapeFluids_lib/Thermal Liquid/Pipes & Fittings';load_system('SimscapeFluids_lib');
    matches=find_system(library,'SearchDepth',1,'RegExp','on','Name','^Local Resistance');assert(isscalar(matches));
    add_block(matches{1},path,'loss_coeff_AB',scalar(s.K_total/2),'loss_coeff_BA',scalar(s.K_total/2), ...
        'flow_area',scalar(s.area_m2),'flow_area_unit','m^2','Re_c','150');
    assert(strcmp(get_param(path,'SourceFile'),'fluids.thermal_liquid.pipes_fittings.local_resistance'));
end
function connect_heat(model,ref,id,role,t,q)
    prefix=[model '/' id];name=[id 'HeatCommand'];s=[prefix 'Heat'];c=[prefix 'HeatPS'];var=[role '_' name];
    assignin('base',var,timeseries(q,t));
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Heat Flow Rate Source',s);
    add_block('simulink/Sources/From Workspace',[model '/' name],'VariableName',var,'Interpolate','on', ...
        'OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',c,'Unit','W','FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,[name '/1'],[id 'HeatPS/1']);simscape.addConnection(c,only(c),s,'S');
    simscape.addConnection(ref,only(ref),s,'A');simscape.addConnection(s,'B',prefix,'H');
end
function probe(model,name,target,terminal)
    p=[model '/' name 'Probe'];
    add_block('fl_lib/Thermal Liquid/Sensors/Pressure & Temperature Sensor (TL)',p, ...
        'pressure','true','temperature','false','reference','foundation.enum.MeasurementReference.absolute', ...
        'pressure_spec','foundation.enum.PressureMeasementSpec.Absolute');
    simscape.addConnection(target,terminal,p,'A');ps_out(model,[name 'PS'],p,'Pa','Pa');watch(model,name,[name 'PS/1']);
end
function ps_out(model,name,block,port,unit)
    p=[model '/' name];add_block('nesl_utility/PS-Simulink Converter',p,'Unit',unit);
    simscape.addConnection(block,port,p,only(p));
end
function watch(model,name,from)
    p=[model '/' name 'Tap'];add_block('simulink/Sinks/To Workspace',p,'VariableName',name,'SaveFormat','Timeseries');
    add_line(model,from,[name 'Tap/1'],'autorouting','on');
end
function [rows,tags]=native(log,path,block,keys,primitives)
    n=simscape.logging.findNode(log,path);assert(~isempty(n),'Missing native block %s',path);
    rows=cell(size(keys));tags={};
    for j=1:numel(keys)
        k=keys{j};[t,u,unit]=Read_HeatDriveECC_NativeSeries(n.child(k));rows{j}=trace(path,k,unit,t,u);
    end
    for j=1:numel(primitives)
        k=primitives{j};node=n.child(k);tags{end+1}=struct('block',block,'variable_name',k, ...
            'tag_names',{node.tagNames},'tag_values',{node.tags}); %#ok<AGROW>
    end
end
function rows=trace(path,key,unit,t,u)
    u=reshape(u,numel(t),[]);rows=struct('block_path',path,'state_name',key,'unit',unit, ...
        'time_s',t(:),'values',u,'channel_count',size(u,2));
end
function r=split_face(s),r=strsplit(s,':');assert(numel(r)==2);end
function s=only(p),v=simscape.connectionPortProperties(p);assert(isscalar(v));s=v.Name;end
function s=scalar(v),s=num2str(v,'%.17g');end
function s=artifact(p),s=struct('path',p,'sha256',file_hash(p));end
function h=file_hash(p)
    f=fopen(p,'rb');assert(f>=0,'Cannot open %s',p);g=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear g
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);
    g=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));clear g
end
