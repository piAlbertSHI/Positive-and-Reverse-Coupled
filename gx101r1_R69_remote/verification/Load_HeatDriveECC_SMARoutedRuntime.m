function names=Load_HeatDriveECC_SMARoutedRuntime(v,s,ref,model_path,folder,varargin)
% Rebuild the exact 0..20 s workspace inputs without importing a full state.
segmented=[];
if nargin>=6,segmented=varargin{1};end
    plan=read_verified(s.blow_plan_path,s.blow_plan_sha256);
    prior=read_verified(s.r8_execution_path,s.r8_execution_sha256);
    for r=plan.original_sources(:).',verify(r.path,r.sha256);end
    for r=plan.component_dependencies(:).'
        verify(r.path,r.sha256);
        add_ssc_source_path(r.path);
        expected_library_name=component_library_name(r.path);
        [~,actual_library_name]=fileparts(r.library_path);
        assert(strcmp(actual_library_name,expected_library_name), ...
            'Component dependency library name does not match its Simscape package: %s', ...
            r.library_path);
        if ~isempty(segmented) && isfield(segmented,'original_path') && ...
                strcmp(r.library_path,segmented.original_path)
            continue
        end
        library(r.library_path,r.library_sha256);
    end
    if ~isempty(segmented)
        verify(segmented.path,segmented.sha256);addpath(fileparts(segmented.path));
        load_system(segmented.path);
    end
    pkg=fullfile(v,'simscape_SE_compliant_piston','+ecc_se_compliance');
    verify(fullfile(pkg,'interlocked_drive.ssc'),prior.valve_interlock_sha256);
    verify(fullfile(pkg,'compliant_piston.ssc'),prior.piston_sha256);
    addpath(fileparts(pkg),'-begin');
    library(prior.component_library_path,prior.component_library_sha256);
    lib=ref.rate_limited.library_path;
    rate_source=fullfile(fileparts(lib),'+ecc_se_rate','damped_piston.ssc');
    verify(rate_source,ref.rate_limited.source_sha256);
    add_ssc_source_path(rate_source);
    library(lib,ref.rate_limited.library_sha256);
    verify(plan.workspace_path,plan.workspace_sha256);raw=load(plan.workspace_path);
    for name=fieldnames(raw).'
        x=raw.(name{1});
        assert(~isa(x,'Simulink.op.ModelOperatingPoint') && ~isa(x,'Simulink.SimulationOutput'));
        if isa(x,'simscape.op.OperatingPoint'),assert(~hasPrivateData(x));end
        assignin('base',name{1},x);
    end
    opts=fullfile(plan.source_root,'CV_options.mat');verify(opts,plan.source_options_sha256);
    raw=load(opts,'options');options=raw.options;options.model_path=model_path;
    options.outputs_dir=folder;options.report_path=fullfile(options.outputs_dir,'diagnostic_report.txt');
    assignin('base','EIGHTH_ROUND_OPTIONS',options);
    r=read_verified(s.matched_precharge_path,s.matched_precharge_sha256);
    t=(0:10000)'*.001;u=zeros(numel(t),7);
    assert(isequal([r.velocity_programs.start_s],[3.5 8.5]));
    for k=1:2
        p=r.velocity_programs(k);x=t-p.start_s;
        u(:,1)=u(:,1)+interp1(p.knot_local_time_s(:),p.requested_signed_velocity_m_s(:),x,'linear',0.);
        f=max(0.,min(1.,min(x/r.two_openings_s(1),(1.5-x)/r.two_openings_s(2))));
        u(:,3*k-1:3*k+1)=repmat(f,1,3);
    end
    assert(all(u(1,:)==0) && all(u(end,:)==0));
    names=[{'SE_compliant_requested_velocity'},arrayfun(@(k)sprintf('SE_PhaseSynchronousValve_%d',k),1:6,'UniformOutput',false)];
    for k=1:numel(names),assignin('base',names{k},timeseries([u(:,k);u(2:end,k)],(0:20000)'*.001));end
end

function add_ssc_source_path(source_path)
    package_dir=fileparts(source_path);
    [~,package_name]=fileparts(package_dir);
    assert(startsWith(package_name,'+'),'Expected a Simscape package source: %s',source_path);
    addpath(fileparts(package_dir),'-begin');
end

function name=component_library_name(source_path)
    [~,package_name]=fileparts(fileparts(source_path));
    assert(startsWith(package_name,'+'),'Expected a Simscape package source: %s',source_path);
    name=[package_name(2:end) '_lib'];
end

function library(p,d)
    verify(p,d);
    addpath(fileparts(p),'-begin');
    [~,name]=fileparts(p);
    if bdIsLoaded(name)
        loaded_path=get_param(name,'FileName');
        assert(strcmpi(char(java.io.File(loaded_path).getCanonicalPath()), ...
            char(java.io.File(p).getCanonicalPath())), ...
            'A different library already owns the bound name: %s',name);
    else
        load_system(p);
    end
end
function r=read_verified(p,d),verify(p,d);r=jsondecode(fileread(p));end
function verify(p,d)
    f=fopen(p,'rb');assert(f>=0,'Cannot open: %s',p);cl=onCleanup(@() fclose(f));
    h=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),h.update(fread(f,1048576,'*uint8'));end
    got=upper(reshape(dec2hex(typecast(h.digest(),'uint8'),2).',1,[]));
    assert(strcmp(got,d),'Changed input: %s',p);
end
