function r=Run_HeatDriveECC_SMAConnectorFriction(repo,inputs,sha)
% Inverse head experiment at observed operating points, never a full plant.
    assert(strcmp(file_hash(inputs),sha) && strcmp(version('-release'),'2025b'));
    b=jsondecode(fileread(inputs));root=fileparts(inputs);cd(root);
    addpath(fullfile(repo,'verification'));
    [rc,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(rc==0);
    r=struct('schema','ecc_sma_connector_friction_fixture_execution_v1','inputs_sha256',sha, ...
        'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'pid',feature('getpid'),'sim_calls',0,'packets',{{}},'complete',false, ...
        'full_model_loaded',false,'operating_point_imported_or_saved',false,'failure','');
    try
        gen=Simulink.fileGenControl('getConfig');
        guard=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen)); %#ok<NASGU>
        Simulink.fileGenControl('set','CacheFolder',fullfile(root,'cache'), ...
            'CodeGenFolder',fullfile(root,'codegen'),'createDir',true);
        assert(strcmp(file_hash(b.component.path),b.component.sha256));
        assert(strcmp(file_hash(b.installed_friction.path),b.installed_friction.sha256));
        build=fullfile(root,'component_build');pkg=fullfile(build,'+ecc_inventory');mkdir(pkg);
        s=fullfile(pkg,'conservative_chamber.ssc');copyfile(b.component.path,s);
        assert(strcmp(file_hash(s),b.component.sha256));addpath(build);cd(build);ssc_build('ecc_inventory');cd(root);
        library='ecc_inventory_lib';load_system(library);
        blocks=setdiff(find_system(library,'SearchDepth',1,'Type','Block'),{library});
        assert(isscalar(blocks) && strcmp(get_param(blocks{1},'SourceFile'),'ecc_inventory.conservative_chamber'));
        model='se21_connector_friction';assert(~bdIsLoaded(model));
        new_system(model);mdl=onCleanup(@() close_system(model,0)); %#ok<NASGU>
        for k=1:numel(b.arms),assemble(model,b,b.arms(k),blocks{1});end
        set_param(model,'SolverType','Fixed-step','Solver','ode3', ...
            'StartTime','0','StopTime','0.2','FixedStep','.001','ReturnWorkspaceOutputs','on', ...
            'SimscapeLogType','all','SimscapeLogName','simlog','SimscapeLogLimitData','off', ...
            'SimscapeLogToSDI','off','LoadInitialState','off','SaveState','off', ...
            'SaveFinalState','off','SaveOperatingPoint','off');
        topology=Export_HeatDriveECC_TLConnectivity(model);
        path=fullfile(root,[model '.slx']);save_system(model,path);
        r.model=struct('path',path,'sha256',file_hash(path));
        t=fullfile(root,'fixture_topology.json');write_json(t,topology);
        r.topology=struct('path',t,'sha256',file_hash(t));
        for step=b.steps_s(:).'
            set_param(model,'FixedStep',number(step));
            for arm=b.arms(:).'
                set_param([model '/' arm.name '_Solver'],'LocalSolverSampleTime',number(step));
            end
            r.sim_calls=r.sim_calls+1;
            fprintf('COMPONENT_SEGMENT %g s, step %g s\n',.2,step);
            started=tic;out=sim(Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on'));wall=toc(started);
            assert(isempty(out.ErrorMessage) && strcmp(out.SimulationMetadata.ExecutionInfo.StopEvent,'ReachedStopTime'), ...
                '%s',out.ErrorMessage);
            rows={};
            for a=b.arms(:).'
                prefix=[model '/' a.name '_'];
                get=@(role,keys) native(out.simlog,[prefix role],keys);
                parts={'Main'};if a.split,parts={'Main','Branch1','Branch2'};end
                for p=parts
                    rows=[rows get(p{1},{'p_I','T_I','rho_I','u_I','stored_mass','stored_energy', ...
                        'mdot_A','mdot_B','Phi_A','Phi_B','Q_H'})]; %#ok<AGROW>
                end
                rows=[rows get('Reservoir',{'p_I','T_I','mdot_A','Phi_A'})]; %#ok<AGROW>
                for j=1:2
                    src=sprintf('Flow%d',j);
                    rows=[rows get(src,{'mdot_A','mdot_B','Phi_A','Phi_B','power','q_A','q_B'})]; %#ok<AGROW>
                    key=sprintf('%s_Face%d_Pa',a.name,j);
                    z=out.get(key);
                    rows{end+1}=trace(model,key,'Pa',z.Time,z.Data); %#ok<AGROW>
                end
            end
            packet=Pack_HeatDriveECC_TraceColumns(rows); %#ok<NASGU>
            target=fullfile(root,sprintf('observations_%dus.mat',round(step*1e6)));
            save(target,'packet','-v7');
            r.packets{end+1}=struct('path',target,'sha256',file_hash(target), ...
                'columns',numel(rows),'step_s',step,'sim_wall_s',wall);
            clear out rows packet
        end
        r.complete=true;
    catch err
        r.failure=getReport(err,'extended','hyperlinks','off');
    end
    result=fullfile(root,'execution.json');write_json(result,r);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',result,'sha256',file_hash(result))));
    assert(r.complete,'HeatDriveECC:ConnectorFrictionFailure','%s',r.failure);
end

function assemble(model,b,a,lib)
    prefix=[model '/' a.name '_'];settings=[prefix 'Fluid'];solver=[prefix 'Solver'];
    add_block('fl_lib/Thermal Liquid/Utilities/Thermal Liquid Settings (TL)',settings);
    fields=fieldnames(b.fluid_params);
    for k=1:numel(fields),key=fields{k};set_param(settings,key,b.fluid_params.(key));end
    add_block('nesl_utility/Solver Configuration',solver,'UseLocalSolver','on', ...
        'LocalSolverChoice','NE_BACKWARD_EULER_ADVANCER','LocalSolverSampleTime','.001', ...
        'DoFixedCost','off','ConsistencyTolSource','LOCAL','ConsistencyAbsTol','1e-12', ...
        'ConsistencyRelTol','1e-9','ResidualTolerance','1e-12','IndexReductionMethod','DerivativeReplacement');
    ref=[prefix 'Reservoir'];
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)',ref, ...
        'pressure_spec','foundation.enum.pressure_spec.specified', ...
        'reservoir_pressure',number(a.p_Pa),'reservoir_pressure_unit','Pa', ...
        'reservoir_temperature',number(a.T_K),'reservoir_temperature_unit','K', ...
        'area',number(b.area_m2),'area_unit','m^2');
    simscape.addConnection(ref,'A',settings,only_port(settings));
    simscape.addConnection(ref,'A',solver,only_port(solver));
    main=[prefix 'Main'];piece(main,lib,b,a,.2/(1+double(a.split)));
    simscape.addConnection(main,'B',ref,'A');
    for j=1:2
        x=[prefix 'Flow' num2str(j)];
        add_block('fl_lib/Thermal Liquid/Sources/Flow Rate Source (TL)',x, ...
            'source_type','foundation.enum.constant_controlled.controlled', ...
            'flow_type','foundation.enum.mass_volumetric_flow.mass', ...
            'power_spec','foundation.enum.power_spec.none','area',number(b.area_m2),'area_unit','m^2');
        simscape.addConnection(ref,'A',x,'A');
        dst=main;
        if a.split
            dst=[prefix 'Branch' num2str(j)];piece(dst,lib,b,a,.05);
            simscape.addConnection(dst,'B',main,'A');
        end
        simscape.addConnection(x,'B',dst,'A');
        ts=timeseries(a.flow_kg_s*b.commands(:,j),b.knots_s);
        name=sprintf('%s_Command%d',a.name,j);
        assignin('base',name,ts);
        command(model,name,x);
        probe(model,sprintf('%s_Face%d_Pa',a.name,j),x);
    end
end

function piece(block,lib,b,a,length)
    add_block(lib,block,'volume',number(b.area_m2*length),'volume_unit','m^3', ...
        'length',number(length),'length_unit','m', ...
        'area',number(b.area_m2),'area_unit','m^2','Dh',number(b.diameter_m),'Dh_unit','m', ...
        'roughness',number(b.roughness_m),'roughness_unit','m', ...
        'friction_scale','1','convection_length',number(b.diameter_m),'convection_length_unit','m', ...
        'p_I_specify','on','p_I',number(a.p_Pa),'p_I_unit','Pa','p_I_priority','High', ...
        'T_I_specify','on','T_I',number(a.T_K),'T_I_unit','K','T_I_priority','High');
end

function command(model,name,target)
    p=[model '/' name];c=[p '_PS'];
    add_block('simulink/Sources/From Workspace',p,'VariableName',name, ...
        'Interpolate','on','OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',c,'Unit','kg/s', ...
        'FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,[name '/1'],[name '_PS/1']);simscape.addConnection(c,only_port(c),target,'M');
end

function probe(model,name,target)
    p=[model '/' name];s=[p '_Sensor'];c=[p '_PS'];
    add_block('fl_lib/Thermal Liquid/Sensors/Pressure & Temperature Sensor (TL)',s, ...
        'pressure','true','temperature','false','reference','foundation.enum.MeasurementReference.absolute', ...
        'pressure_spec','foundation.enum.PressureMeasementSpec.Absolute');
    add_block('nesl_utility/PS-Simulink Converter',c,'Unit','Pa');
    add_block('simulink/Sinks/To Workspace',p,'VariableName',name,'SaveFormat','Timeseries');
    simscape.addConnection(target,'B',s,'A');simscape.addConnection(s,'Pa',c,only_port(c));
    add_line(model,[name '_PS/1'],[name '/1']);
end

function r=native(log,block,keys)
    n=simscape.logging.findNode(log,block);r=cell(size(keys));
    assert(~isempty(n),'Missing native block %s',block);
    for k=1:numel(keys)
        x=keys{k};[t,y,u]=Read_HeatDriveECC_NativeSeries(n.child(x));r{k}=trace(block,x,u,t,y);
    end
end
function x=trace(p,k,u,t,v)
    x=struct('block_path',p,'state_name',k,'unit',u,'time_s',t(:),'values',v(:),'channel_count',1);
end
function s=only_port(p),v=simscape.connectionPortProperties(p);assert(isscalar(v));s=v.Name;end
function s=number(x),s=num2str(x,'%.17g');end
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
