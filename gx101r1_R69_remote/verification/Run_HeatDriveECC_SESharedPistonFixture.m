function record=Run_HeatDriveECC_SESharedPistonFixture(repo,output_root)
% Native closed-loop component experiment; shared motion, not a Table 4 candidate.
    assert(~isfolder(output_root),'Do not overwrite any fixture or failure evidence.');
    v=fullfile(repo,'verification');plan_file=fullfile(v,'se_shared_piston_fixture_plan_20261118.json');
    plan=jsondecode(fileread(plan_file));assert(strcmp(plan.schema,'heatdrive_ecc_conservative_SE_shared_piston_fixture_v1'));
    [status,head]=system(sprintf('git -C "%s" rev-parse HEAD',fileparts(repo)));assert(status==0);
    mkdir(output_root);diary(fullfile(output_root,'matlab_diary.log'));log_cleanup=onCleanup(@() diary('off'));
    former=pwd;former_path=path;path_cleanup=onCleanup(@() restore_path(former,former_path));
    old=Simulink.fileGenControl('getConfig');generation=onCleanup(@() Simulink.fileGenControl('setConfig','config',old));
    Simulink.fileGenControl('set','CacheFolder',fullfile(output_root,'cache'), ...
        'CodeGenFolder',fullfile(output_root,'codegen'),'createDir',true);
    record=struct('schema','heatdrive_ecc_SE_shared_piston_fixture_execution_v1', ...
        'execution_commit',strtrim(head),'plan_sha256',file_hash(plan_file),'cases',{{}}, ...
        'collection_complete',false,'failure','','operating_point_loaded_or_saved',false, ...
        'coupled_device_simulated',false,'actual_hardware_qualified',false,'production_recovery_allowed',false);
    try
        source=plan.source_root;
        verify(fullfile(source,'common_expansion_execution.json'),plan.source_execution_sha256);
        frozen=fullfile(source,'heatdrive_ecc_coupled_se21.slx');verify(frozen,plan.source_model_sha256);
        verify(fullfile(source,'CV_options.mat'),plan.source_options_sha256);
        verify(fullfile(source,'CV_contract.json'),plan.source_CV_contract_sha256);
        verify(fullfile(source,'CV_tl_topology.json'),plan.source_TL_topology_sha256);
        root_slx=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');root_sha=file_hash(root_slx);
        input=load(fullfile(source,'CV_options.mat'),'options');o=input.options;
        cv=jsondecode(fileread(fullfile(source,'CV_contract.json')));settings=cv.settings_tables;
        if iscell(settings),settings=[settings{:}];end
        id=find(~endsWith({settings.block_path},'/SMA_ThermalLiquidSettings'));
        assert(isscalar(id) && numel(settings)==2,'Need the distinct deployed SE liquid table.');
        assert(~bdIsLoaded(o.model_name));load_system(frozen);source_cleanup=onCleanup(@() close_system(o.model_name,0));
        assert(strcmpi(get_param(o.model_name,'FileName'),char(java.io.File(frozen).getCanonicalPath())));
        select=settings(id).block_path;assert(strcmp(get_param(select,'SourceFile'), ...
            'foundation.thermal_liquid.utilities.thermal_liquid_settings'));
        phase=plan.phase_boundaries_s(:).';
        assert(isequal(o.schedule.stage_end_s(:).',phase(2:end)) && o.schedule.tau_cycle_s==10);
        assert(strcmp(o.geometry.se_utilization_definition, ...
            'displaced_fluid_volume_per_blow_over_bed_void_volume_Qian2017_Eq18'));
        g=struct('area_m2',o.branch.se_pipe_flow_area_m2,'length_m',o.branch.se_pipe_length_m, ...
            'Dh_m',o.branch.se_pipe_hydraulic_diameter_m,'void_m3',o.geometry.se_fluid_void_volume_m3, ...
            'nominal_utilization',o.geometry.se_utilization,'nominal_flow_kgps',o.branch.m_dot_se_the_kg_per_s, ...
            'initial_pressure_MPa',o.branch.network_absolute_pressure_MPa,'piston_area_m2',plan.fixture_piston_area_m2);
        assert(abs(g.void_m3-g.area_m2*g.length_m)<1e-15 && g.nominal_utilization==1.7 && g.nominal_flow_kgps==.0032);
        g.dead_volume_m3=plan.fixture_dead_volume_over_bed_void_per_side*g.void_m3;
        g.swept_volume_m3=g.nominal_utilization*g.void_m3;g.stroke_m=g.swept_volume_m3/g.piston_area_m2;
        g.peak_shaft_speed_mps=g.stroke_m/(1.5-plan.ramp_s);
        record.geometry=g;record.source_snapshot_sha256=file_hash(frozen);record.protected_model_sha256=root_sha;
        record.producer_sha256=file_hash([mfilename('fullpath') '.m']);record.matlab_version=version;
        fields={'table_dimensions','T_TLU','T_TLU_unit','T_min_1D','T_max_1D','p_min_1D','p_min_1D_unit','p_max_1D', ...
            'p_max_1D_unit','rho_parameterization_1D','rho_TLU_4','rho_TLU_4_unit','beta_const_4','beta_const_4_unit', ...
            'p_ref_4','p_ref_4_unit','u_parameterization_1D','u_TLU_4','u_TLU_4_unit','nu_TLU_2','nu_TLU_2_unit','k_TLU_2','k_TLU_2_unit'};
        record.fluid_settings=struct();
        for k=1:numel(fields),key=fields{k};record.fluid_settings.(key)=get_param(select,key);end
        build=fullfile(output_root,'component_build');pkg=fullfile(build,'+ecc_se_piston');mkdir(pkg);
        piston_src=fullfile(v,'simscape_SE_shared_piston','+ecc_se_piston','conservative_piston.ssc');
        load_src=fullfile(v,'simscape_inventory_ablation','+ecc_inventory','conservative_chamber.ssc');
        verify(load_src,plan.load_component_sha256);
        record.piston_source_sha256=file_hash(piston_src);record.load_source_sha256=file_hash(load_src);
        copyfile(piston_src,pkg);copyfile(load_src,pkg);
        cd(build);ssc_build('ecc_se_piston');addpath(build);load_system('ecc_se_piston_lib');
        lib_cleanup=onCleanup(@() close_system('ecc_se_piston_lib',0));cd(output_root);
        pblock=library_component('ecc_se_piston_lib','ecc_se_piston.conservative_piston');
        lblock=library_component('ecc_se_piston_lib','ecc_se_piston.conservative_chamber');
        model='ecc_SE_shared_piston_fixture';scratch='ecc_SE_piston_port_map';
        assert(~bdIsLoaded(model) && ~bdIsLoaded(scratch));new_system(model);new_system(scratch);
        model_cleanup=onCleanup(@() close_system(model,0));scratch_cleanup=onCleanup(@() close_system(scratch,0));
        load_system('fl_lib');load_system('nesl_utility');
        build_fixture(model,scratch,pblock,lblock,select,g,plan.initial_load_K);
        for k=1:numel(fields),key=fields{k};assert(strcmp(get_param([model '/Settings'],key),record.fluid_settings.(key)));end
        stop=10*plan.complete_cycles;
        for d=plan.time_steps_s(:).'
            set_param(model,'FixedStep',number(d),'StopTime',number(stop));
            set_param([model '/Solver'],'LocalSolverSampleTime',number(d));
            for j=1:size(plan.initial_chambers_K,1)
                name=sprintf('case_%d_%03dus',j,round(d*1e6));folder=fullfile(output_root,name);mkdir(folder);
                row=struct('name',name,'step_s',d,'duration_s',stop,'initial_chambers_K',plan.initial_chambers_K(j,:), ...
                    'completed',false,'failure','');
                set_param([model '/Piston'],'T_start_A',number(plan.initial_chambers_K(j,1)), ...
                    'T_start_B',number(plan.initial_chambers_K(j,2)));
                t=(0:round(stop/d))'*d;speed=stroke_speed(t,plan.ramp_s,g.peak_shaft_speed_mps);
                command=timeseries(speed,t); %#ok<NASGU>
                input=Simulink.SimulationInput(model).setVariable('SE_actuator_velocity',command);
                row.solver=solver_contract(model);assert(strcmp(row.solver.global_solver,'ode3') && strcmp(row.solver.local,'NE_BACKWARD_EULER_ADVANCER'));
                row.model_path=fullfile(folder,[model '.slx']);save_system(model,row.model_path);
                row.model_sha256=file_hash(row.model_path);
                timer=tic;
                try
                    out=sim(input.setModelParameter('CaptureErrors','on'));
                    row.wall_s=toc(timer);row.event=out.SimulationMetadata.ExecutionInfo.StopEvent;
                    assert(isempty(out.ErrorMessage),'%s',out.ErrorMessage);
                    assert(strcmp(row.event,'ReachedStopTime'),'Actual fixture did not finish its two cycles.');
                    assert(isequal(row.solver,solver_contract(model)),'The compiled execution settings changed.');
                    traces=read_fixture(out.simlog,model);
                    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
                    row.file=fullfile(folder,'fixture_observations.mat');save(row.file,'packet','-v7');
                    row.sha256=file_hash(row.file);row.completed=true;
                    clear out traces packet
                catch exception
                    row.wall_s=toc(timer);row.failure=getReport(exception,'extended','hyperlinks','off');
                    write_json(fullfile(folder,'FAILED_DO_NOT_PROPAGATE.json'),row);
                end
                record.cases{end+1}=row;
            end
        end
        verify(root_slx,root_sha);verify(frozen,plan.source_model_sha256);
        record.collection_complete=all(cellfun(@(r)r.completed,record.cases)) && numel(record.cases)==4;
        clear scratch_cleanup model_cleanup lib_cleanup source_cleanup
    catch exception
        record.failure=getReport(exception,'extended','hyperlinks','off');
    end
    path_out=fullfile(output_root,'piston_fixture_execution.json');write_json(path_out,record);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('collection_complete',record.collection_complete, ...
        'completed_cases',sum(cellfun(@(r)r.completed,record.cases)),'path',path_out,'sha256',file_hash(path_out), ...
        'failure',record.failure)));
    assert(record.collection_complete,'HeatDriveECC:SEPistonFixtureIncomplete','%s',record.failure);
end

function build_fixture(model,scratch,piston,load_block,liquid,g,t0)
    p=[model '/Piston']; b=[model '/ResistiveStock']; velocity=[model '/Drive'];
    add_block(piston,p,'piston_area',number(g.piston_area_m2),'dead_volume',number(g.dead_volume_m3), ...
        'stroke',number(g.stroke_m),'port_area',number(g.area_m2),'p_start',number(g.initial_pressure_MPa));
    add_block(load_block,b,'volume',number(g.void_m3),'area',number(g.area_m2),'Dh',number(g.Dh_m), ...
        'length',number(g.length_m),'convection_length',number(.5*g.length_m),'friction_scale','1', ...
        'p_I_specify','on','p_I_priority','High','p_I',number(g.initial_pressure_MPa),'p_I_unit','MPa', ...
        'T_I_specify','on','T_I_priority','High','T_I',number(t0),'T_I_unit','K');
    add_block(liquid,[model '/Settings']);add_block('nesl_utility/Solver Configuration',[model '/Solver']);
    add_block(sprintf('fl_lib/Mechanical/Mechanical Sources/Ideal Translational\nVelocity Source'),velocity);
    reference=[model '/MechanicalReference'];
    add_block(sprintf('fl_lib/Mechanical/Translational Elements/Mechanical\nTranslational\nReference'),reference);
    assert(strcmp(get_param(velocity,'SourceFile'),'foundation.mechanical.sources.velocity'));
    simscape.addConnection(p,'R',velocity,'R');simscape.addConnection(p,'C',velocity,'C');
    simscape.addConnection(p,'C',reference,only_port(reference));
    simscape.addConnection(p,'A',b,'A');simscape.addConnection(p,'B',b,'B');
    simscape.addConnection(p,'A',[model '/Solver'],only_port([model '/Solver']));
    simscape.addConnection(p,'A',[model '/Settings'],only_port([model '/Settings']));
    add_block('simulink/Sources/From Workspace',[model '/Command'],'VariableName','SE_actuator_velocity', ...
        'Interpolate','on','OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',[model '/VelocityPS'],'Unit','m/s','FilteringAndDerivatives','zero');
    add_line(model,'Command/1','VelocityPS/1');connect_signal(model,scratch,[model '/VelocityPS'],velocity);
    ref=[model '/ThermalReference'];add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference',ref);
    add_block('simulink/Sources/Constant',[model '/ZeroHeat'],'Value','0');
    add_block('nesl_utility/Simulink-PS Converter',[model '/ZeroPS'],'Unit','W');add_line(model,'ZeroHeat/1','ZeroPS/1');
    for k=1:3
        blocks={p,p,b};ports={'HA','HB','H'};zero=[model sprintf('/ZeroHeat%d',k)];
        add_block('fl_lib/Thermal/Thermal Sources/Controlled Heat Flow Rate Source',zero);
        simscape.addConnection(blocks{k},ports{k},zero,'A');simscape.addConnection(zero,'B',ref,only_port(ref));
        connect_signal(model,scratch,[model '/ZeroPS'],zero);
    end
    set_param([model '/Solver'],'UseLocalSolver','on','LocalSolverChoice','NE_BACKWARD_EULER_ADVANCER', ...
        'LocalSolverSampleTime','.001','ConsistencyTolSource','LOCAL','ConsistencyAbsTol','1e-12', ...
        'ConsistencyRelTol','1e-9','ResidualTolerance','1e-12');
    set_param(model,'Solver','ode3','FixedStep','.001','StartTime','0','StopTime','20', ...
        'RelTol','1e-9','AbsTol','1e-12','SimulationMode','normal','SimscapeLogType','all', ...
        'SimscapeLogName','simlog','SimscapeLogLimitData','off','SimscapeLogToSDI','off', ...
        'ReturnWorkspaceOutputs','on','SaveTime','off','SaveOutput','off','LoadInitialState','off', ...
        'SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
end

function connect_signal(model,scratch,source,destination)
    map=Map_HeatDriveECC_PhysicalPortHandles(destination,scratch);
    input=map(cellfun(@(r) strcmp(r.name,'S'),map));assert(isscalar(input));
    ports=get_param(source,'PortHandles');assert(isscalar(ports.RConn));
    add_line(model,ports.RConn(1),input{1}.handle,'autorouting','on');
end

function data=stroke_speed(t,ramp,peak)
    a=mod(t,10)-3.5;b=mod(t,10)-8.5;
    envelope=@(x) max(0,min(1,min(x/ramp,(1.5-x)/ramp)));
    data=peak*(envelope(a)-envelope(b));
end

function traces=read_fixture(log,model)
    groups={'Piston','ResistiveStock','Drive'};
    fields={{'x','v','effort','p_A','p_B','T_A','T_B','volume_A','volume_B','rho_A','rho_B','u_A','u_B', ...
        'stored_mass_A','stored_mass_B','stored_energy_A','stored_energy_B','mdot_A','mdot_B','Phi_A','Phi_B', ...
        'Q_A','Q_B','work_A','work_B','face_rho_A','face_rho_B'}, ...
        {'p_I','T_I','rho_I','u_I','stored_mass','stored_energy','mdot_A','mdot_B','Phi_A','Phi_B','Q_H', ...
        'pressure_loss_A','pressure_loss_B'},{'f','v'}};
    traces={};
    for i=1:numel(groups)
        path=[model '/' groups{i}];node=simscape.logging.findNode(log,path);assert(~isempty(node));
        for name=fields{i}
            key=name{1};[t,y,unit]=Read_HeatDriveECC_NativeSeries(node.child(key));
            assert(~isempty(t) && size(y,2)==1 && all(isfinite(y)));
            traces{end+1}=struct('block_path',path,'state_name',key,'unit',unit,'time_s',t(:),'values',y,'channel_count',1); %#ok<AGROW>
        end
    end
end

function r=solver_contract(model)
    solver=[model '/Solver'];r=struct('global_solver',get_param(model,'Solver'),'type',get_param(model,'SolverType'), ...
        'mode',get_param(model,'SimulationMode'),'step',get_param(model,'FixedStep'),'local',get_param(solver,'LocalSolverChoice'), ...
        'local_step',get_param(solver,'LocalSolverSampleTime'),'local_enabled',get_param(solver,'UseLocalSolver'), ...
        'consistency',get_param(solver,'ConsistencyTolSource'),'abs',get_param(solver,'ConsistencyAbsTol'), ...
        'rel',get_param(solver,'ConsistencyRelTol'),'residual',get_param(solver,'ResidualTolerance'));
end
function name=only_port(block),p=simscape.connectionPortProperties(block);assert(isscalar(p));name=p.Name;end
function b=library_component(lib,source)
    c=setdiff(find_system(lib,'SearchDepth',1,'Type','Block'),{lib});
    selected=c(cellfun(@(n)strcmp(get_param(n,'SourceFile'),source),c));assert(isscalar(selected));b=selected{1};
end
function v=number(x),v=num2str(x,17);end
function verify(file,digest),assert(strcmp(file_hash(file),digest),'Changed fixture input: %s',file);end
function h=file_hash(file)
    f=fopen(file,'rb');assert(f>=0);cleanup=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(file,row)
    assert(~isfile(file));f=fopen(file,'w','n','UTF-8');assert(f>=0);cleanup=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(row,'PrettyPrint',true));
end
function restore_path(folder,prev),cd(folder);path(prev);end
