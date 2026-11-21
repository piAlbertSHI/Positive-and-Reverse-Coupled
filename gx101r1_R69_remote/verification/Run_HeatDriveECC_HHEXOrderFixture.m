function run=Run_HeatDriveECC_HHEXOrderFixture(repo,registration,digest,binding,binding_sha,folder)
% Matched, independent open circuits. Import boundary waveforms, never a state.
    assert(strcmp(version('-release'),'2025b') && ~isfolder(folder));
    reg=read_verified(registration,digest);b=read_verified(binding,binding_sha);
    wrap_pair=strcmp(reg.schema,'ecc_sma_hhex_pipe_wrap_fixture_v1');
    load_wall=strcmp(reg.schema,'ecc_sma_hhex_load_exterior_factorial_v1');
    bundle=strcmp(reg.schema,'ecc_sma_hhex_finite_parallel_fixture_v1');
    pair=wrap_pair || load_wall || bundle || strcmp(reg.schema,'ecc_sma_hhex_order_fixture_v2_valve_pair');
    assert((pair || strcmp(reg.schema,'ecc_sma_hhex_order_fixture_v1')) && ~reg.production_recovery_allowed && ...
        ~reg.table4_eligible && strcmp(b.schema,'ecc_sma_hhex_order_bound_inputs_v1') && ...
        strcmp(b.registration.sha256,digest) && isequal(reg.steps_s(:).',[.001 .0005]));
    old=pwd;oldpath=path;v=fullfile(repo,'verification');
    path_clean=onCleanup(@() restore(old,oldpath));addpath(repo,v);
    [code,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(code==0);
    mkdir(folder);cd(folder);diary(fullfile(folder,'matlab_diary.log'));
    diary_clean=onCleanup(@() diary('off'));
    gen=Simulink.fileGenControl('getConfig');
    gen_clean=onCleanup(@() Simulink.fileGenControl('setConfig','config',gen));
    Simulink.fileGenControl('set','CacheFolder',fullfile(folder,'cache'), ...
        'CodeGenFolder',fullfile(folder,'codegen'),'createDir',true);
    run=struct('schema','ecc_sma_hhex_order_execution_v1','registration_sha256',digest,'binding_sha256',binding_sha, ...
        'execution_commit',strtrim(commit),'producer_sha256',file_hash([mfilename('fullpath') '.m']), ...
        'pid',feature('getpid'),'runs',{{}},'simulation_calls',0,'collection_complete',false, ...
        'source_OP_loaded_or_saved',false,'full_network_simulated',false,'production_recovery_allowed',false, ...
        'Table4_eligible',false,'failure','');
    try
        d=record(b.design);ref=read_verified(fullfile(repo,d.reference.path),d.reference.sha256);
        spec=read_verified(fullfile(repo,d.native_program.path),d.native_program.sha256);
        protected=fullfile(repo,'heatdrive_ecc_coupled_se21.slx');
        verify(protected,ref.protected_model_sha256);verify(b.reference_model.path,b.reference_model.sha256);
        verify(b.library.path,b.library.sha256);addpath(fileparts(b.library.path));load_system(b.library.path);
        Load_HeatDriveECC_SMARoutedRuntime(v,spec,ref,b.reference_model.path,folder);
        addpath(fileparts(b.reference_model.path),'-begin');
        [~,source]=fileparts(b.reference_model.path);assert(~bdIsLoaded(source));load_system(b.reference_model.path);
        source_clean=onCleanup(@() close_system(source,0));
        assert(strcmpi(get_param(source,'FileName'),char(java.io.File(b.reference_model.path).getCanonicalPath())));
        pipe=b.source_pipe.block_path;link=b.source_link;stock=b.stock.block_path;
        assert(strcmp(get_param(pipe,'SourceFile'),'foundation.thermal_liquid.elements.pipe') && ...
            strcmp(get_param(link,'SourceFile'),'foundation.thermal.elements.conduction') && ...
            strcmp(get_param(stock,'SourceFile'),'ecc_sma_routed.routed_inventory'));
        src=struct('pipe',pipe,'link',link,'stock',stock,'settings',[source '/SMA_ThermalLiquidSettings'], ...
            'solver',sprintf('%s/Solver\nConfiguration',source));
        if pair
            valve=reg.outlet_valve;
            assert(strcmp(get_param(valve.block_path,'SourceFile'),'fluids.thermal_liquid.valves.flow_coefficient_valve'));
            src.valve=valve.block_path;
            w=evalin('base',valve.original_command);
            assert(isa(w,'timeseries') && size(w.Data,1)==numel(w.Time) && size(w.Data,2)==6);
            run.V6_source_command_sha256=command_hash(w);
            assert(strcmp(run.V6_source_command_sha256,b.source_valve_command_sha256));
            y=interp1(w.Time(:),w.Data(:,valve.column_one_based),valve.original_time_s+[-.1 0 .1]);
            assert(all(y==y(2)) && y(2)>0 && y(2)<=1,'Require a measured settled valve aperture.');
            run.V6_fixed_observed_opening=y(2);
        end
        model='ecc_SMA_HHEX_order_fixture';assert(~bdIsLoaded(model));new_system(model);
        cleanup_model=onCleanup(@() close_system(model,0));
        load_system('fl_lib');load_system('nesl_utility');
        stop=reg.period_s*reg.periods;
        if bundle
            assert(reg.period_s==10 && reg.periods==3 && ...
                isequal({reg.arms.name},{'BundleLocked','BundleFinite'}) && ...
                isequal({reg.arms.load_case},{'C3','C3'}) && ...
                isequal([reg.arms.finite_sink],[false true]) && ...
                ~any([reg.arms.ideal_exterior]) && all([reg.arms.cells]==1) && ...
                ~any([reg.arms.stock_upstream]));
            sizing=record(reg.screen);
            assert(sizing.screening_only && ~sizing.native_component_pass && ...
                all([reg.arms.bundle_channels]==sizing.selected.channels) && ...
                all([reg.arms.bundle_diameter_m]==sizing.selected.diameter_m) && ...
                all([reg.arms.bundle_laminar_Nu]==sizing.new_laminar_Nu));
            parent=get_param(link,'Parent');
            src.sink=[parent '/HotSinkMass'];src.ambient=[parent '/AmbientTempSource'];
            src.sink_link=[parent '/HotSinkAmbientLink'];
        elseif load_wall
            assert(reg.period_s==10 && reg.periods==3 && ...
                isequal({reg.arms.name},{'C3Wall','C3Direct','C2Wall','C2Direct'}) && ...
                isequal({reg.arms.load_case},{'C3','C3','C2','C2'}) && ...
                isequal([reg.arms.ideal_exterior],[false true false true]) && ...
                all([reg.arms.cells]==1) && ~any([reg.arms.stock_upstream]));
        elseif wrap_pair
            assert(reg.period_s==10 && reg.periods==3 && ...
                isequal({reg.arms.name},{'Downstream','Wrap'}) && ...
                all([reg.arms.cells]==1) && ~any([reg.arms.stock_upstream]) && ...
                isequal([reg.arms.pipe_wrap],[false true]));
        else
            assert(stop==25);
        end
        cfg=ref.execution_numerics;
        for arm=reg.arms(:).'
            [port,witness,thermal]=assemble(model,arm,b.stock,src);
            run.reservoir_temperature_input_names.(arm.name)=port;
            if wrap_pair || load_wall || bundle,run.geometry.(arm.name)=witness;end
            if bundle && arm.finite_sink,run.finite_sink=thermal;end
        end
        set_param(model,'Solver',cfg.global_Solver,'FixedStep',cfg.global_FixedStep, ...
            'RelTol',cfg.global_RelTol,'AbsTol',cfg.global_AbsTol,'StartTime','0','StopTime',num(stop), ...
            'SimulationMode','normal','SimscapeLogType','all','SimscapeLogName','simlog','SimscapeLogLimitData','off', ...
            'SimscapeLogToSDI','off','ReturnWorkspaceOutputs','on','SaveTime','off','SaveOutput','off', ...
            'LoadInitialState','off','SaveState','off','SaveFinalState','off','SaveOperatingPoint','off');
        file=fullfile(folder,[model '.slx']);save_system(model,file);
        run.fixture_model=struct('path',file,'sha256',file_hash(file));
        file=fullfile(folder,'fixture_tl.json');write_json(file,Export_HeatDriveECC_TLConnectivity(model));
        run.tl=struct('path',file,'sha256',file_hash(file));
        file=fullfile(folder,'fixture_thermal.json');
        write_json(file,Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal'));
        run.thermal=struct('path',file,'sha256',file_hash(file));
        verify(b.forcing.path,b.forcing.sha256);data=load(b.forcing.path,'time_s','commands');
        ticks=round(stop/.001);
        names={'fixture_flow','fixture_inlet_T','fixture_wall_T'};
        if load_wall || bundle
            names={'fixture_flow','fixture_inlet_C3_T','fixture_inlet_C2_T','fixture_wall_T'};
            assert(data.commands(1,1)==0 && data.commands(1,2)==data.commands(1,3));
        end
        if bundle,names{end+1}='fixture_SE_wall_Q_W';end
        t=data.time_s(:);assert(isequal(t,(0:ticks)'*.001) && isequal(size(data.commands),[ticks+1 numel(names)]) && ...
            all(isfinite(data.commands),'all') && min(data.commands(:,1))>=0);
        run.forcing=b.forcing;run.arms=reg.arms;
        for step=reg.steps_s(:).'
            set_param(model,'FixedStep',num(step));
            for arm=reg.arms(:).'
                set_param([model '/' arm.name '_Solver'],'LocalSolverSampleTime',num(step));
            end
            numerics=check_solver(model,cfg,reg.arms,step);
            input=Simulink.SimulationInput(model).setModelParameter('CaptureErrors','on');
            for k=1:numel(names),input=input.setVariable(names{k},timeseries(data.commands(:,k),t));end
            if pair
                input=input.setVariable('fixture_valve_opening',timeseries(repmat(run.V6_fixed_observed_opening,size(t)),t));
            end
            step_id=sprintf('%04dus',round(step*1e6));
            fprintf('SCIENTIFIC_SEGMENT_START matched_HHEX_order_%s %.1f seconds\n',step_id,stop);
            run.simulation_calls=run.simulation_calls+1;
            started=tic;out=sim(input);
            r=struct('step_s',step,'sim_wall_s',toc(started),'solver_event',out.SimulationMetadata.ExecutionInfo.StopEvent, ...
                'solver_witness',numerics,'sim_error',out.ErrorMessage,'completed',false);
            run.runs{end+1}=r;
            assert(strcmp(r.solver_event,'ReachedStopTime') && isempty(r.sim_error),'%s',r.sim_error);
            packet=Pack_HeatDriveECC_TraceColumns(capture(out,model,reg.arms));
            file=fullfile(folder,[step_id '_observations.mat']);assert(~isfile(file));save(file,'packet','-v7');
            r.packet=struct('path',file,'sha256',file_hash(file),'columns',numel(packet.rows));
            r.completed=true;run.runs{end}=r;clear out packet
        end
        verify(protected,ref.protected_model_sha256);verify(b.reference_model.path,b.reference_model.sha256);
        verify(b.library.path,b.library.sha256);verify(b.forcing.path,b.forcing.sha256);
        run.collection_complete=true;
    catch problem
        run.failure=getReport(problem,'extended','hyperlinks','off');
    end
    p=fullfile(folder,'execution.json');write_json(p,run);
    fprintf('FINAL_JSON=%s\n',jsonencode(struct('path',p,'sha256',file_hash(p), ...
        'collection_complete',run.collection_complete,'failure',run.failure)));
    assert(run.collection_complete,'HeatDriveECC:HHEXFixtureIncomplete','%s',run.failure);
end

function [temp_port,witness,thermal]=assemble(model,arm,g,src)
    p=[model '/' arm.name '_'];n=arm.cells;
    cp=@(b,name) copy_block(b,[p name]);
    hx=cp(src.pipe,'HHEX');h=cp(src.link,'HeatLink');settings=cp(src.settings,'Settings');solver=cp(src.solver,'Solver');
    witness=struct();thermal=struct();
    bundle=isfield(arm,'bundle_channels');
    if bundle
        assert(arm.bundle_laminar_Nu==3.66 && strcmp(get_param(hx,'Dh_unit'),'m'));
        old_d=mask_number(hx,'Dh','m');
        area=mask_number(hx,'area','m^2');
        expected=sqrt(4*area/(pi*arm.bundle_channels));
        assert(abs(expected-arm.bundle_diameter_m)<=eps(expected) && expected<old_d);
        set_param(hx,'Dh',num(arm.bundle_diameter_m),'Nu_lam',num(arm.bundle_laminar_Nu));
    end
    wrap=isfield(arm,'pipe_wrap') && arm.pipe_wrap;
    if wrap
        hx_after=cp(src.pipe,'HHEXOut');h_after=cp(src.link,'HeatLinkOut');
        for key={'length','length_add'},split_parameter(hx,hx_after,key{1});end
        split_parameter(h,h_after,'area');
    end
    if isfield(arm,'pipe_wrap') || isfield(arm,'load_case')
        witness=geometry(hx,h);
        if wrap,witness(2)=geometry(hx_after,h_after);end
        if bundle
            witness.equivalent_circular_channel_count=arm.bundle_channels;
            witness.laminar_Nu=mask_number(hx,'Nu_lam','1');
        end
    end
    fields={'nominal_volume','port_area','compliance','p_reference','cold_temperature','cold_mass','cold_energy', ...
        'auxiliary_reference_temperature','auxiliary_capacity','frozen_preload_datum'};
    base=[g.nominal_volume_m3 g.area_m2 g.compliance_m3_Pa g.p0_Pa g.T0_K g.mass0_kg g.E0_J ...
        g.auxiliary_T_reference_K g.auxiliary_capacity_J_K g.frozen_preload_datum_J];
    scale=ones(size(base));scale([1 3 6 7 9 10])=1/n;
    for k=1:n
        c=cp(src.stock,sprintf('Stock%02d',k));cells{k}=c; %#ok<AGROW>
        for j=1:numel(fields)
            assert(str2double(get_param(c,fields{j}))==base(j));
            set_param(c,fields{j},num(base(j)*scale(j)));
        end
        if k>1,simscape.addConnection(cells{k-1},'A',c,'B');end
    end
    if arm.stock_upstream
        simscape.addConnection(cells{end},'A',hx,'A');in={cells{1},'B'};out={hx,'B'};
    else
        simscape.addConnection(hx,'B',cells{1},'B');in={hx,'A'};out={cells{end},'A'};
        if wrap
            simscape.addConnection(out{:},hx_after,'A');out={hx_after,'B'};
        end
    end
    inlet=[p 'Inlet'];sink=[p 'Outlet'];drive=[p 'Flow'];bath=[p 'Bath'];zero=[p 'ThermalReference'];
    set={'pressure_spec','foundation.enum.pressure_spec.specified','reservoir_pressure',num(g.p0_Pa), ...
        'reservoir_pressure_unit','Pa','area',num(g.area_m2),'area_unit','m^2'};
    add_block('fl_lib/Thermal Liquid/Elements/Controlled Reservoir (TL)',inlet,set{:});
    add_block('fl_lib/Thermal Liquid/Elements/Reservoir (TL)',sink,set{:}, ...
        'reservoir_temperature',num(g.T0_K),'reservoir_temperature_unit','K');
    add_block('fl_lib/Thermal Liquid/Sources/Flow Rate Source (TL)',drive, ...
        'source_type','foundation.enum.constant_controlled.controlled','flow_type','foundation.enum.mass_volumetric_flow.mass', ...
        'power_spec','foundation.enum.power_spec.none','area',num(g.area_m2),'area_unit','m^2');
    simscape.addConnection(inlet,'A',drive,'A');simscape.addConnection(drive,'B',in{:});
    if isfield(src,'valve')
        v=cp(src.valve,'V6');
        simscape.addConnection(out{:},v,'B');simscape.addConnection(v,'A',sink,'A');
        command(model,[arm.name '_V6Opening'],'fixture_valve_opening','1',v,sole_input(v));
    else
        simscape.addConnection(out{:},sink,'A');
    end
    simscape.addConnection(sink,'A',settings,only_port(settings));simscape.addConnection(sink,'A',solver,only_port(solver));
    add_block('fl_lib/Thermal/Thermal Elements/Thermal Reference',zero);
    if bundle && arm.finite_sink
        bath=cp(src.sink,'Bath');ambient=cp(src.ambient,'Ambient');
        link=cp(src.sink_link,'AmbientLink');
        assert(strcmp(get_param(bath,'mass_type'),'foundation.enum.constant_variable.constant') && ...
            strcmp(get_param(bath,'T_priority'),'High') && ...
            strcmp(get_param(ambient,'SourceFile'),'foundation.thermal.sources.temperature'));
        ambient_geometry=geometry(hx,link);
        se=[p 'SEInput'];
        add_block('fl_lib/Thermal/Thermal Sources/Controlled Heat Flow Rate Source',se);
        simscape.addConnection(zero,only_port(zero),se,'A');
        simscape.addConnection(se,'B',bath,'M');
        simscape.addConnection(bath,'M',link,'A');simscape.addConnection(link,'B',ambient,'A');
        command(model,[arm.name '_SEHeat'],'fixture_SE_wall_Q_W','W',se,'S');
        thermal=struct('capacity_J_K',mask_number(bath,'mass','kg')*mask_number(bath,'sp_heat','J/(kg*K)'), ...
            'initial_temperature_K',mask_number(bath,'T','K'), ...
            'ambient_temperature_K',mask_number(ambient,'temperature','K'), ...
            'ambient_conduction_W_K',ambient_geometry.outer_wall_area_m2*ambient_geometry.outer_wall_conductivity_W_mK/ ...
                 ambient_geometry.outer_wall_thickness_m);
        simscape.addConnection(bath,'M',h,'A');simscape.addConnection(h,'B',hx,'H');
    else
        add_block('fl_lib/Thermal/Thermal Sources/Controlled Temperature Source',bath);
        simscape.addConnection(zero,only_port(zero),bath,'A');
        command(model,[arm.name '_WallTemp'],'fixture_wall_T','K',bath,'S');
        if isfield(arm,'ideal_exterior') && arm.ideal_exterior
            delete_block(h);
            simscape.addConnection(bath,'B',hx,'H');
        else
            simscape.addConnection(bath,'B',h,'A');simscape.addConnection(h,'B',hx,'H');
        end
    end
    if wrap
        simscape.addConnection(bath,'B',h_after,'A');simscape.addConnection(h_after,'B',hx_after,'H');
    end
    command(model,[arm.name '_InputFlow'],'fixture_flow','kg/s',drive,'M');
    temp_port=sole_input(inlet);
    input_variable='fixture_inlet_T';
    if isfield(arm,'load_case'),input_variable=['fixture_inlet_' arm.load_case '_T'];end
    command(model,[arm.name '_InputTemp'],input_variable,'K',inlet,temp_port);
    probe(model,arm.name,'inlet',in);probe(model,arm.name,'outlet',out);
    if bundle,probe(model,arm.name,'joint',{hx,'B'});end
end

function split_parameter(a,b,field)
    half=mask_number(a,field)/2;
    set_param(a,field,num(half));set_param(b,field,num(half));
end

function w=geometry(pipe,wall)
    assert(strcmp(get_param(wall,'thermal_type'),'foundation.enum.ConstantVariableTabulated.Constant') && ...
        strcmp(get_param(wall,'wall_geometry'),'foundation.enum.ConductionWallGeometry.Planar'));
    w=struct('length_m',mask_number(pipe,'length','m'), ...
        'local_loss_length_m',mask_number(pipe,'length_add','m'), ...
        'bore_area_m2',mask_number(pipe,'area','m^2'),'hydraulic_diameter_m',mask_number(pipe,'Dh','m'), ...
        'outer_wall_area_m2',mask_number(wall,'area','m^2'), ...
        'outer_wall_thickness_m',mask_number(wall,'thickness','m'), ...
        'outer_wall_conductivity_W_mK',mask_number(wall,'th_cond','W/(m*K)'));
end

function x=mask_number(block,field,unit)
    x=slResolve(get_param(block,field),block);
    assert(isnumeric(x) && isscalar(x) && isfinite(x),'Invalid frozen mask value: %s/%s',block,field);
    if nargin>2,x=value(simscape.Value(x,get_param(block,[field '_unit'])),unit);end
end

function dest=copy_block(source,dest)
    add_block(source,dest);
    f=fieldnames(get_param(source,'DialogParameters'));
    for j=1:numel(f)
        assert(isequaln(get_param(source,f{j}),get_param(dest,f{j})),'Altered copied parameter: %s',f{j});
    end
end

function command(model,name,var,unit,target,port)
    x=[model '/' name];c=[x '_PS'];
    add_block('simulink/Sources/From Workspace',x,'VariableName',var,'Interpolate','on','OutputAfterFinalValue','Holding final value');
    add_block('nesl_utility/Simulink-PS Converter',c,'Unit',unit,'FilteringAndDerivatives','zero','AffineConversion','off');
    add_line(model,[name '/1'],[name '_PS/1']);simscape.addConnection(c,only_port(c),target,port);
end

function probe(model,arm,tag,face)
    name=[arm '_' tag];x=[model '/' name '_Sensor'];
    add_block('fl_lib/Thermal Liquid/Sensors/Pressure & Temperature Sensor (TL)',x, ...
       'pressure','true','temperature','true','reference','foundation.enum.MeasurementReference.absolute', ...
       'pressure_spec','foundation.enum.PressureMeasementSpec.Absolute');
    simscape.addConnection(face{:},x,'A');
    fields={'T','Pa'};units={'K','Pa'};keys={'T_K','P_Pa'};
    for k=1:2
        v=[name '_' keys{k}];c=[model '/' v '_PS'];w=[model '/' v];
        add_block('nesl_utility/PS-Simulink Converter',c,'Unit',units{k});
        add_block('simulink/Sinks/To Workspace',w,'VariableName',v,'SaveFormat','Timeseries');
        simscape.addConnection(x,fields{k},c,only_port(c));add_line(model,[v '_PS/1'],[v '/1']);
    end
end

function r=check_solver(model,cfg,arms,step)
    r=cfg;
    for name=fieldnames(cfg).'
        n=name{1};want=cfg.(n);
        if strcmp(n,'global_FixedStep') || strcmp(n,'LocalSolverSampleTime'),want=num(step);end
        if startsWith(n,'global_')
            assert(strcmp(get_param(model,n(8:end)),want));
        else
            for arm=arms(:).',assert(strcmp(get_param([model '/' arm.name '_Solver'],n),want));end
        end
        r.(n)=want;
    end
    for n={'LoadInitialState','SaveState','SaveFinalState','SaveOperatingPoint'},assert(strcmp(get_param(model,n{1}),'off'));end
end

function rows=capture(out,model,arms)
    rows={};
    stock={'p_I','T_I','volume','stored_mass','stored_energy','Q_H','mdot_A','mdot_B','Phi_A','Phi_B'};
    pipe={'p_I','T_I','u_I','Q_H','mdot_A','mdot_B','Phi_A','Phi_B'};
    for a=arms(:).'
        p=[model '/' a.name '_'];
        names=arrayfun(@(k)sprintf('Stock%02d',k),1:a.cells,'UniformOutput',false);
        for n=names,rows=[rows,node(out.simlog,[p n{1}],stock)];end %#ok<AGROW>
        rows=[rows,node(out.simlog,[p 'HHEX'],pipe),node(out.simlog,[p 'Flow'],{'power','mdot_A','mdot_B'}), ...
            node(out.simlog,[p 'Inlet'],{'T_I','p_I'})]; %#ok<AGROW>
        if isfield(a,'pipe_wrap') && a.pipe_wrap
            rows=[rows,node(out.simlog,[p 'HHEXOut'],pipe)]; %#ok<AGROW>
        end
        if isfield(a,'load_case')
            rows=[rows,node(out.simlog,[p 'Bath'],{'T','Q'})]; %#ok<AGROW>
            if ~a.ideal_exterior,rows=[rows,node(out.simlog,[p 'HeatLink'],{'T','Q'})];end %#ok<AGROW>
        end
        faces={'inlet','outlet'};
        if isfield(a,'bundle_channels')
            faces{end+1}='joint';
            if a.finite_sink
                rows=[rows,node(out.simlog,[p 'Ambient'],{'Q'}),node(out.simlog,[p 'AmbientLink'],{'T','Q'}), ...
                    node(out.simlog,[p 'SEInput'],{'Q'})]; %#ok<AGROW>
            end
        end
        for f=faces
            for q={'T_K','P_Pa'}
                field=[f{1} '_' q{1}];z=out.get([a.name '_' field]);
                assert(isa(z,'timeseries'));unit='K';if strcmp(q{1},'P_Pa'),unit='Pa';end
                rows{end+1}=trace([p 'Observations'],field,unit,z.Time,z.Data); %#ok<AGROW>
            end
        end
    end
end
function a=node(log,path,keys)
    row=simscape.logging.findNode(log,path);assert(~isempty(row),'Missing fixture block: %s',path);a=cell(1,numel(keys));
    for k=1:numel(keys)
        key=keys{k};[t,y,u]=Read_HeatDriveECC_NativeSeries(row.child(key));a{k}=trace(path,key,u,t,y);
    end
end
function x=trace(p,k,u,t,y)
    assert(~isempty(t) && numel(t)==numel(y) && all(isfinite(y),'all'));
    x=struct('block_path',p,'state_name',k,'unit',u,'time_s',t(:),'values',y(:),'channel_count',1);
end
function x=record(r),x=read_verified(r.path,r.sha256);end
function r=read_verified(p,d),verify(p,d);r=jsondecode(fileread(p));end
function verify(p,d),assert(strcmp(file_hash(p),d),'Changed input: %s',p);end
function s=only_port(p),x=simscape.connectionPortProperties(p);assert(isscalar(x));s=x.Name;end
function a=num(x),a=num2str(x,'%.17g');end
function name=sole_input(block)
    ports=simscape.connectionPortProperties(block);
    control=ports(arrayfun(@(q) string(q.Type.InterfaceType)=="Input",ports));
    assert(isscalar(control),'Expected one physical signal input: %s',block);
    name=char(control.Name);
end
function h=command_hash(x)
    d=java.security.MessageDigest.getInstance('SHA-256');
    d.update(typecast(double(x.Time(:)),'uint8'));d.update(typecast(double(x.Data(:)),'uint8'));
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function restore(p,n),cd(p);path(n);end
function h=file_hash(p)
    f=fopen(p,'rb');assert(f>=0);cl=onCleanup(@() fclose(f));
    d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
function write_json(p,r)
    assert(~isfile(p));f=fopen(p,'w','n','UTF-8');assert(f>=0);cl=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(r,'PrettyPrint',true));
end
