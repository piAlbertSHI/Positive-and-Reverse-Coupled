function r=Run_HeatDriveECC_SMAConservedConnector(repo,input,sha)
% Native open through-flow for paired stock coordinates. No production state.
    assert(strcmp(digest(input),sha) && strcmp(version('-release'),'2025b'));
    b=jsondecode(fileread(input));root=fileparts(input);cd(root);addpath(fullfile(repo,'verification'));
    [status,git]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    r=struct('schema','ecc_sma_conserved_connector_execution_v1','inputs_sha256',sha, ...
        'producer_sha256',digest([mfilename('fullpath') '.m']),'producer_commit',strtrim(git), ...
        'pid',feature('getpid'),'sim_calls',0,'packets',{{}},'complete',false,'failure','', ...
        'production_model_loaded',false,'initial_or_final_operating_point_used',false);
    try
        assert(strcmp(digest(b.tape.path),b.tape.sha256));d=load(b.tape.path);
        gen=Simulink.fileGenControl('getConfig');
        cleanup=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen)); %#ok<NASGU>
        Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
            'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
        build=fullfile(root,'build');pkg=fullfile(build,'+ecc_sma_stock');mkdir(pkg);
        for s=b.components(:).'
            assert(strcmp(digest(s.path),s.sha256));
            [~,n,e]=fileparts(s.path);target=fullfile(pkg,[n e]);copyfile(s.path,target);
            assert(strcmp(digest(target),s.sha256));
        end
        addpath(build);cd(build);ssc_build('ecc_sma_stock');cd(root);
        lib='ecc_sma_stock_lib';load_system(lib);
        model='se21_sma_conserved_connector';new_system(model);guard=onCleanup(@() close_system(model,0)); %#ok<NASGU>
        for table={'temperature_grid','pressure_grid','density_at_first_pressure','pressure_density_factor','internal_energy_table'}
            k=table{1};assignin('base',['ecc_' k],d.(k));
        end
        for a=b.arms(:).'
            source='conservative_chamber';if a.direct,source='inventory_chamber';end
            block=find_system(lib,'SearchDepth',1,'BlockType','SimscapeBlock','SourceFile',['ecc_sma_stock.' source]);
            assert(isscalar(block));assemble(model,b,a,d,block{1},source);
        end
        set_param(model,'SolverType','Fixed-step','Solver','ode3','StartTime','0', ...
            'StopTime',str(b.stop_s),'FixedStep',str(b.steps_s(1)), ...
            'ReturnWorkspaceOutputs','on','SimscapeLogType','all','SimscapeLogName','simlog', ...
            'SimscapeLogLimitData','off','SimscapeLogToSDI','off', ...
            'LoadInitialState','off','SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
        p=fullfile(root,'fixture_topology.json');write_json(p,Export_HeatDriveECC_TLConnectivity(model));r.topology=file(p);
        p=fullfile(root,[model '.slx']);save_system(model,p);r.model=file(p);
        for step=b.steps_s(:).'
            set_param(model,'FixedStep',str(step));
            for a=b.arms(:).'
                set_param([model '/' a.name '_Solver'],'LocalSolverSampleTime',str(step));
            end
            r.sim_calls=r.sim_calls+1;fprintf('CONSERVED_CONNECTOR_STOP=%.6fs STEP=%.6fs\n',b.stop_s,step);
            timer=tic;out=sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on'));wall=toc(timer);
            assert(isempty(out.ErrorMessage) && strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'), ...
                '%s',out.ErrorMessage);
            rows={};tags={};
            for a=b.arms(:).'
                prefix=[model '/' a.name '_'];
                for part={'Main','Run','Blind'}
                    p=[prefix part{1}];keys={'stored_mass','stored_energy','p_I','T_I','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'};
                    if a.direct,keys=[keys {'mass_delta','energy_delta','rho_forward','u_forward'}];end %#ok<AGROW>
                    rows=[rows native(out.simlog,p,keys)]; %#ok<AGROW>
                    n=simscape.logging.findNode(out.simlog,p);
                    for k=intersect(keys,{'stored_mass','stored_energy','p_I','T_I','mass_delta','energy_delta'})
                        v=n.child(k{1});
                        tags{end+1}=struct('arm',a.name,'part',part{1},'variable_name',k{1}, ...
                            'tag_names',{v.tagNames},'tag_values',{v.tags}); %#ok<AGROW>
                    end
                end
                for s={'A','B'}
                    q=s{1};rows=[rows native(out.simlog,[prefix 'Reservoir' q],{'p_I','T_I','mdot_A','Phi_A'}) ...
                        native(out.simlog,[prefix 'Head' q],{'mdot_A','mdot_B','Phi_A','Phi_B','power'})]; %#ok<AGROW>
                    key=[a.name '_Boundary' q '_Pa'];x=out.get(key);
                    rows{end+1}=trace(model,key,'Pa',x.Time,x.Data); %#ok<AGROW>
                end
            end
            packet=Pack_HeatDriveECC_TraceColumns(rows); %#ok<NASGU>
            p=fullfile(root,sprintf('trace_%dus.mat',round(step*1e6)));save(p,'packet','-v7');row=file(p);
            row.columns=numel(rows);row.step_s=step;row.wall_s=wall;row.tags=tags;
            r.packets{end+1}=row;clear out rows tags packet
        end
        r.complete=true;
    catch error_info
        r.failure=getReport(error_info,'extended','hyperlinks','off');
    end
    output=fullfile(root,'execution.json');write_json(output,r);
    fprintf('FINAL_JSON=%s\n',jsonencode(file(output)));
    assert(r.complete,'HeatDriveECC:ConservedConnectorFailure','%s',r.failure);
end

function assemble(model,b,a,d,stock,source)
    prefix=[a.name '_'];blk=@(r) [model '/' prefix r]; t=d.clock_s;phase=a.phase;
    fl='fl_lib/Thermal Liquid/';th='fl_lib/Thermal/';
    settings=blk('Fluid');solver=blk('Solver');
    add_block([fl 'Utilities/Thermal Liquid Settings (TL)'],settings);
    for c=fieldnames(b.fluid_params).',set_param(settings,c{1},b.fluid_params.(c{1}));end
    add_block('nesl_utility/Solver Configuration',solver,'UseLocalSolver','on', ...
        'LocalSolverChoice','NE_BACKWARD_EULER_ADVANCER','LocalSolverSampleTime',str(b.steps_s(1)), ...
        'DoFixedCost','off','ConsistencyTolSource','LOCAL','ConsistencyAbsTol','1e-12', ...
        'ConsistencyRelTol','1e-9','ResidualTolerance','1e-12','IndexReductionMethod','DerivativeReplacement');
    add_block([th 'Thermal Elements/Thermal Reference'],blk('ThermalReference'));
    parts={'Main','Run','Blind'};
    for k=1:numel(parts)
        name=parts{k};p=blk(name);L=b.each_side_length_m*b.fractions(k);V=b.area_m2*L;
        common={'volume',str(V),'volume_unit','m^3','area',str(b.area_m2),'area_unit','m^2', ...
            'length',str(L),'length_unit','m','Dh',str(b.diameter_m),'Dh_unit','m', ...
            'roughness',str(b.roughness_m),'roughness_unit','m'};
        if a.direct
            add_block(stock,p,common{:},'initial_mass',str(a.rho_initial_kg_m3*V),'initial_mass_unit','kg', ...
                'initial_energy',str(a.rho_initial_kg_m3*V*a.u_initial_J_kg),'initial_energy_unit','J', ...
                'temperature_grid','ecc_temperature_grid','temperature_grid_unit','K', ...
                'pressure_grid','ecc_pressure_grid','pressure_grid_unit','Pa', ...
                'density_at_first_pressure','ecc_density_at_first_pressure','density_at_first_pressure_unit','kg/m^3', ...
                'pressure_density_factor','ecc_pressure_density_factor','pressure_density_factor_unit','1', ...
                'internal_energy_table','ecc_internal_energy_table','internal_energy_table_unit','J/kg');
        else
            add_block(stock,p,common{:},'friction_scale','1','convection_length',str(b.diameter_m), ...
                'convection_length_unit','m','p_I_specify','on','p_I',str(a.p_initial_Pa),'p_I_unit','Pa','p_I_priority','High', ...
                'T_I_specify','on','T_I',str(a.T_initial_K),'T_I_unit','K','T_I_priority','High');
        end
        assert(strcmp(get_param(p,'SourceFile'),['ecc_sma_stock.' source]));
        q=blk([name 'Heat']);add_block([th 'Thermal Sources/Controlled Heat Flow Rate Source'],q);
        ref=blk('ThermalReference');simscape.addConnection(ref,only(ref),q,'A');simscape.addConnection(q,'B',p,'H');
        thermal=b.fractions(k)*d.([phase '_Q_W']);
        assign_signal(model,[prefix name 'HeatCommand'],t,thermal,'W',q,'S');
    end
    cap=blk('Cap');add_block([fl 'Elements/Cap (TL)'],cap);
    simscape.addConnection(blk('Main'),'B',blk('Run'),'A');simscape.addConnection(blk('Main'),'B',blk('Blind'),'A');
    simscape.addConnection(blk('Blind'),'B',cap,only(cap));
    for f={'A','B'}
        side=f{1};res=blk(['Reservoir' side]);src=blk(['Head' side]);
        add_block([fl 'Elements/Controlled Reservoir (TL)'],res, ...
            'pressure_spec','foundation.enum.pressure_spec.specified', ...
            'reservoir_pressure',str(a.p_initial_Pa),'reservoir_pressure_unit','Pa','area',str(b.area_m2),'area_unit','m^2');
        ports=simscape.connectionPortProperties(res);ps=ports(arrayfun(@(q) string(q.Type.InterfaceType)=="Input",ports));
        assert(isscalar(ps));assign_signal(model,[prefix 'ReservoirT' side],t,d.([phase '_T' side '_K']),'K',res,char(ps.Name));
        add_block([fl 'Sources/Pressure Source (TL)'],src,'source_type','foundation.enum.constant_controlled.controlled', ...
            'power_spec','foundation.enum.power_spec.none','area',str(b.area_m2),'area_unit','m^2');
        delta=d.([phase '_p' side '_Pa'])-a.p_initial_Pa;
        assign_signal(model,[prefix 'SetHead' side],t,delta,'Pa',src,'P');
        simscape.addConnection(res,'A',src,'A');
        if strcmp(side,'A')
            simscape.addConnection(res,'A',settings,only(settings));simscape.addConnection(res,'A',solver,only(solver));
            simscape.addConnection(src,'B',blk('Main'),'A');
        else
            simscape.addConnection(src,'B',blk('Run'),'B');
        end
        probe(model,[prefix 'Boundary' side '_Pa'],src);
    end
end

function assign_signal(model,name,t,y,units,block,port)
    assignin('base',name,timeseries(y,t));s=[model '/' name];conv=[s '_Convert'];
    add_block('simulink/Sources/From Workspace',s,'VariableName',name,'Interpolate','on', ...
        'OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',conv,'Unit',units, ...
        'FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,[name '/1'],[name '_Convert/1']);simscape.addConnection(conv,only(conv),block,port);
end
function probe(model,name,src)
    s=[model '/' name];conv=[s '_Convert'];sensor=[s '_Sensor'];
    add_block('fl_lib/Thermal Liquid/Sensors/Pressure & Temperature Sensor (TL)',sensor, ...
        'pressure','true','temperature','false','reference','foundation.enum.MeasurementReference.absolute', ...
        'pressure_spec','foundation.enum.PressureMeasementSpec.Absolute');
    add_block('nesl_utility/PS-Simulink Converter',conv,'Unit','Pa');
    add_block('simulink/Sinks/To Workspace',s,'VariableName',name,'SaveFormat','Timeseries');
    simscape.addConnection(src,'B',sensor,'A');simscape.addConnection(sensor,'Pa',conv,only(conv));
    add_line(model,[name '_Convert/1'],[name '/1']);
end
function y=native(log,path,keys)
    n=simscape.logging.findNode(log,path);assert(~isempty(n),'Missing native block %s',path);
    y=cell(size(keys));
    for i=1:numel(keys)
        k=keys{i};[t,v,u]=Read_HeatDriveECC_NativeSeries(n.child(k));y{i}=trace(path,k,u,t,v);
    end
end
function r=trace(path,key,u,t,y)
    r=struct('block_path',path,'state_name',key,'unit',u,'time_s',t(:),'values',y(:),'channel_count',1);
end
function s=only(p),v=simscape.connectionPortProperties(p);assert(isscalar(v));s=v.Name;end
function s=str(x),s=num2str(x,'%.17g');end
function x=file(p),x=struct('path',p,'sha256',digest(p));end
function h=digest(p)
    f=fopen(p,'rb');assert(f>=0,'Cannot open %s',p);g=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));clear g
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);
    g=onCleanup(@() fclose(f));fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));clear g
end
