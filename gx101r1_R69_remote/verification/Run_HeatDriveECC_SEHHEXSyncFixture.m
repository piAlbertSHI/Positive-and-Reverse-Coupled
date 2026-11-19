function result=Run_HeatDriveECC_SEHHEXSyncFixture(contract_file,digest,folder,prior_path,prior_digest)
% Two actual Simscape thermal fixtures, only one shared HHEX capacity in each.
    assert(strcmp(version('-release'),'2025b') && ~isfolder(folder));
    assert(strcmp(file_hash(contract_file),digest));
    plan=jsondecode(fileread(contract_file));
    assert(strcmp(plan.schema,'ecc_se_native_hhex_sync_fixture_v1') && plan.sample_step_s==.001 && ...
        plan.standalone_thermal_fixture_only && ~plan.operating_point_transport_allowed);
    assert(strcmp(file_hash(plan.input.path),plan.input.sha256));
    d=load(plan.input.path); t=d.local_time_s(:);
    assert(isequal(t,(0:10000)'*.001) && isequal(size(d.side_temperature_K),[10001 3]) && ...
        isequal(plan.stage_end_s(:),d.phase_end_s(:)) && d.thermal_mass_kg*d.specific_heat_J_kgK==plan.capacity_J_K && ...
        isequal(d.conductance_W_K(:),plan.conductance_W_K(:)) && plan.temperature_initial_K==d.observed_bus_K(1));
    mkdir(folder);diary(fullfile(folder,'matlab_diary.log'));cl=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');rg=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'),'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    result=struct('schema','ecc_se_native_hhex_sync_fixture_execution_v1','contract_sha256',digest, ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'pid',feature('getpid'),'release',version('-release'), ...
        'new_physical_capacity_J_K',0,'cold_or_C27_OP_loaded',false,'OP_saved',false, ...
        'real_cycle_executed',false,'allowed_to_resume_native_chain',false,'fixed_Tc_eligible',false);
    if nargin==5
        assert(strcmp(file_hash(prior_path),prior_digest));old=jsondecode(fileread(prior_path));
        assert(strcmp(old.schema,result.schema) && strcmp(old.contract_sha256,digest) && ...
            old.reference.implementation_fidelity_pass && ~old.split.physical_step_executed && ...
            strcmp(old.split.stop_event,'DiagnosticError') && old.split.execution_s==0 && ...
            strcmp(file_hash(old.reference.trace.path),old.reference.trace.sha256));
        result.prior_direct_loop_failure=struct('path',prior_path,'sha256',prior_digest);
        [result.waveform_trials,result.admitted_two_island_waveform_fixture]=waveform_relaxation(folder,d,plan);
        completed=result.admitted_two_island_waveform_fixture;
    else
        assert(nargin==3);result.reference=run_arm('shared',folder,d,plan,[]);
        if result.reference.implementation_fidelity_pass
            result.split=run_arm('split',folder,d,plan,[]);
        end
        result.same_step_two_island_fixture_pass=isfield(result,'split') && result.split.implementation_fidelity_pass;
        completed=result.same_step_two_island_fixture_pass;
    end
    f=fullfile(folder,'fixture_execution.json');write_json(f,result);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('file',f,'sha256',file_hash(f), ...
        'requested_fixture_pass',completed)));
    assert(completed,'HeatDriveECC:HHEXSyncFixtureNotAdmitted', ...
        'One or both thermal fixture arms did not pass. Inspect the exact receipt before changing the design.');
end

function [rows,pass]=waveform_relaxation(folder,d,p)
    trial=repmat(p.temperature_initial_K,numel(d.local_time_s),1);
    rows={};pass=false;G=d.conductance_W_K(:);h=p.sample_step_s;
    for k=1:3
        target=fullfile(folder,sprintf('trial_%d',k));mkdir(target);
        r=run_arm('waveform',target,d,p,trial);rows{end+1}=r; %#ok<AGROW>
        if ~r.physical_step_executed || ~isfield(r,'trace'),return;end
        if r.implementation_fidelity_pass,pass=true;return;end
        o=load(r.trace.path,'Q');assert(isequal(size(o.Q),[numel(trial) 3]));
        % Move the three constant link slopes to the implicit stock equation.
        source=sum(G)*trial-sum(o.Q,2);
        for i=2:numel(trial),trial(i)=(p.capacity_J_K*trial(i-1)+h*source(i))/(p.capacity_J_K+h*sum(G));end
    end
end

function r=run_arm(tag,folder,d,p,trial)
    model=['ecc_hhex_sync_' tag]; wave=strcmp(tag,'waveform');split=wave || strcmp(tag,'split');
    r=struct('arm',tag,'solver_nodes',1+split,'same_tick_backward_euler_requested',true, ...
        'one_storage_J_K',p.capacity_J_K,'cold_or_C27_OP_loaded',false,'physical_step_executed',false, ...
        'implementation_fidelity_pass',false,'failure','');
    try
        assert(~bdIsLoaded(model));new_system(model);clean=onCleanup(@() close_system(model,0));
        set_param(model,'SolverType','Fixed-step','Solver','ode3','FixedStep','.001','StopTime','10', ...
            'LoadInitialState','off','SaveFinalState','off','SaveOperatingPoint','off','ReturnWorkspaceOutputs','on');
        thermal='fl_lib/Thermal/';ref1=[model '/RefSMA'];ref2=[model '/RefSE'];
        add_block([thermal 'Thermal Elements/Thermal Reference'],ref1);
        if split
            add_block([thermal 'Thermal Elements/Thermal Reference'],ref2);
            if wave
                assert(numel(trial)==numel(d.local_time_s) && trial(1)==p.temperature_initial_K);
                add_replay(model,'OneBus','trial_bus_temperature');
                r.thermal_waveform_is_fixed_during_this_trial=true;
            else
                add_block('simulink/Discrete/Discrete-Time Integrator',[model '/OneBus'], ...
                    'IntegratorMethod','Integration: Backward Euler','gainval',num2str(1/p.capacity_J_K,17), ...
                    'SampleTime','.001','InitialCondition',num2str(p.temperature_initial_K,17),'InitialConditionSetting','Output', ...
                    'InitialConditionSource','internal','ExternalReset','none');
                add_block('simulink/Math Operations/Sum',[model '/NetIntoBus'],'Inputs','---');
                add_line(model,'NetIntoBus/1','OneBus/1');
            end
            anc1=imposed_temperature(model,'BusSMA',ref1,'OneBus');
            anc2=imposed_temperature(model,'BusSE',ref2,'OneBus');
            port='B';
        else
            ref2=ref1;anc1=[model '/OneThermalMass'];anc2=anc1;port='M';
            add_block([thermal 'Thermal Elements/Thermal Mass'],anc1,'mass',num2str(d.thermal_mass_kg,17), ...
                'mass_unit','kg','sp_heat',num2str(d.specific_heat_J_kgK,17),'sp_heat_unit','J/(K*kg)', ...
                'T_specify','on','T_priority','High','T',num2str(p.temperature_initial_K,17),'T_unit','K');
        end
        add_solver(model,'SMASolver',anc1,port);
        if split,add_solver(model,'SESolver',anc2,port);end
        measure_temperature(model,'ObservedSMA',anc1,port);
        measure_temperature(model,'ObservedSE',anc2,port);
        refs={ref1,ref2,ref2}; anchors={anc1,anc2,anc2}; names={'SMA','SE','Ambient'};
        input=Simulink.SimulationInput(model);input=input.setModelParameter('CaptureErrors','on');
        if wave,input=input.setVariable('trial_bus_temperature',timeseries(trial,d.local_time_s));end
        for j=1:3
            side=names{j}; from=['Replay_' side]; variable=['wall_' side];
            add_replay(model,from,variable);
            wall=imposed_temperature(model,['Wall' side],refs{j},from);
            link=[model '/G' side];
            add_block([thermal 'Thermal Elements/Conductive Heat Transfer'],link, ...
                'area','1','area_unit','m^2','thickness','1','thickness_unit','m', ...
                'th_cond',num2str(d.conductance_W_K(j),17),'th_cond_unit','W/(K*m)');
            sensor=[model '/Heat' side];
            add_block([thermal 'Thermal Sensors/Heat Flow Rate Sensor'],sensor);
            simscape.addConnection(anchors{j},port,sensor,'A');
            simscape.addConnection(sensor,'B',link,'A');simscape.addConnection(link,'B',wall,'B');
            conv=convert_output(model,['Outward' side],sensor,'H','W');
            if split && ~wave,add_line(model,[conv '/1'],sprintf('NetIntoBus/%d',j));end
            input=input.setVariable(variable,timeseries(d.side_temperature_K(:,j),d.local_time_s));
        end
        tic_run=tic;out=sim(input);r.sim_wall_s=toc(tic_run);
        meta=out.SimulationMetadata;r.stop_event=meta.ExecutionInfo.StopEvent;r.sim_error_message=out.ErrorMessage;
        timing=meta.TimingInfo;r.execution_s=timing.ExecutionElapsedWallTime;
        assert(strcmp(r.stop_event,'ReachedStopTime') && isempty(out.ErrorMessage),'%s',out.ErrorMessage);
        r.physical_step_executed=true;t=d.local_time_s;dt=diff(t);
        T=[observed(out,'ObservedSMA',t),observed(out,'ObservedSE',t)];
        Q=[observed(out,'OutwardSMA',t),observed(out,'OutwardSE',t),observed(out,'OutwardAmbient',t)];
        s=discretize((t(2:end)+t(1:end-1))/2,[0;d.phase_end_s]); assert(all(isfinite(s)));
        step=p.capacity_J_K*diff(T(:,2))+dt.*sum(Q(2:end,:),2);
        dQ=Q-d.observed_outward_W;phase=zeros(4,3);
        for k=1:4
            selected=find(s==k);phase(k,:)=sum(dQ(selected+1,:).*dt(selected),1);
        end
        r.max_native_temperature_mismatch_K=max(abs(T-d.observed_bus_K),[],'all');
        r.max_native_heat_mismatch_W=max(abs(dQ),[],'all');r.max_two_bus_temperature_mismatch_K=max(abs(T(:,1)-T(:,2)));
        r.BE_closure_J=sum(step);r.max_step_closure_J=max(abs(step));r.phase_heat_difference_J=phase;
        r.numerical_active_settings=struct('global_solver',get_param(model,'Solver'),'global_step_s',get_param(model,'FixedStep'));
        file=fullfile(folder,[tag '_measured.mat']);save(file,'t','T','Q','step','phase','-v7');
        r.trace=struct('path',file,'sha256',file_hash(file));
        v=p.software_fidelity;
        r.implementation_fidelity_pass=r.max_native_temperature_mismatch_K<=v.temperature_K && ...
            r.max_native_heat_mismatch_W<=v.power_W && r.max_two_bus_temperature_mismatch_K<=v.temperature_K && ...
            abs(r.BE_closure_J)<=v.closure_J && r.max_step_closure_J<=v.closure_J && max(abs(phase),[],'all')<=v.phase_transfer_J;
    catch failure
        r.failure=getReport(failure,'extended','hyperlinks','off');r.failure_identifier=failure.identifier;
    end
end

function add_replay(model,name,variable)
    add_block('simulink/Sources/From Workspace',[model '/' name],'VariableName',variable, ...
        'Interpolate','off','SampleTime','.001','OutputAfterFinalValue','Holding final value');
end

function add_solver(model,name,anchor,port)
    solver=[model '/' name];
    add_block('nesl_utility/Solver Configuration',solver,'UseLocalSolver','on', ...
        'LocalSolverChoice','NE_BACKWARD_EULER_ADVANCER','LocalSolverSampleTime','0.001','DoFixedCost','off', ...
        'ConsistencyTolSource','LOCAL','ConsistencyAbsTol','1e-12','ConsistencyRelTol','1e-9','ResidualTolerance','1e-12');
    simscape.addConnection(anchor,port,solver,only_port(solver));
end

function src=imposed_temperature(model,name,ref,signal)
    src=[model '/' name];conv=[name 'PS'];
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source',src);
    add_block('nesl_utility/Simulink-PS Converter',[model '/' conv],'Unit','K', ...
        'FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,[signal '/1'],[conv '/1']);
    simscape.addConnection([model '/' conv],only_port([model '/' conv]),src,'S');
    simscape.addConnection(src,'A',ref,only_port(ref));
end

function measure_temperature(model,name,anchor,port)
    sensor=[model '/Temp' name];
    add_block('fl_lib/Thermal/Thermal Sensors/Temperature Sensor',sensor, ...
        'temperature_measure','foundation.enum.MeasurementReference.absolute');
    simscape.addConnection(anchor,port,sensor,'A');
    convert_output(model,name,sensor,'T','K');
end

function c=convert_output(model,name,sensor,port,unit)
    c=[name 'PS2SL'];b=[model '/' c];
    add_block('nesl_utility/PS-Simulink Converter',b,'Unit',unit);
    add_block('simulink/Sinks/To Workspace',[model '/' name],'VariableName',name,'SaveFormat','Timeseries', ...
        'SampleTime','.001','MaxDataPoints','inf','Decimation','1');
    simscape.addConnection(sensor,port,b,only_port(b));add_line(model,[c '/1'],[name '/1']);
end

function s=observed(out,name,t)
    z=out.get(name);assert(isa(z,'timeseries') && numel(z.Time)==numel(t) && all(abs(z.Time(:)-t(:))<=16*eps(10)));
    s=z.Data(:);assert(numel(s)==numel(t) && all(isfinite(s)));
end

function name=only_port(b)
    q=simscape.connectionPortProperties(b);assert(isscalar(q),'Expected one physical modeling port.');name=q.Name;
end

function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);c=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end

function write_json(path,value)
    assert(~isfile(path));f=fopen(path,'w','n','UTF-8');assert(f>=0);c=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(value,'PrettyPrint',true));
end
