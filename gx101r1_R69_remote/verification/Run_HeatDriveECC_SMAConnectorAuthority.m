function r=Run_HeatDriveECC_SMAConnectorAuthority(repo,inputs,digest)
% Pressure-driven, prescribed-boundary replay of the two open SMA blows.
    assert(strcmp(hash_file(inputs),digest) && strcmp(version('-release'),'2025b'));
    b=jsondecode(fileread(inputs));root=fileparts(inputs);cd(root);
    addpath(fullfile(repo,'verification'));
    [rc,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(rc==0);
    r=struct('schema','ecc_sma_short_hydraulic_execution_v1','inputs_sha256',digest, ...
        'execution_commit',strtrim(commit),'producer_sha256',hash_file([mfilename('fullpath') '.m']), ...
        'complete',false,'full_model_loaded',false,'operating_point_imported_or_saved',false, ...
        'pid',feature('getpid'),'sim_calls',0,'packets',{{}},'failure','');
    try
        assert(strcmp(hash_file(b.tape.path),b.tape.sha256));
        tape=load(b.tape.path);
        gen=Simulink.fileGenControl('getConfig');
        g=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen)); %#ok<NASGU>
        Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
            'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
        build=fullfile(root,'component_build');pkg=fullfile(build,'+ecc_sma_head');mkdir(pkg);
        for s=b.components(:).'
            assert(strcmp(hash_file(s.path),s.sha256));
            [~,n,x]=fileparts(s.path);dst=fullfile(pkg,[n x]);copyfile(s.path,dst);
            assert(strcmp(hash_file(dst),s.sha256));
        end
        addpath(build);cd(build);ssc_build('ecc_sma_head');cd(root);
        library='ecc_sma_head_lib';load_system(library);
        lib=@(name) find_system(library,'SearchDepth',1,'BlockType','SimscapeBlock', ...
            'SourceFile',['ecc_sma_head.' name]);
        stock=lib('conservative_chamber');load_block=lib('passive_load');
        assert(isscalar(stock) && isscalar(load_block));
        model='se21_sma_connector_authority';assert(~bdIsLoaded(model));
        new_system(model);clean=onCleanup(@() close_system(model,0)); %#ok<NASGU>
        for a=b.arms(:).',assemble(model,b,a,tape,stock{1},load_block{1});end
        set_param(model,'SolverType','Fixed-step','Solver','ode3','StartTime','0', ...
            'StopTime',num(b.horizon_s),'FixedStep',num(b.steps_s(1)), ...
            'ReturnWorkspaceOutputs','on','SimscapeLogType','all','SimscapeLogName','simlog', ...
            'SimscapeLogLimitData','off','SimscapeLogToSDI','off','LoadInitialState','off', ...
            'SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
        topology=fullfile(root,'fixture_topology.json');
        write_json(topology,Export_HeatDriveECC_TLConnectivity(model));
        path=fullfile(root,[model '.slx']);save_system(model,path);
        r.model=artifact(path);r.topology=artifact(topology);
        for step=b.steps_s(:).'
            set_param(model,'FixedStep',num(step));
            for a=b.arms(:).'
                set_param([model '/' a.name '_Solver'],'LocalSolverSampleTime',num(step));
            end
            r.sim_calls=r.sim_calls+1;
            fprintf('HYDRAULIC_FIXTURE_END=%.3f STEP=%.6f\n',b.horizon_s,step);
            started=tic;out=sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on'));
            wall=toc(started);
            assert(isempty(out.ErrorMessage) && strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'), ...
                '%s',out.ErrorMessage);
            rows={};
            for a=b.arms(:).'
                p=[model '/' a.name '_'];
                for source={'Pump','AnchorPressure'}
                    rows=[rows native(out.simlog,[p source{1}], ...
                        {'mdot_A','mdot_B','q_A','Phi_A','Phi_B','power'})]; %#ok<AGROW>
                end
                rows=[rows native(out.simlog,[p 'Reservoir'],{'p_I','T_I','mdot_A','Phi_A'}) ...
                    native(out.simlog,[p 'Exterior'],{'p_A','p_B','mdot_A','mdot_B','Phi_A','Phi_B', ...
                        'exterior_head','fitting_head','flow_ratio'})]; %#ok<AGROW>
                if a.split
                    for side={'SA','SB'}
                        for part={'Main','Run','Blind'}
                            rows=[rows native(out.simlog,[p side{1} part{1}], ...
                                {'p_I','T_I','stored_mass','stored_energy','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'})]; %#ok<AGROW>
                        end
                    end
                end
                keys={'Flow_kg_s','Head_Pa','I_Pa','Lag_kg_s','PumpA_Pa','PumpB_Pa'};
                units={'kg/s','Pa','Pa','kg/s','Pa','Pa'};
                for k=1:numel(keys)
                    key=[a.name '_' keys{k}];z=out.get(key);
                    rows{end+1}=trace(model,key,units{k},z.Time,z.Data); %#ok<AGROW>
                end
            end
            packet=Pack_HeatDriveECC_TraceColumns(rows); %#ok<NASGU>
            target=fullfile(root,sprintf('hydraulic_observations_%dus.mat',round(step*1e6)));
            save(target,'packet','-v7');meta=artifact(target);
            meta.columns=numel(rows);meta.step_s=step;meta.sim_wall_s=wall;
            r.packets{end+1}=meta;clear out packet rows
        end
        r.complete=true;
    catch err
        r.failure=getReport(err,'extended','hyperlinks','off');
    end
    path=fullfile(root,'execution.json');write_json(path,r);
    fprintf('FINAL_JSON=%s\n',jsonencode(artifact(path)));
    assert(r.complete,'HeatDriveECC:ConnectorAuthorityFailure','%s',r.failure);
end

function assemble(model,b,a,d,stock,load_block)
    p=[a.name '_'];block=@(n) [model '/' p n];
    lf='fl_lib/Thermal Liquid/';th='fl_lib/Thermal/';
    c=b.controller;area=num(b.source_area_m2);section=a.phase;
    t=d.clock_s;tag=@(k) [section '_' k];
    for v={'ratio','clock_s'}
        assignin('base',v{1},d.(v{1}));
    end
    for v={'mass_kg_s','linear_Pa','quadratic_Pa'}
        k=tag(v{1});assignin('base',k,d.(k));
    end
    fit=[p 'Fit'];assignin('base',fit,double(a.split)*d.(tag('fit')));
    settings=block('Fluid');solver=block('Solver');
    add_block([lf 'Utilities/Thermal Liquid Settings (TL)'],settings);
    for key=fieldnames(b.fluid_params).'
        set_param(settings,key{1},b.fluid_params.(key{1}));
    end
    add_block('nesl_utility/Solver Configuration',solver,'UseLocalSolver','on', ...
        'LocalSolverChoice','NE_BACKWARD_EULER_ADVANCER','LocalSolverSampleTime','.001', ...
        'DoFixedCost','off','ConsistencyTolSource','LOCAL','ConsistencyAbsTol','1e-12', ...
        'ConsistencyRelTol','1e-9','ResidualTolerance','1e-12','IndexReductionMethod','DerivativeReplacement');
    res=block('Reservoir');
    add_block([lf 'Elements/Controlled Reservoir (TL)'],res, ...
        'pressure_spec','foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure',num(a.anchor_pressure_Pa),'reservoir_pressure_unit','Pa', ...
        'area',area,'area_unit','m^2');
    temp_b=d.(tag('TB_K'));gauge=d.(tag('pB_Pa'))-a.anchor_pressure_Pa;
    ports=simscape.connectionPortProperties(res);
    temp_port=ports(arrayfun(@(q) string(q.Type.InterfaceType)=="Input",ports));
    assert(isscalar(temp_port),'Expected one physical signal input: %s',res);
    command(model,[p 'ReservoirTemp'],t,temp_b,'K',res,char(temp_port.Name));
    simscape.addConnection(res,'A',settings,only_port(settings));
    simscape.addConnection(res,'A',solver,only_port(solver));
    for name={'AnchorPressure','Pump'}
        add_block([lf 'Sources/Pressure Source (TL)'],block(name{1}), ...
            'source_type','foundation.enum.constant_controlled.controlled', ...
            'power_spec','foundation.enum.power_spec.none','area',area,'area_unit','m^2');
    end
    pl=block('Exterior');pump=block('Pump');anchor=block('AnchorPressure');
    chart=tag([a.residual_law '_Pa']);
    add_block(load_block,pl,'clock','clock_s','ratios','ratio','reference_flow',tag('mass_kg_s'), ...
        'loss_chart',chart,'fitting_coefficient',fit,'area',area,'area_unit','m^2');
    simscape.addConnection(res,'A',anchor,'A');simscape.addConnection(anchor,'B',pl,'B');
    command(model,[p 'AnchorCommand'],t,gauge,'Pa',anchor,'P');
    fs=block('FlowSensor');
    add_block([lf 'Sensors/Flow Rate Sensor (TL)'],fs,'mass_flow_measure','true','energy_flow_measure','false');
    simscape.addConnection(fs,'B',pump,'B');
    if a.split
        zero=block('ThermalReference');add_block([th 'Thermal Elements/Thermal Reference'],zero);
        side('SA',a.pA_initial_Pa,pump,'A');side('SB',a.anchor_pressure_Pa,fs,'A');
    else
        simscape.addConnection(pump,'A',pl,'A');simscape.addConnection(pl,'B',fs,'A');
    end
    pi_controller(model,p,a,c,pump,fs);
    for f={'A','B'}
        w=['Pump' f{1}];sensor=block([w 'Probe']);
        add_block([lf 'Sensors/Pressure & Temperature Sensor (TL)'],sensor, ...
            'pressure','true','temperature','false','reference','foundation.enum.MeasurementReference.absolute', ...
            'pressure_spec','foundation.enum.PressureMeasementSpec.Absolute');
        simscape.addConnection(pump,f{1},sensor,'A');
        out=ps_out(model,[p w],sensor,'Pa','Pa');watch(model,[p w '_Pa'],out);
    end

    function side(id,initial,node,port)
        face=id(2);temp=d.(tag(['T' face '_K']));bath=block([id 'Bath']);
        add_block([th 'Thermal Sources/Controlled Temperature Source'],bath);
        simscape.addConnection(zero,only_port(zero),bath,'A');
        command(model,[p id 'Temp'],t,temp,'K',bath,'S');
        names={'Main','Run','Blind'};
        fractions=[b.design.common_fraction, repmat((1-b.design.common_fraction)/2,1,2)];
        for j=1:numel(names)
            part=block([id names{j}]);L=b.each_side_length_m*fractions(j);
            args={'volume',num(b.tube_area_m2*L),'volume_unit','m^3', ...
                'length',num(L),'length_unit','m','area',num(b.tube_area_m2),'area_unit','m^2', ...
                'Dh',num(b.design.diameter_m),'Dh_unit','m', ...
                'roughness',num(b.design.roughness_m),'roughness_unit','m','friction_scale','1', ...
                'convection_length',num(b.design.diameter_m),'convection_length_unit','m', ...
                'p_I_specify','on','p_I',num(initial),'p_I_unit','Pa','p_I_priority','Low'};
            if isfield(a,'explicit_inventory_states')
                init=a.explicit_inventory_states.(face).(names{j});
                args=[args,{'T_I_specify','on','T_I',num(temp(1)),'T_I_unit','K','T_I_priority','Low', ...
                    'stored_mass_specify','on','stored_mass',num(init.mass_kg),'stored_mass_unit','kg', ...
                    'stored_mass_priority','High','stored_energy_specify','on', ...
                    'stored_energy',num(init.energy_J),'stored_energy_unit','J','stored_energy_priority','High'}];
            else
                args=[args,{'T_I_specify','on','T_I',num(temp(1)),'T_I_unit','K','T_I_priority','High'}];
            end
            add_block(stock,part,args{:});
            simscape.addConnection(bath,'B',part,'H');
            if j>1,simscape.addConnection(block([id 'Main']),'B',part,'A');end
        end
        simscape.addConnection(node,port,block([id 'Main']),'A');
        simscape.addConnection(block([id 'Run']),'B',pl,face);
        cap=block([id 'Cap']);add_block([lf 'Elements/Cap (TL)'],cap);
        simscape.addConnection(block([id 'Blind']),'B',cap,only_port(cap));
    end
end

function pi_controller(model,p,a,c,pump,sensor)
    wire=@(a,b) add_line(model,[p a],[p b],'autorouting','on');
    add('Sources/Constant','Target','Value',num(a.target_kg_s));
    add('Sources/Constant','Bias','Value',num(a.bias_Pa));
    add('Math Operations/Sum','Error','Inputs','+-');
    add('Math Operations/Gain','Normalize','Gain',num(c.norm));
    add('Math Operations/Sum','LagDelta','Inputs','+-');
    add('Math Operations/Gain','LagFrequency','Gain',num(1/c.tau));
    add('Continuous/Integrator','Lag','InitialCondition',num(a.lag_initial_kg_s));
    add('Math Operations/Gain','Kp','Gain',num(c.kp));
    add('Math Operations/Gain','Ki','Gain',num(c.ki));
    add('Continuous/Integrator','I','InitialCondition',num(a.integral_initial_Pa),'LimitOutput','on', ...
        'LowerSaturationLimit',num(c.i_min_Pa),'UpperSaturationLimit',num(c.i_max_Pa));
    add('Math Operations/Sum','Unclipped','Inputs','+++');
    add('Discontinuities/Saturation','Head','LowerLimit',num(c.head_min_Pa),'UpperLimit',num(c.head_max_Pa));
    add('Math Operations/Gain','BminusA','Gain','-1');
    flow=ps_out(model,[p 'FlowMeasure'],sensor,'M','kg/s');
    pairs={'Target/1','Error/1';'FlowMeasure/1','Error/2';'Error/1','Normalize/1'; ...
        'Normalize/1','LagDelta/1';'Lag/1','LagDelta/2';'LagDelta/1','LagFrequency/1'; ...
        'LagFrequency/1','Lag/1';'Lag/1','Kp/1';'Lag/1','Ki/1';'Ki/1','I/1'; ...
        'Bias/1','Unclipped/1';'Kp/1','Unclipped/2';'I/1','Unclipped/3'; ...
        'Unclipped/1','Head/1';'Head/1','BminusA/1'};
    for j=1:size(pairs,1),wire(pairs{j,1},pairs{j,2});end
    ps_in(model,[p 'PumpPS'],[p 'BminusA/1'],'Pa',pump,'P');
    watch(model,[p 'Flow_kg_s'],flow);watch(model,[p 'Head_Pa'],[p 'Head/1']);
    watch(model,[p 'I_Pa'],[p 'I/1']);watch(model,[p 'Lag_kg_s'],[p 'Lag/1']);
    function add(src,name,varargin)
        add_block(['simulink/' src],[model '/' p name],varargin{:});
    end
end

function command(model,name,t,y,u,target,face)
    assignin('base',name,timeseries(y,t));
    add_block('simulink/Sources/From Workspace',[model '/' name],'VariableName',name, ...
        'Interpolate','on','OutputAfterFinalValue','Holding final value');
    ps_in(model,[name '_PS'],[name '/1'],u,target,face);
end
function ps_in(model,name,from,u,target,face)
    c=[model '/' name];add_block('nesl_utility/Simulink-PS Converter',c,'Unit',u, ...
        'FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,from,[name '/1'],'autorouting','on');simscape.addConnection(c,only_port(c),target,face);
end
function out=ps_out(model,name,target,face,u)
    c=[model '/' name];add_block('nesl_utility/PS-Simulink Converter',c,'Unit',u);
    simscape.addConnection(target,face,c,only_port(c));out=[name '/1'];
end
function watch(model,name,from)
    add_block('simulink/Sinks/To Workspace',[model '/' name],'VariableName',name,'SaveFormat','Timeseries');
    add_line(model,from,[name '/1'],'autorouting','on');
end
function rows=native(log,block,keys)
    n=simscape.logging.findNode(log,block);assert(~isempty(n),'Missing native block %s',block);
    rows=cell(size(keys));
    for k=1:numel(keys)
        x=keys{k};[t,y,u]=Read_HeatDriveECC_NativeSeries(n.child(x));rows{k}=trace(block,x,u,t,y);
    end
end
function x=trace(p,k,u,t,y)
    x=struct('block_path',p,'state_name',k,'unit',u,'time_s',t(:),'values',y(:),'channel_count',1);
end
function s=only_port(p),v=simscape.connectionPortProperties(p);assert(isscalar(v));s=v.Name;end
function s=num(x),s=num2str(x,'%.17g');end
function s=artifact(path),s=struct('path',path,'sha256',hash_file(path));end
function h=hash_file(p)
    f=fopen(p,'rb');assert(f>=0,'Cannot open %s',p);g=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear g
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);
    g=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));clear g
end
