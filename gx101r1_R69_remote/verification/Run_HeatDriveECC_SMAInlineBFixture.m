function record=Run_HeatDriveECC_SMAInlineBFixture(repo,registration,digest,folder)
% Measure a new component, never restore or save any operating point.
    assert(~isfolder(folder),'Use a new fixture output root.');
    plan=read_verified(registration,digest);
    assert(strcmp(plan.schema,'ecc_sma_inline_B_native_fixture_registration_v1') && ...
        ~plan.coupled_model_armed && ~plan.operating_point_eligible && ~plan.production_recovery_allowed);
    assert(strcmp(version('-release'),'2025b') && isequal(plan.steps_s(:).',[.001 .0005]) && ...
        plan.duration_s==2 && numel(plan.cases)==2);
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    old_pwd=pwd;old_path=path;cleanup_path=onCleanup(@() restore_path(old_pwd,old_path));
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));
    cleanup_diary=onCleanup(@() diary('off'));
    old_gen=Simulink.fileGenControl('getConfig');
    cleanup_gen=onCleanup(@() Simulink.fileGenControl('setConfig','config',old_gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    record=struct('schema','ecc_sma_inline_B_native_fixture_execution_v1','registration_sha256',digest, ...
        'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'MATLAB_release',version('-release'),'pid',feature('getpid'), ...
        'cases',{{}},'simulation_calls',0,'collection_complete',false,'failure','', ...
        'source_OP_loaded_or_saved',false,'full_network_simulated',false, ...
        'legacy_side_inventory_reallocated',false,'production_recovery_allowed',false,'table4_eligible',false);
    try
        [geometry,ref]=read_geometry(repo,plan);
        record.geometry=geometry;
        record.reference_execution_sha256=plan.reference_execution_sha256;
        record.reference_model_sha256=ref.model_sha256;
        record.protected_model_sha256=ref.protected_model_sha256;
        frozen=ref.model_path;verify(frozen,ref.model_sha256);
        protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');verify(protected,ref.protected_model_sha256);
        [~,original]=fileparts(frozen);assert(~bdIsLoaded(original));load_system(frozen);
        cleanup_original=onCleanup(@() close_system(original,0));
        settings=[original '/SMA_ThermalLiquidSettings'];
        assert(strcmp(get_param(settings,'SourceFile'),'foundation.thermal_liquid.utilities.thermal_liquid_settings'));
        load_system('nesl_utility');
        source_solver=sprintf('%s/Solver\nConfiguration',original);
        link=regexprep(get_param(source_solver,'ReferenceBlock'),'\s+',' ');
        assert(strcmp(link,'nesl_utility/Solver Configuration'),'Unexpected solver library reference: %s',link);
        record.fluid_settings=actual_settings(settings,ref);
        build=fullfile(folder,'component_build');pkg=fullfile(build,'+ecc_sma_inline');mkdir(pkg);
        component=fullfile(repo,'verification','simscape_SMA_inline','+ecc_sma_inline','passive_inline_chamber.ssc');
        record.component_source_sha256=file_hash(component);
        copyfile(component,pkg);verify(fullfile(pkg,'passive_inline_chamber.ssc'),record.component_source_sha256);
        addpath(build);cd(build);ssc_build('ecc_sma_inline');cd(folder);
        load_system('ecc_sma_inline_lib');cleanup_library=onCleanup(@() close_system('ecc_sma_inline_lib',0));
        blocks=find_system('ecc_sma_inline_lib','SearchDepth',1,'Type','Block');
        % Select by the actual component identity, not its display name.
        candidates=setdiff(blocks,{'ecc_sma_inline_lib'});
        component=candidates(cellfun(@(b) strcmp(get_param(b,'SourceFile'), ...
            'ecc_sma_inline.passive_inline_chamber'),candidates));
        assert(isscalar(component));
        model='ecc_SMA_inline_B_fixture';scratch='ecc_SMA_inline_port_map';
        assert(~bdIsLoaded(model) && ~bdIsLoaded(scratch));new_system(model);new_system(scratch);
        cleanup_model=onCleanup(@() close_system(model,0));cleanup_scratch=onCleanup(@() close_system(scratch,0));
        load_system('fl_lib');load_system('nesl_utility');
        assemble(model,scratch,component{1},settings,source_solver,geometry,ref.execution_numerics,plan.duration_s);
        assert(isequaln(actual_settings([model '/Settings'],ref),record.fluid_settings));
        record.fixture_template_path=fullfile(folder,[model '.slx']);save_system(model,record.fixture_template_path);
        record.fixture_template_sha256=file_hash(record.fixture_template_path);
        for d=plan.steps_s(:).'
            set_param(model,'FixedStep',num(d));set_param([model '/Solver'],'LocalSolverSampleTime',num(d));
            for j=1:numel(plan.cases)
                design=plan.cases(j);case_id=sprintf('%s_%04dus',design.name,round(d*1e6));
                temps=design.reservoir_AB_K(:).';assert(numel(temps)==2 && temps(1)==geometry.T_reference_K);
                for k=1:2
                    side=char(64+k);
                    set_param([model '/Reservoir_' side],'reservoir_temperature',num(temps(k)),'reservoir_temperature_unit','K');
                end
                t=(0:round(plan.duration_s/d))'*d;forcing=commands(plan,geometry,t);
                names={'fixture_mass_A','fixture_mass_B','fixture_heat'};
                input=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on');
                for k=1:3,input=input.setVariable(names{k},timeseries(forcing(:,k),t));end
                actual=check_numerics(model,ref.execution_numerics,d);
                fprintf('SCIENTIFIC_SEGMENT_START %s (%d points)\n',case_id,numel(t));
                record.simulation_calls=record.simulation_calls+1;timer=tic;out=sim(input);
                row=struct('name',case_id,'temperature_case',design.name,'step_s',d,'duration_s',plan.duration_s, ...
                    'reservoir_AB_K',temps,'sim_wall_s',toc(timer),'event',out.SimulationMetadata.ExecutionInfo.StopEvent, ...
                    'failure',out.ErrorMessage,'solver_witness',actual,'completed',false);
                record.cases{end+1}=row;
                assert(strcmp(row.event,'ReachedStopTime') && isempty(row.failure),'%s',row.failure);
                assert(isequaln(actual,check_numerics(model,ref.execution_numerics,d)));
                [traces,issues]=capture(out.simlog,model);
                if ~isempty(traces)
                    packet=Pack_HeatDriveECC_TraceColumns(traces); %#ok<NASGU>
                    row.packet_path=fullfile(folder,[case_id '_observations.mat']);assert(~isfile(row.packet_path));
                    save(row.packet_path,'packet','-v7');row.packet_sha256=file_hash(row.packet_path);
                end
                row.trace_count=numel(traces);row.capture_issues=issues;row.completed=isempty(issues);record.cases{end}=row;
                assert(row.completed,'HeatDriveECC:SMAInlineBCapture','%s',strjoin(issues,newline));
                clear out traces packet
            end
        end
        verify(frozen,ref.model_sha256);verify(protected,ref.protected_model_sha256);
        record.collection_complete=numel(record.cases)==4 && all(cellfun(@(x)x.completed,record.cases));
        clear cleanup_scratch cleanup_model cleanup_library cleanup_original
    catch problem
        record.failure=getReport(problem,'extended','hyperlinks','off');
    end
    output=fullfile(folder,'inline_B_fixture_execution.json');
    assert(~isfile(output));f=fopen(output,'w','n','UTF-8');assert(f>=0);close_file=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(record,'PrettyPrint',true));clear close_file
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('file',output,'sha256',file_hash(output), ...
        'collection_complete',record.collection_complete,'failure',record.failure)));
    assert(record.collection_complete,'HeatDriveECC:SMAInlineBFixtureIncomplete','%s',record.failure);
end

function [g,ref]=read_geometry(repo,p)
    ref=read_verified(fullfile(repo,p.reference_execution_relative_path),p.reference_execution_sha256);
    b=read_verified(fullfile(repo,p.boundary_relative_path),p.boundary_sha256);
    c=read_verified(fullfile(repo,p.inline_relative_path),p.inline_sha256);
    design=read_verified(fullfile(repo,p.historical_compensator_design_relative_path),p.historical_compensator_design_sha256);
    r=read_verified(b.review_C28.path,b.review_C28.sha256);
    assert(strcmp(r.schema,'ecc_se_native_disk_advance_cycle_readback_v1') && r.completed_cycle==28 && ...
        ~r.rejected_diagnostic && ~r.production_recovery_allowed && c.site_solutions.B.shared_positive_volume_interval_found && ...
        strcmp(c.source.sha256,p.boundary_sha256) && ~c.scope.model_changed && ~c.scope.full_thermal_cycle_solved && ...
        strcmp(b.original_model.sha256,ref.model_sha256));
    name=b.geometry.chambers_at_pump_AB{2};
    cv=ref.control_volumes.storage_blocks;if isstruct(cv),cv=num2cell(cv);end
    pick=cv(cellfun(@(b)strcmp(b.block_path,name),cv));assert(isscalar(pick));rec=pick{1};
    assert(strcmp(rec.mask_type,'Endpoint Chamber'));
    vol=rec.mask_parameters.volume;area=rec.mask_parameters.area;
    assert(strcmp(vol.unit,'m^3') && strcmp(area.unit,'m^2') && vol.value==b.geometry.chamber_volumes_m3(2));
    x=ref.retained_public_targets;
    cold=x(strcmp({x.block_path},name) & strcmp({x.state_name},'T_I'));
    assert(isscalar(cold) && strcmp(cold.unit,'K') && strcmp(cold.priority,'High') && cold.value==393.15);
    w=ref.packets.storage;verify(w.path,w.sha256);y=load(w.path,'packet');raw=rows(y.packet.rows);
    rho=raw(strcmp({raw.block_path},name) & strcmp({raw.state_name},'rho_I'));
    assert(isscalar(rho) && strcmp(rho.unit,'kg/m^3') && rho.values(1)>0 && rho.channel_count==1);
    assert(y.packet.time_grids{rho.grid_index}.time_s(1)==0);
    k=design.compensator;initial_p=k.p_environment_Pa+k.initial_mass_kg*k.gravity_m_s2/k.tank_area_m2;
    pressure_box=b.C28.original_pressure_box_Pa(:).';
    dv=1e-6*c.site_solutions.B.witnesses.C28.moving_volume_swing_mL;
    margin=min(initial_p-pressure_box(1),pressure_box(2)-initial_p)/2;
    compliance=dv/margin;
    assert(dv>0 && margin>0 && compliance>c.site_solutions.B.shared_minimum_mL_MPa*1e-12 && ...
        compliance<c.site_solutions.B.exclusive_above_mL_MPa*1e-12);
    rates=r.observed_mechanism_and_design.settled_flow;
    mean_flow=min([rates([1 3]).settled_mean_abs_kg_s]);
    assert(mean_flow>0 && all([rates([1 3]).local_flow_gate_pass]));
    g=struct('original_pressure_box_Pa',pressure_box,'T_reference_K',cold.value, ...
        'p_reference_Pa',initial_p,'nominal_volume_m3',vol.value,'area_m2',area.value, ...
        'original_required_stroke_m3',dv,'probe_pressure_allowance_Pa',margin, ...
        'compliance_m3_Pa',compliance,'native_cold_density_kg_m3',rho.values(1), ...
        'mass_lobe_area_kg',dv*rho.values(1),'throughput_kg_s',mean_flow, ...
        'historical_buffer_mass_elsewhere_kg',k.initial_mass_kg, ...
        'historical_buffer_capacity_elsewhere_J_K',k.preserved_reference_auxiliary_capacity_J_K, ...
        'legacy_buffer_in_this_fixture',false);
end

function x=rows(x),if iscell(x),x=[x{:}];end,end

function record=actual_settings(block,ref)
    q=rows(ref.control_volumes.settings_tables);
    sma=q(endsWith({q.block_path},'/SMA_ThermalLiquidSettings'));assert(isscalar(sma));
    names=fieldnames(sma.parameters);record=struct();
    for k=1:numel(names)
        key=names{k};raw=get_param(block,key);assert(isequal(raw,sma.parameters.(key)),'Changed SMA property setting: %s',key);
        record.(key)=raw;
    end
    for key={'nu_TLU_2','nu_TLU_2_unit','k_TLU_2','k_TLU_2_unit','p_atm','p_atm_unit'}
        record.(key{1})=get_param(block,key{1});
    end
end

function assemble(model,scratch,source,liquid,solver,g,n,stop)
    c=[model '/Chamber'];add_block(source,c,'nominal_volume',num(g.nominal_volume_m3),'nominal_volume_unit','m^3', ...
        'port_area',num(g.area_m2),'port_area_unit','m^2','compliance',num(g.compliance_m3_Pa),'compliance_unit','m^3/Pa', ...
        'p_reference',num(g.p_reference_Pa),'p_reference_unit','Pa','T_reference',num(g.T_reference_K),'T_reference_unit','K');
    add_block(liquid,[model '/Settings']);add_block(solver,[model '/Solver']);
    simscape.addConnection(c,'A',[model '/Settings'],only_port([model '/Settings']));
    simscape.addConnection(c,'A',[model '/Solver'],only_port([model '/Solver']));
    for k=1:2
        side=char(64+k);flow=[model '/Flow_' side];res=[model '/Reservoir_' side];
        add_block('fl_lib/Thermal Liquid/Sources/Flow Rate Source (TL)',flow, ...
            'source_type','foundation.enum.constant_controlled.controlled', ...
            'flow_type','foundation.enum.mass_volumetric_flow.mass', ...
            'power_spec','foundation.enum.power_spec.none','area',num(g.area_m2),'area_unit','m^2');
        add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)',res, ...
            'pressure_spec','foundation.enum.pressure_spec.specified', ...
            'reservoir_pressure',num(g.p_reference_Pa),'reservoir_pressure_unit','Pa', ...
            'reservoir_temperature',num(g.T_reference_K),'reservoir_temperature_unit','K', ...
            'area',num(g.area_m2),'area_unit','m^2');
        simscape.addConnection(res,'A',flow,'A');simscape.addConnection(flow,'B',c,side);
        drive(model,scratch,['fixture_mass_' side],'kg/s',flow,'M');
    end
    h=[model '/Heat'];ref=[model '/ThermalReference'];
    add_block('fl_lib/Thermal/Thermal Sources/Controlled Heat Flow Rate Source',h);
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference',ref);
    simscape.addConnection(ref,only_port(ref),h,'A');simscape.addConnection(h,'B',c,'H');
    drive(model,scratch,'fixture_heat','W',h,'S');
    set_param(model,'Solver',n.global_Solver,'FixedStep',n.global_FixedStep,'RelTol',n.global_RelTol,'AbsTol',n.global_AbsTol, ...
        'StopTime',num(stop),'StartTime','0','SimulationMode','normal','SimscapeLogType','all','SimscapeLogName','simlog', ...
        'SimscapeLogLimitData','off','SimscapeLogToSDI','off','ReturnWorkspaceOutputs','on','SaveTime','off', ...
        'SaveOutput','off','LoadInitialState','off','SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
end

function drive(model,scratch,name,unit,block,port)
    cmd=[model '/' name];ps=[cmd '_PS'];
    add_block('simulink/Sources/From Workspace',cmd,'VariableName',name,'Interpolate','on','OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',ps,'Unit',unit,'FilteringAndDerivatives','zero');
    add_line(model,[name '/1'],[name '_PS/1']);q=get_param(ps,'PortHandles');
    m=Map_HeatDriveECC_PhysicalPortHandles(block,scratch);sel=m(cellfun(@(r)strcmp(r.name,port),m));assert(isscalar(sel));
    add_line(model,q.RConn(1),sel{1}.handle,'autorouting','on');
end

function y=commands(p,g,t)
    shape=@(x,d) max(0,min(1,min(x/p.ramp_s,(d-x)/p.ramp_s)));
    mass=shape(t-p.mass_lobes_start_s(:).',p.mass_lobe_duration_s);
    heat=shape(t-p.heat_lobes_start_s(:).',p.heat_lobe_duration_s);
    through=g.throughput_kg_s*(mass*[1;1;-1;-1]);
    net=g.mass_lobe_area_kg/(p.mass_lobe_duration_s-p.ramp_s)*(mass*[1;-1;-1;1]);
    y=[through+net/2,-through+net/2,p.heat_peak_W*(heat*[1;-1])];
end

function r=check_numerics(model,r,d)
    keys=fieldnames(r);
    for j=1:numel(keys)
        key=keys{j};
        if startsWith(key,'global_'),actual=get_param(model,key(8:end));
        else,actual=get_param([model '/Solver'],key);end
        expected=r.(key);
        if strcmp(key,'LocalSolverSampleTime') || strcmp(key,'global_FixedStep')
            assert(str2double(actual)==d);
        else
            assert(strcmp(actual,expected),'Changed native solver setting %s',key);
        end
        r.(key)=actual;
    end
    for n={'LoadInitialState','SaveState','SaveFinalState','SaveOperatingPoint'},assert(strcmp(get_param(model,n{1}),'off'));end
end

function [traces,issues]=capture(log,model)
    groups={'Chamber','Flow_A','Flow_B','Reservoir_A','Reservoir_B'};
    cv={'p_I','T_I','rho_I','u_I','volume','wall_offset','stored_mass','fluid_energy','wall_load_energy', ...
        'stored_energy','mdot_A','mdot_B','Phi_A','Phi_B','Q_H'};
    flow={'mdot_A','mdot_B','Phi_A','Phi_B','power'};res={'mdot_A','Phi_A','T_I','p_I'};
    names={cv,flow,flow,res,res};traces={};issues={};
    for j=1:numel(groups)
        p=[model '/' groups{j}];n=simscape.logging.findNode(log,p);
        if isempty(n)
            issues{end+1}=sprintf('%s: missing logged block',p); %#ok<AGROW>
            continue
        end
        for v=names{j}
            key=v{1};
            try
                [t,y,u]=Read_HeatDriveECC_NativeSeries(n.child(key));
                assert(~isempty(t) && size(y,2)==1 && all(isfinite(y)) && ...
                    all(isfinite(t)) && all(diff(t)>=0),'Expected a finite scalar trace on an ordered native clock.');
                traces{end+1}=struct('block_path',p,'state_name',key,'time_s',t(:),'values',y,'unit',u,'channel_count',1); %#ok<AGROW>
            catch problem
                issues{end+1}=sprintf('%s/%s: %s',p,key,problem.message); %#ok<AGROW>
            end
        end
    end
end

function s=read_verified(path,d),verify(path,d);s=jsondecode(fileread(path));end
function verify(path,d),assert(strcmp(file_hash(path),d),'Changed fixture input: %s',path);end
function s=only_port(p),a=simscape.connectionPortProperties(p);assert(isscalar(a));s=a.Name;end
function s=num(x),s=num2str(x,'%.17g');end
function restore_path(p,n),cd(p);path(n);end
function h=file_hash(path)
    f=fopen(path,'rb');assert(f>=0);cleanup=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
