function record = Run_HeatDriveECC_ColdChamberDiagnostic(repo, output_root, duration, scale_inventory, buffer_mass_guess, buffer_mass_targets, pipe_energy_targets, conservative_buffers, formulation, network_absolute_pressure_MPa, diagnostic_branch_overrides, nonlinear_inventory, initial_flux_compensation, buffer_mass_formulation, cycle_count, initial_observation_root, simulation_mode, endpoint_chamber_diagnostic, endpoint_all_arms, diagnostic_arm, state_capture_options, constitutive_options, inventory_options, reference_options, buffer_factor_options, observation_options)
% Independent diagnostic construction; only explicit qualified modes may load intact state.
    if nargin<3, duration=10; end
    if nargin<4, scale_inventory=false; end
    if nargin<5, buffer_mass_guess=false; end
    if nargin<6, buffer_mass_targets=false; end
    if nargin<7, pipe_energy_targets=false; end
    if nargin<8, conservative_buffers=false; end
    if nargin<9, formulation='explicit'; end
    if nargin<10, network_absolute_pressure_MPa=0.75; end
    if nargin<11, diagnostic_branch_overrides=struct(); end
    if nargin<12, nonlinear_inventory=false; end
    if nargin<13, initial_flux_compensation=false; end
    if nargin<14, buffer_mass_formulation='direct'; end
    if nargin<15, cycle_count=1; end
    if nargin<16, initial_observation_root=''; end
    if nargin<17, simulation_mode='normal'; end
    if nargin<18, endpoint_chamber_diagnostic=false; end
    if nargin<19, endpoint_all_arms=false; end
    if nargin<20, diagnostic_arm='both'; end
    if nargin<21, state_capture_options=struct(); end
    if nargin<22, constitutive_options=struct(); end
    if nargin<23, inventory_options=struct(); end
    if nargin<24, reference_options=struct(); end
    if nargin<25, buffer_factor_options=struct(); end
    if nargin<26, observation_options=struct(); end
    observation_options=Resolve_HeatDriveECC_ObservationPreflight(observation_options, ...
        state_capture_options,cycle_count,duration,diagnostic_arm,endpoint_all_arms,buffer_factor_options);
    independent_sensitivity=~isempty(fieldnames(observation_options)) && any(strcmp(observation_options.mode,{'runtime_sensitivity_cold','runtime_sensitivity_continuation','runtime_sensitivity_kernel_cold_comparison'}));
    sensitivity_continuation=independent_sensitivity && strcmp(observation_options.mode,'runtime_sensitivity_continuation');
    kernel_cold_comparison=independent_sensitivity && strcmp(observation_options.mode,'runtime_sensitivity_kernel_cold_comparison');
    runtime_boundary_family=~isempty(fieldnames(observation_options)) && ...
        ismember(observation_options.mode,{'runtime_boundary_cold_family','runtime_boundary_warmup','runtime_boundary_Tc_candidate','runtime_boundary_Tc_continuation','runtime_boundary_Tc_step','runtime_boundary_horizon_preflight','runtime_sensitivity_cold','runtime_sensitivity_continuation','runtime_sensitivity_kernel_cold_comparison'});
    state_capture_options=Resolve_HeatDriveECC_DiagnosticStateOptions(state_capture_options,cycle_count);
    buffer_factor_options=Resolve_HeatDriveECC_BufferColdFactorial(buffer_factor_options, ...
        state_capture_options.mode,cycle_count,duration,diagnostic_arm,endpoint_all_arms);
    inventory_options=Resolve_HeatDriveECC_ManifoldInventoryDiagnostic(inventory_options, ...
        state_capture_options.mode,cycle_count,duration,diagnostic_arm,endpoint_all_arms,runtime_boundary_family);
    reference_options=Resolve_HeatDriveECC_SEReferenceDiagnostic(reference_options, ...
        state_capture_options.mode,cycle_count,duration,diagnostic_arm,endpoint_all_arms,runtime_boundary_family);
    pressure_only=isfield(inventory_options,'storage_closure');
    if ~isempty(fieldnames(buffer_factor_options))
        assert(pressure_only && isfield(reference_options,'mode') && ...
            strcmp(reference_options.mode,'coherent_envelope'), ...
            'Cold buffer factors preserve the qualified storage and reference formulations.');
    end
    assert(isstruct(constitutive_options) && isscalar(constitutive_options), ...
        'Constitutive diagnostic options must be a scalar struct.');
    constitutive_fields=fieldnames(constitutive_options);
    assert(all(ismember(constitutive_fields, ...
        {'diagnostic_step_function','diagnostic_substeps'})), ...
        'Unsupported constitutive diagnostic option.');
    if isfield(constitutive_options,'diagnostic_step_function')
        assert(ischar(constitutive_options.diagnostic_step_function) || ...
            isstring(constitutive_options.diagnostic_step_function), ...
            'Constitutive diagnostic step function must be named explicitly.');
        constitutive_options.diagnostic_step_function= ...
            char(string(constitutive_options.diagnostic_step_function));
        assert(exist(constitutive_options.diagnostic_step_function,'file')==2, ...
            'Constitutive diagnostic step function is not on the MATLAB path.');
    end
    if isfield(constitutive_options,'diagnostic_substeps')
        validateattributes(constitutive_options.diagnostic_substeps,{'numeric'}, ...
            {'scalar','finite','integer','>=',1});
    end
    state_preflight=strcmp(state_capture_options.mode,'restore_preflight');
    rebuilt_preflight=strcmp(state_capture_options.mode,'rebuilt_cycle_preflight');
    diagnostic_resume=strcmp(state_capture_options.mode,'diagnostic_resume');
    state_capture_enabled=~strcmp(state_capture_options.mode,'off');
    assert(any(strcmp(diagnostic_arm,{'both','native','conservative'})), ...
        'Unknown independent diagnostic arm selection.');
    requested_arms={'native','conservative'};
    if ~strcmp(diagnostic_arm,'both'), requested_arms={diagnostic_arm}; end
    assert(strcmp(diagnostic_arm,'both') || ...
        (cycle_count==1 && duration==10 && endpoint_chamber_diagnostic) || ...
        ((state_preflight || rebuilt_preflight) && cycle_count==2 && strcmp(diagnostic_arm,'native') && endpoint_chamber_diagnostic) || ...
        (diagnostic_resume && cycle_count==20 && strcmp(diagnostic_arm,'native') && endpoint_chamber_diagnostic) || ...
        (runtime_boundary_family && strcmp(state_capture_options.mode,'capture') && cycle_count==20 && strcmp(diagnostic_arm,'native')), ...
        'Scoped arms require an explicit endpoint or state experiment.');
    assert(any(strcmp(formulation,{'explicit','specific_inventory'})),'Unknown chamber formulation.');
    specific_inventory=strcmp(formulation,'specific_inventory');
    assert(islogical(endpoint_chamber_diagnostic) && isscalar(endpoint_chamber_diagnostic), ...
        'Require a scalar endpoint chamber diagnostic choice.');
    assert(islogical(endpoint_all_arms) && isscalar(endpoint_all_arms) && ...
        (~endpoint_all_arms || endpoint_chamber_diagnostic), ...
        'Endpoint all-arm mode requires endpoint chamber diagnostics.');
    assert(~endpoint_chamber_diagnostic || (specific_inventory && conservative_buffers && ...
        ~nonlinear_inventory && islogical(initial_flux_compensation)), ...
        'Endpoint chamber diagnostic requires the linear specific-inventory contract.');
    assert(~specific_inventory || (scale_inventory && conservative_buffers), ...
        'Specific inventory trial requires the complete cold inventory contract.');
    assert(islogical(conservative_buffers) && isscalar(conservative_buffers) && ...
        (~conservative_buffers || (pipe_energy_targets && buffer_mass_targets && buffer_mass_guess)), ...
        'Conservative buffers require the complete independent cold inventory contract.');
    assert(islogical(scale_inventory) && isscalar(scale_inventory),'Require a scalar scaling choice.');
    assert(islogical(buffer_mass_guess) && isscalar(buffer_mass_guess),'Require a scalar buffer guess choice.');
    assert(islogical(buffer_mass_targets) && isscalar(buffer_mass_targets) && ...
        (~buffer_mass_targets || buffer_mass_guess),'Buffer targets require the physical cold mass values.');
    assert(islogical(pipe_energy_targets) && isscalar(pipe_energy_targets),'Require a scalar pipe initial-state choice.');
    assert(isnumeric(cycle_count) && isscalar(cycle_count) && isfinite(cycle_count) && ...
        cycle_count == round(cycle_count) && ismember(cycle_count,[1 2 20]), ...
        'Only the qualified one-cycle, two-cycle preflight, or 20-cycle cold diagnostic is supported.');
    if cycle_count == 1
        assert(ismember(duration,[0.01 0.2 1 10]), ...
            'One-cycle cold diagnostic duration must be 0.01, 0.2, 1, or 10 s.');
    else
        assert(abs(duration - cycle_count*10) <= 1.0e-9, ...
            'A multi-cycle diagnostic must span exactly cycle_count*10 s.');
        if ~independent_sensitivity
        initial_observation_root=canonical_path(initial_observation_root);
        initial_observation_path=fullfile(initial_observation_root,'native','observations.mat');
        initial_execution_path=fullfile(initial_observation_root,'cold_chamber_execution.json');
        assert(isfolder(initial_observation_root) && isfile(initial_observation_path) && ...
            isfile(initial_execution_path),'The cold initialization source is incomplete.');
        seed_record=jsondecode(fileread(initial_execution_path));
        assert(seed_record.collection_pass && seed_record.stop_time_s==10 && ...
            seed_record.conservative_buffers && strcmp(seed_record.buffer_mass_formulation,'zero_based_offset') && ...
            seed_record.initial_flux_compensation && ~seed_record.production_recovery_allowed, ...
            'The cold initialization source is not the qualified zero-based seed.');
        end
    end
    endpoint_qualified_source_root='';
    endpoint_qualified_source_observation_sha256='';
    if endpoint_chamber_diagnostic && cycle_count == 1
        initial_observation_root=canonical_path(initial_observation_root);
        initial_observation_path=fullfile(initial_observation_root,'native','observations.mat');
        initial_execution_path=fullfile(initial_observation_root,'cold_chamber_execution.json');
        assert(isfolder(initial_observation_root) && isfile(initial_observation_path) && ...
            isfile(initial_execution_path),'Endpoint chamber diagnostic requires a complete t=0 source.');
        seed_record=jsondecode(fileread(initial_execution_path));
        assert(seed_record.collection_pass && seed_record.stop_time_s==10 && ...
            seed_record.conservative_buffers && strcmp(seed_record.buffer_mass_formulation,'zero_based_offset') && ...
            seed_record.initial_flux_compensation && ~seed_record.production_recovery_allowed, ...
            'Endpoint chamber source is not the qualified zero-based seed.');
        endpoint_qualified_source_root=initial_observation_root;
        endpoint_qualified_source_observation_sha256=file_hash(initial_observation_path);
    end
    assert(isscalar(network_absolute_pressure_MPa) && isfinite(network_absolute_pressure_MPa) && ...
        ismember(network_absolute_pressure_MPa,[0.75 0.85]), ...
        'Only the independently qualified 0.75 or 0.85 MPa cold diagnostic datum is supported.');
    assert(isstruct(diagnostic_branch_overrides) && isscalar(diagnostic_branch_overrides), ...
        'Diagnostic branch overrides must be a scalar struct.');
    assert(islogical(nonlinear_inventory) && isscalar(nonlinear_inventory) && ...
        (~nonlinear_inventory || specific_inventory), ...
        'Nonlinear inventory coordinates require the qualified specific-inventory branch.');
    assert(islogical(initial_flux_compensation) && isscalar(initial_flux_compensation) && ...
        (~initial_flux_compensation || (specific_inventory && ~nonlinear_inventory)), ...
        'Initial-flux compensation requires the linear specific-inventory diagnostic.');
    simulation_mode=lower(strtrim(char(string(simulation_mode))));
    assert(ismember(simulation_mode,{'normal','accelerator'}), ...
        'Only normal or accelerator cold diagnostic simulation modes are supported.');
    buffer_mass_formulation=char(string(buffer_mass_formulation));
    assert(ismember(buffer_mass_formulation,{'direct','zero_based_offset'}), ...
        'Unknown cold buffer mass formulation.');
    assert(~strcmp(buffer_mass_formulation,'zero_based_offset') || conservative_buffers, ...
        'Zero-based offset mass requires conservative buffers.');
    allowed_override_fields = {'se_stage2_pressure_pi_kp_MPa_per_kgps', ...
        'se_stage2_pressure_pi_initial_kp_MPa_per_kgps', ...
        'se_stage2_pressure_pi_transition_start_s', ...
        'se_stage2_pressure_pi_transition_duration_s', ...
        'se_stage4_pressure_pi_kp_MPa_per_kgps', ...
        'se_stage4_pressure_pi_initial_kp_MPa_per_kgps', ...
        'se_stage4_pressure_pi_ki_MPa_per_kgps_s', ...
        'se_stage4_pressure_pi_transition_start_s', ...
        'se_stage4_pressure_pi_transition_duration_s', ...
        'se_stage4_endpoint_viscosity_blend_initial', ...
        'se_stage4_endpoint_viscosity_blend_final', ...
        'se_stage4_endpoint_viscosity_blend_start_s', ...
        'se_stage4_endpoint_viscosity_blend_duration_s', ...
        'se_stage4_endpoint_viscosity_blend_periodic', ...
        'se_stage4_endpoint_viscosity_closure_mode', ...
        'se_stage4_commutation_precharge_fraction', ...
        'pressure_pi_error_filter_tau_s', ...
        'se_stage4_pressure_bias_trim_MPa', ...
        'se_stage4_pressure_p_activity_mode', ...
        'se_distributed_pressure_feedforward_diagnostic', ...
        'pressure_command_domain_closure_enabled','pressure_command_domain_margin_MPa', ...
        'pressure_command_reference_mode','pressure_reference_head_budget_MPa'};
    gain_override_fields = {'se_stage2_pressure_pi_kp_MPa_per_kgps', ...
        'se_stage2_pressure_pi_initial_kp_MPa_per_kgps', ...
        'se_stage4_pressure_pi_kp_MPa_per_kgps', ...
        'se_stage4_pressure_pi_initial_kp_MPa_per_kgps'};
    gain_override_fields{end + 1} = ...
        'se_stage4_pressure_pi_ki_MPa_per_kgps_s';
    blend_override_fields = {'se_stage4_endpoint_viscosity_blend_initial', ...
        'se_stage4_endpoint_viscosity_blend_final'};
    periodic_override_fields = {'se_stage4_endpoint_viscosity_blend_periodic', ...
        'se_distributed_pressure_feedforward_diagnostic'};
    closure_override_fields = {'se_stage4_endpoint_viscosity_closure_mode'};
    precharge_override_fields = {'se_stage4_commutation_precharge_fraction'};
    filter_override_fields = {'pressure_pi_error_filter_tau_s'};
    bias_override_fields = {'se_stage4_pressure_bias_trim_MPa'};
    p_activity_mode_override_fields = {'se_stage4_pressure_p_activity_mode'};
    override_fields = fieldnames(diagnostic_branch_overrides);
    assert(all(ismember(override_fields,allowed_override_fields)), ...
        'Only independent cold SE route Kp/Ki and bounded transition overrides are supported.');
    for override_idx = 1:numel(override_fields)
        field_name = override_fields{override_idx};
        override_value = diagnostic_branch_overrides.(field_name);
        if strcmp(field_name,'pressure_command_domain_closure_enabled')
            assert(islogical(override_value) && isscalar(override_value), ...
                'Safety closure must be an explicit logical scalar.');
        elseif strcmp(field_name,'pressure_command_reference_mode')
            assert((ischar(override_value) || isstring(override_value)) && ...
                isscalar(string(override_value)) && ...
                ismember(char(override_value),{'uniform_A_screening','named_source_reference'}), ...
                'Unsupported pressure-reference contract.');
        elseif ismember(field_name,p_activity_mode_override_fields)
            assert((ischar(override_value) || isstring(override_value)) && ...
                isscalar(string(override_value)) && ...
                ismember(lower(strtrim(char(string(override_value)))), ...
                {'binary','continuous'}), ...
                'Unsupported Stage4 P activity mode.');
            diagnostic_branch_overrides.(field_name) = ...
                lower(strtrim(char(string(override_value))));
        elseif ismember(field_name,closure_override_fields)
            assert((ischar(override_value) || isstring(override_value)) && ...
                isscalar(string(override_value)) && ...
                ismember(lower(strtrim(char(string(override_value)))), ...
                {'arithmetic_blend','logarithmic_endpoint'}), ...
                'Unsupported Stage4 viscosity closure mode.');
        elseif ismember(field_name,periodic_override_fields)
            assert((islogical(override_value) || isnumeric(override_value)) && ...
                isscalar(override_value) && isfinite(double(override_value)), ...
                'Periodic Stage4 viscosity-blend override must be a logical scalar.');
            diagnostic_branch_overrides.(field_name) = logical(override_value);
        else
            assert(isnumeric(override_value) && isscalar(override_value) && isfinite(override_value), ...
                'Cold diagnostic overrides must be finite numeric scalars.');
        end
        if strcmp(field_name,'pressure_command_domain_closure_enabled')
            % Boolean opt-in is not a controller gain or transition time.
        elseif strcmp(field_name,'pressure_command_domain_margin_MPa')
            assert(override_value>0 && override_value<=0.1, 'Pressure headroom must be in (0,0.1] MPa.');
        elseif strcmp(field_name,'pressure_reference_head_budget_MPa')
            assert(override_value>0 && override_value<=.05,'Reference head budget must be in (0,.05] MPa.');
        elseif strcmp(field_name,'pressure_command_reference_mode')
            % Explicit reference side was type-checked above.
        elseif ismember(field_name,gain_override_fields)
            assert(override_value < 0.0, ...
                'Cold diagnostic Kp/Ki overrides must be negative.');
        elseif ismember(field_name,blend_override_fields)
            assert(override_value >= 0.0 && override_value <= 1.0, ...
                'Stage4 endpoint-viscosity blend overrides must be within [0,1].');
        elseif ismember(field_name,precharge_override_fields)
            assert(override_value >= 0.0 && override_value <= 1.0, ...
                'Stage4 commutation precharge fraction must be within [0,1].');
        elseif ismember(field_name,filter_override_fields)
            assert(override_value >= 1.0e-5 && override_value <= 1.0, ...
                'Pressure error-filter time constant must be within [1e-5,1] s.');
        elseif ismember(field_name,bias_override_fields)
            assert(abs(override_value) <= 0.20, ...
                'Stage4 pressure-bias diagnostic trim must be within +/-0.20 MPa.');
        elseif ismember(field_name,closure_override_fields)
            % The closure mode was type-checked above and is not numeric.
        elseif ismember(field_name,periodic_override_fields)
            % The periodic switch was type-checked above and is not numeric.
        elseif ismember(field_name,p_activity_mode_override_fields)
            % The P activity mode was type-checked above and is not numeric.
        else
            assert(override_value >= 0.0, ...
                'Cold diagnostic transition times must be nonnegative.');
        end
    end
    if isfield(diagnostic_branch_overrides, ...
            'se_stage4_endpoint_viscosity_blend_duration_s') && ...
            diagnostic_branch_overrides.se_stage4_endpoint_viscosity_blend_duration_s > 0.0
        assert(all(isfield(diagnostic_branch_overrides, ...
            {'se_stage4_endpoint_viscosity_blend_start_s', ...
             'se_stage4_endpoint_viscosity_blend_initial', ...
             'se_stage4_endpoint_viscosity_blend_final'})), ...
            'A Stage4 viscosity-blend transition requires explicit start, duration, initial, and final weights.');
    end
    for route = {'stage2','stage4'}
        prefix = ['se_' route{1} '_pressure_pi_'];
        start_field = [prefix 'transition_start_s'];
        duration_field = [prefix 'transition_duration_s'];
        if isfield(diagnostic_branch_overrides,duration_field) && ...
                diagnostic_branch_overrides.(duration_field) > 0.0
            final_field = [prefix 'kp_MPa_per_kgps'];
            initial_field = [prefix 'initial_kp_MPa_per_kgps'];
            assert(isfield(diagnostic_branch_overrides,start_field) && ...
                isfield(diagnostic_branch_overrides,final_field) && ...
                isfield(diagnostic_branch_overrides,initial_field), ...
                'A cold Kp transition requires explicit start, duration, initial Kp, and final Kp.');
            transition_end_s = diagnostic_branch_overrides.(start_field) + ...
                diagnostic_branch_overrides.(duration_field);
            transition_horizon_s = 10.0 * min(cycle_count,2);
            assert(transition_end_s <= transition_horizon_s, ...
                'A cold Kp transition must finish within the audited preflight horizon.');
        end
    end
    simulation_start=0;simulation_stop=duration;completed_cycle_count=cycle_count;
    diagnostic_initial_op=[];resume_contract=struct();
    if diagnostic_resume
        [diagnostic_initial_op,resume_contract]=Load_HeatDriveECC_DiagnosticResumeSource(state_capture_options);
        simulation_start=resume_contract.snapshot_time_s;
        simulation_stop=simulation_start+duration;
        completed_cycle_count=round(simulation_stop/10);
        assert(simulation_stop<=state_capture_options.command_horizon_cycles*10, ...
            'Resume segment exceeds the unchanged command horizon.');
    end
    assert(~isfolder(output_root), 'Do not overwrite diagnostic evidence.');
    [code,commit]=system('git rev-parse HEAD'); assert(code==0,'Cannot record source.');
    % The Simulink model is a protected external input in this worktree.  It
    % may remain dirty, but every other tracked edit must be committed so a
    % diagnostic cannot silently mix with unreviewed source changes.
    protected_model_git_relative='gx101r1_R69_remote/heatdrive_ecc_coupled_se21.slx';
    protected_model_relative='heatdrive_ecc_coupled_se21.slx';
    [code,dirty]=system('git status --porcelain --untracked-files=no');
    assert(code==0,'Cannot inspect tracked source state.');
    dirty_lines={};
    if ~isempty(strtrim(dirty))
        dirty_lines=regexp(dirty,'\r?\n','split');
        dirty_lines=dirty_lines(~cellfun(@(row) isempty(strtrim(row)),dirty_lines));
    end
    unapproved_dirty={};protected_model_dirty=false;
    for dirty_idx=1:numel(dirty_lines)
        line=dirty_lines{dirty_idx};
        if numel(line)<4,continue;end
        relative=strtrim(line(4:end));
        relative=strrep(relative,'\\','/');
        if strcmp(relative,protected_model_git_relative)
            protected_model_dirty=true;
        else
            unapproved_dirty{end+1}=line; %#ok<AGROW>
        end
    end
    assert(isempty(unapproved_dirty), ...
        'Tracked source is dirty outside the protected Simulink model.');
    protected_model_path=fullfile(repo,protected_model_relative);
    assert(isfile(protected_model_path),'Protected Simulink model is missing.');
    protected_model_sha256=file_hash(protected_model_path);
    mkdir(output_root); diary(fullfile(output_root,'matlab_diary.log'));
    diary_cleanup=onCleanup(@() diary('off'));
    old=pwd; oldpath=path; path_cleanup=onCleanup(@() restore_path(old,oldpath));
    addpath(repo);
    addpath(fullfile(repo,'verification'));
    generation=Simulink.fileGenControl('getConfig');
    generation_cleanup=onCleanup(@() Simulink.fileGenControl('setConfig','config',generation));
    Simulink.fileGenControl('set','CacheFolder',fullfile(output_root,'cache'), ...
        'CodeGenFolder',fullfile(output_root,'codegen'),'createDir',true);
    record=struct('schema','heatdrive_ecc_independent_cold_chamber_v2', ...
        'execution_commit',strtrim(commit),'user_authorized_independent_cold_start',true, ...
        'protected_model_relative_path',protected_model_relative, ...
        'protected_model_sha256',protected_model_sha256, ...
        'protected_model_dirty',protected_model_dirty, ...
        'c200_state_imported',false,'production_recovery_allowed',false, ...
        'diagnostic_simulation_mode',simulation_mode, ...
        'table4_reproduction_claim',false,'periodic_steady_state',false, ...
        'full_device_first_law_verified',false,'checkpoint_saved',false, ...
        'diagnostic_state_options',state_capture_options,'state_capture_contracts',{{}}, ...
        'state_restore_preflight_cases',{{}},'state_restore_preflight_pass',false, ...
        'bounded_cold_mechanism_cases',{{}}, ...
        'rebuilt_cycle_preflight_cases',{{}},'rebuilt_cycle_preflight_pass',false, ...
        'start_time_s',simulation_start,'stop_time_s',simulation_stop,'cycle_count',completed_cycle_count, ...
        'segment_cycle_count',cycle_count,'diagnostic_resume_contract',resume_contract, ...
        'collection_pass',false,'requested_arm_collection_pass',false, ...
        'requested_arms',{requested_arms},'cases',{{}},'error_message','', ...
        'new_inventory_initialization','native_cold_t0_mass_energy_high_targets', ...
        'diagnostic_network_absolute_pressure_MPa',NaN, ...
        'diagnostic_network_absolute_pressure_source','', ...
        'diagnostic_branch_overrides',diagnostic_branch_overrides, ...
        'constitutive_diagnostic_options',constitutive_options, ...
        'new_inventory_nominal_scaling',scale_inventory,'physical_buffer_mass_guess',buffer_mass_guess, ...
        'physical_buffer_mass_high_targets',buffer_mass_targets,'physical_pipe_energy_high_targets',pipe_energy_targets, ...
        'conservative_buffers',conservative_buffers,'inventory_formulation',formulation, ...
        'endpoint_chamber_diagnostic',endpoint_chamber_diagnostic, ...
        'endpoint_all_arms',endpoint_all_arms, ...
        'nonlinear_inventory_coordinates',nonlinear_inventory, ...
        'initial_flux_compensation',initial_flux_compensation, ...
        'buffer_mass_formulation',buffer_mass_formulation, ...
        'initialization_source_root','', ...
        'initialization_source_observation_sha256','', ...
        'endpoint_chamber_qualified_source_root',endpoint_qualified_source_root, ...
        'endpoint_chamber_qualified_source_observation_sha256',endpoint_qualified_source_observation_sha256, ...
        'simscape_log_window_start_s',0, ...
        'simscape_log_window_cycles',min(cycle_count,2), ...
        'pressure_probe_contracts',{{}}, ...
        'stage4_controller_probe_contracts',{{}});
    try
        contract=jsondecode(fileread(fullfile(repo,'verification','c200_mainline_freeze_contract.json')));
        raw=fullfile(repo,contract.result_relative_path); op=fullfile(repo,contract.checkpoint_relative_path);
        assert(strcmp(file_hash(raw),contract.result_sha256) && strcmp(file_hash(op),contract.checkpoint_sha256), ...
            'C200 authority hash mismatch.');
        frozen=load(raw,'options'); overrides=frozen.options;
        if independent_sensitivity
            q=jsondecode(fileread(observation_options.candidate_qualification_path));
            cfg=fullfile(q.source_packet_root,'native','configuration.mat');
            selected=strcmp({q.files.path},cfg);assert(nnz(selected)==1 && strcmp(file_hash(cfg),q.files(selected).sha256));
            source=load(cfg,'plant_build_options');overrides=source.plant_build_options;
            record.sensitivity_parameter_source=struct('configuration_path',cfg,'configuration_sha256',file_hash(cfg), ...
                'complete_state_loaded',false,'source_role','constructor parameters only');
        end
        overrides.model_path=fullfile(repo,[overrides.model_name '.slx']);
        overrides.cycle_count=cycle_count;
        overrides.simulation.stop_time_s=duration;
        if state_capture_enabled
            overrides.cycle_count=state_capture_options.command_horizon_cycles;
            overrides.simulation.stop_time_s=state_capture_options.command_horizon_cycles*10;
        end
        overrides.simulation.persist_model_configuration=false;
        overrides.simulation.resume_checkpoint_path='';
        if runtime_boundary_family
            assert(~diagnostic_resume && simulation_start==0 && overrides.system.Tchex_K==276.95);
            overrides.system.cold_boundary_temperature_configurability='runtime';
            record.runtime_boundary_family=struct('independent_cold_start', ...
                strcmp(observation_options.mode,'runtime_boundary_cold_family') || (independent_sensitivity && ~sensitivity_continuation),'old_complete_state_imported',false, ...
                'only_boundary_configurability_changed',~independent_sensitivity);
            if isfield(observation_options,'boundary_probe_path')
                record.runtime_boundary_family.source_probe_sha256=file_hash(observation_options.boundary_probe_path);
            elseif any(strcmp(observation_options.mode,{'runtime_boundary_Tc_continuation','runtime_boundary_Tc_step','runtime_boundary_horizon_preflight','runtime_sensitivity_cold','runtime_sensitivity_continuation','runtime_sensitivity_kernel_cold_comparison'}))
                record.runtime_boundary_family.source_contract_sha256=file_hash(observation_options.candidate_qualification_path);
            else
                record.runtime_boundary_family.source_contract_sha256=file_hash(observation_options.recording_contract_path);
            end
        end
        if pressure_only
            overrides.branch.diagnostic_manifold_storage_closure=inventory_options.storage_closure;
        end
        if isfield(inventory_options,'volume_factor')
            nominal_volume=overrides.branch.sma_pump_manifold_volume_m3;
            overrides.branch.sma_pump_manifold_volume_m3=nominal_volume*inventory_options.volume_factor;
            overrides.branch.cold_manifold_inventory_volume_factor=inventory_options.volume_factor;
            overrides.validation.sensitivity_mode=true;
            overrides.validation.sensitivity_declared_transition_fields={'branch.sma_pump_manifold_volume_m3'};
            record.inventory_intervention=struct('schema','heatdrive_ecc_cold_manifold_volume_intervention_v1', ...
                'volume_factor',inventory_options.volume_factor,'nominal_volume_each_m3',nominal_volume, ...
                'actual_volume_each_m3',overrides.branch.sma_pump_manifold_volume_m3, ...
                'intentionally_changed_field','branch.sma_pump_manifold_volume_m3', ...
                'source_state_loaded',false,'production_recovery_allowed',false, ...
                'benchmark_geometry',inventory_options.volume_factor==1);
        end
        if isfield(constitutive_options,'diagnostic_step_function')
            overrides.branch.diagnostic_constitutive_step_function= ...
                constitutive_options.diagnostic_step_function;
        end
        if isfield(constitutive_options,'diagnostic_substeps')
            overrides.branch.diagnostic_constitutive_substeps= ...
                constitutive_options.diagnostic_substeps;
        end
        % The independent cold-start arm uses a qualified mid-window datum.
        % The frozen production datum (1 MPa) triggers the native Simscape
        % pressure ceiling at t=0. The explicit argument is restricted to
        % independently probed mid-window values and never changes C200.
        overrides.branch.network_absolute_pressure_MPa=network_absolute_pressure_MPa;
        overrides.branch.network_absolute_pressure_source=[ ...
            'independent cold diagnostic datum; explicit 0.75/0.85 MPa ', ...
            'onset qualification; frozen C200 1 MPa did not pass at t=0'];
        record.diagnostic_network_absolute_pressure_MPa= ...
            overrides.branch.network_absolute_pressure_MPa;
        record.diagnostic_network_absolute_pressure_source= ...
            overrides.branch.network_absolute_pressure_source;
        for override_idx = 1:numel(override_fields)
            field_name = override_fields{override_idx};
            if ismember(field_name,bias_override_fields)
                overrides.branch.se_stage4_pressure_bias_MPa = ...
                    overrides.branch.se_stage4_pressure_bias_MPa + ...
                    diagnostic_branch_overrides.(field_name);
            else
                overrides.branch.(field_name) = ...
                    diagnostic_branch_overrides.(field_name);
            end
        end
        model_hash=file_hash(overrides.model_path);
        package='ecc_inventory';source_folder='simscape_inventory';
        if endpoint_chamber_diagnostic
            audit_path=fullfile(repo,'outputs_storage_audit','compiled_specific_inventory_audit_20260909', ...
                'compiled_inventory_state_audit.json');
            compiled_audit=jsondecode(fileread(audit_path));
            assert(compiled_audit.evidence_audit_pass && compiled_audit.specific_inventory_compiled_gate_pass && ...
                ~compiled_audit.production_recovery_allowed,'Require passed compiled inventory coordinate gate.');
            source_variant=fullfile(repo,'verification','simscape_inventory_endpoint', ...
                '+ecc_inventory_endpoint','conservative_chamber.ssc');
            source_reference=fullfile(repo,'verification','simscape_inventory_specific', ...
                '+ecc_inventory_specific','conservative_chamber.ssc');
            endpoint_header=sprintf(['%% Endpoint-contract chamber diagnostic.\n' ...
                '%% This isolated variant exposes stored mass and energy as explicit states so\n' ...
                '%% endpoint inventories use the same state variables as the differential ledger.\n']);
            qualified_header=sprintf(['%% Conservative Inventory Chamber (TL)\n' ...
                '%% Diagnostic alternative: differentiate stored mass and energy themselves.\n']);
            qualified_source=strrep(fileread(source_reference),qualified_header,endpoint_header);
            assert(strcmp(strrep(fileread(source_variant),sprintf('\r\n'),newline), ...
                strrep(qualified_source,sprintf('\r\n'),newline)), ...
                'Endpoint chamber variant must match the qualified explicit-state equations.');
            record.compiled_inventory_gate_sha256=file_hash(audit_path);
            record.endpoint_chamber_source_sha256=file_hash(source_variant);
            package='ecc_inventory_endpoint';source_folder='simscape_inventory_endpoint';
            if pressure_only
                package='ecc_inventory_pressure_only';source_folder='simscape_inventory_pressure_only';
                source_variant=fullfile(repo,'verification',source_folder,['+' package],'conservative_chamber.ssc');
                record.endpoint_chamber_source_sha256=file_hash(source_variant);
                record.inventory_intervention=struct('schema','heatdrive_ecc_pressure_only_storage_intervention_v1', ...
                    'storage_closure','pressure_only_density','geometry_changed',false, ...
                    'property_tables_changed',false,'mass_and_energy_conservation_unchanged',true, ...
                    'inventory_density_is_not_transport_density',true,'source_state_loaded',false, ...
                    'real_fluid_EOS_claim',false,'paper_exact_accessory_model_claim',false, ...
                    'production_recovery_allowed',false);
            end
        elseif specific_inventory
            audit_path=fullfile(repo,'outputs_storage_audit','compiled_specific_inventory_audit_20260909', ...
                'compiled_inventory_state_audit.json');
            compiled_audit=jsondecode(fileread(audit_path));
            assert(compiled_audit.evidence_audit_pass && compiled_audit.specific_inventory_compiled_gate_pass && ...
                ~compiled_audit.production_recovery_allowed,'Require passed compiled inventory coordinate gate.');
            original=fileread(fullfile(repo,'verification','simscape_inventory','+ecc_inventory','conservative_chamber.ssc'));
            expected=strrep(original,'stored_mass == volume * rho_I;','rho_I == stored_mass / volume;');
            expected=strrep(expected,'stored_energy == stored_mass * u_I;','u_I == stored_energy / stored_mass;');
            variant=fullfile(repo,'verification','simscape_inventory_specific','+ecc_inventory_specific','conservative_chamber.ssc');
            compiled_source=fullfile(repo,'outputs_storage_audit','cold_compiled_states_specific_inventory_20260909', ...
                'component_build','+ecc_inventory_specific','conservative_chamber.ssc');
            assert(strcmp(strrep(expected,sprintf('\r\n'),newline),strrep(fileread(variant),sprintf('\r\n'),newline)) && ...
                strcmp(file_hash(variant),file_hash(compiled_source)),'Chamber formulation differs from compiled-gate source.');
            record.compiled_inventory_gate_sha256=file_hash(audit_path);
            package='ecc_inventory_specific';source_folder='simscape_inventory_specific';
        end
        chamber_source=[package '.conservative_chamber'];library_name=[package '_lib'];
        overrides.branch.independent_conservative_chamber_library=library_name;
        build=fullfile(output_root,'component_build'); mkdir(build);
        copyfile(fullfile(repo,'verification',source_folder,['+' package]),fullfile(build,['+' package]));
        library_path=fullfile(build,[library_name '.slx']);
        cd(build); ssc_build(package); addpath(build);
        if bdIsLoaded(library_name)
            close_system(library_name,0);
        end
        load_system(library_path); cd(repo);
        loaded_library_path=get_param(library_name,'FileName');
        assert(isfile(library_path) && isfile(loaded_library_path) && ...
            strcmp(file_hash(library_path),file_hash(loaded_library_path)), ...
            'Wrong chamber library loaded.');
        record.chamber_library_requested_path=library_path;
        record.chamber_library_loaded_path=loaded_library_path;
        record.chamber_source_file=chamber_source;
        record.chamber_library_sha256=file_hash(library_path);
        if endpoint_chamber_diagnostic
            record.endpoint_chamber_library_sha256=file_hash(library_path);
        end
        if conservative_buffers
            component_audit=jsondecode(fileread(fullfile(repo,'outputs_storage_audit', ...
                'conservative_buffer_audit_20260909_v2','conservative_buffer_audit.json')));
            assert(component_audit.isolated_component_conservation_pass && ~component_audit.production_recovery_allowed, ...
                'Require independently qualified buffer candidate.');
            if strcmp(buffer_mass_formulation,'direct')
                package='ecc_buffer_coupled'; source_folder='simscape_buffer_coupled';
            else
                package='ecc_buffer_coupled_offset'; source_folder='simscape_buffer_coupled_offset';
            end
            original=fileread(fullfile(repo,'verification','simscape_buffer','+ecc_buffer','conservative_buffer.ssc'));
            aligned=fileread(fullfile(repo,'verification',source_folder,['+' package],'conservative_buffer.ssc'));
            if strcmp(buffer_mass_formulation,'direct')
                assert(strcmp(strrep(original,'% H:left','% H:right'),aligned), ...
                    'Aligned component changed more than the port location.');
            else
                assert(contains(aligned,'mass_offset = {value = {0, ''kg''}, priority = priority.high}') && ...
                    contains(aligned,'der(mass_offset) == mdot_A;') && ...
                    contains(aligned,'stored_mass == initial_stored_mass + mass_offset;'), ...
                    'Offset mass component does not expose the declared zero-based state contract.');
            end
            buffer_build=fullfile(output_root,'buffer_component_build');mkdir(buffer_build);
            copyfile(fullfile(repo,'verification',source_folder,['+' package]),fullfile(buffer_build,['+' package]));
            cd(buffer_build);ssc_build(package);addpath(buffer_build);load_system([package '_lib']);cd(repo);
        end
        for kind=requested_arms
            name=kind{1}; arm=fullfile(output_root,name); mkdir(arm);
            use_endpoint_arm=strcmp(name,'conservative') || (endpoint_chamber_diagnostic && endpoint_all_arms);
            % Keep the native arm as the unmodified hydraulic/thermal
            % baseline. The endpoint chamber and offset buffers belong only
            % to the conservative comparison arm; otherwise the diagnostic
            % changes both arms and cannot localize the chamber effect.
            overrides.branch.independent_conservative_chamber_diagnostic= ...
                use_endpoint_arm;
            if independent_sensitivity
                [overrides,factor_contract]=Apply_HeatDriveECC_RuntimeSensitivity(overrides,observation_options);
                if isfield(observation_options,'kernel_admission_path')
                    backend=Read_HeatDriveECC_KernelColdAdmission(observation_options.kernel_admission_path);
                    assert(strcmp(constitutive_options.diagnostic_step_function,backend.wrapper_name));
                    factor_contract.execution_backend=struct('function',backend.wrapper_name, ...
                        'kernel_sha256',backend.kernel_sha256,'wrapper_sha256',backend.wrapper_sha256, ...
                        'admission_path',observation_options.kernel_admission_path, ...
                        'admission_sha256',file_hash(observation_options.kernel_admission_path),'old_backend_OP_imported',false);
                end
                if sensitivity_continuation
                    source=Read_HeatDriveECC_SensitivityColdSource(observation_options.source_closeout_path,observation_options.case_index);
                    original=source.case_contract;
                    assert(isequaln([factor_contract.parameters{:}],original.parameters(:).'), ...
                        'Declared factors changed since the actual cold case.');
                    assert(strcmp(original.parameter_source_configuration_sha256,record.sensitivity_parameter_source.configuration_sha256) && ...
                        strcmp(original.source_qualification_sha256,file_hash(observation_options.candidate_qualification_path)));
                    if isfield(original,'execution_backend')
                        assert(isequaln(original.execution_backend,factor_contract.execution_backend));
                    end
                    initial_observation_path=source.fresh_native_path;
                    initial_observation_root=fileparts(fileparts(initial_observation_path));
                    copyfile(source.case_contract_path,fullfile(arm,'sensitivity_case_contract.json'));
                else
                    fresh_root=fullfile(output_root,'fresh_native_probe');
                    fresh=Capture_HeatDriveECC_FreshSensitivityNative(overrides,fresh_root);
                    initial_observation_root=fresh_root;initial_observation_path=fresh.raw_path;
                    factor_contract.fresh_native_source_sha256=file_hash(fresh.raw_path);
                    factor_contract.fresh_native_source_path=fresh.raw_path;
                    factor_contract.source_qualification_sha256=file_hash(observation_options.candidate_qualification_path);
                    factor_contract.parameter_source_configuration_sha256=record.sensitivity_parameter_source.configuration_sha256;
                    write_json(fullfile(arm,'sensitivity_case_contract.json'),factor_contract);
                end
                record.sensitivity_case_contract_sha256=file_hash(fullfile(arm,'sensitivity_case_contract.json'));
                if observation_options.case_index>0
                    overrides.branch.cold_L8_geometry_contract_path=fullfile(arm,'sensitivity_case_contract.json');
                    if sensitivity_continuation,overrides.branch.cold_L8_geometry_contract_path=source.case_contract_path;end
                    [authorized,permission]=Check_HeatDriveECC_ColdL8ManifoldGeometry(Build_HeatDriveECC_EighthRound_Defaults(overrides));
                    write_json(fullfile(arm,'cold_L8_geometry_permission.json'),permission);
                    assert(authorized,'HeatDriveECC:ColdL8GeometryPermission','%s',permission.reason);
                end
            end
            [model,options]=Build_HeatDriveECC_EighthRound_Simulink_Model(overrides);
            model_cleanup=onCleanup(@() close_system(model,0));
            distributed_ff_contract=struct();
            distributed_requested=isfield(diagnostic_branch_overrides, ...
                'se_distributed_pressure_feedforward_diagnostic') && ...
                diagnostic_branch_overrides.se_distributed_pressure_feedforward_diagnostic;
            if distributed_requested
                assert(isfield(options.branch,'se_distributed_pressure_feedforward_diagnostic') && ...
                    options.branch.se_distributed_pressure_feedforward_diagnostic, ...
                    'HeatDriveECC:LostControllerOverride', ...
                    'Requested distributed mode was lost during option construction.');
                distributed_ff_contract= ...
                    Configure_HeatDriveECC_DistributedPressureFeedforward(model,options);
                assert(numel(distributed_ff_contract.sources)==21 && ...
                    getSimulinkBlockHandle([model '/ToWorkspace_distributed_pressure_feedforward_MPa'])>0, ...
                    'HeatDriveECC:MissingControllerWiring','Distributed controller was not wired.');
                if isfield(reference_options,'mode')
                    reference_contract=Configure_HeatDriveECC_SEReferenceClosure(model,options,distributed_ff_contract,simulation_start,simulation_stop);
                    write_json(fullfile(arm,'se_reference_contract.json'),reference_contract);
                    distributed_ff_contract.pressure_envelope.PI_flow_target_modified=true;
                    distributed_ff_contract.coherent_PI_reference_contract='se_reference_contract.json';
                    record.se_reference_diagnostic=struct('mode',reference_options.mode, ...
                        'contract_sha256',file_hash(fullfile(arm,'se_reference_contract.json')), ...
                        'integrator_memory_reset',false,'production_recovery_allowed',false);
                end
                write_json(fullfile(arm,'distributed_pressure_ff_contract.json'), ...
                    distributed_ff_contract);
            end
            assert(~isfield(reference_options,'mode') || distributed_requested, ...
                'SE reference closure requires distributed feedforward and its unchanged physical envelope.');
            arm_simulation_mode=simulation_mode;
            % The conservative arm initializes public Simscape operating
            % points. Keep that diagnostic arm in normal mode because
            % accelerator startup cannot guarantee a time-origin-compatible
            % operating point; the native arm remains accelerated.
            if use_endpoint_arm && pipe_energy_targets
                arm_simulation_mode='normal';
            end
            changed={};buffer_records={};buffer_paths={};
            if use_endpoint_arm
                changed={[model '/SMA_PumpInletConnectingPipeVolume'],[model '/SMA_PumpOutletConnectingPipeVolume']};
                for k=1:2
                    assert(strcmp(get_param(changed{k},'SourceFile'),chamber_source), ...
                        'Wrong diagnostic component.');
                end
                if cycle_count==1 && ~endpoint_chamber_diagnostic
                    initial_observation_root=output_root;
                    initial_observation_path=fullfile(initial_observation_root,'native','observations.mat');
                end
                if cycle_count==1 && endpoint_chamber_diagnostic && ...
                        strcmp(name,'conservative') && strcmp(diagnostic_arm,'both')
                    % The endpoint native arm is the authoritative cold-start
                    % observation for the paired arm. The qualified v22 seed
                    % remains a prerequisite, but is not a false provenance
                    % source for this independently generated initial state.
                    initial_observation_root=output_root;
                    initial_observation_path=fullfile(initial_observation_root,'native','observations.mat');
                    assert(isfile(initial_observation_path), ...
                        'Endpoint native cold observation is missing.');
                end
                initial_observation_sha256=file_hash(initial_observation_path);
                record.initialization_source_root=initial_observation_root;
                record.initialization_source_observation_sha256=initial_observation_sha256;
                prior=load(initial_observation_path,'native');
                initial_targets=cell(1,2);
                for k=1:2
                    rows=prior.native(cellfun(@(r) strcmp(r.block_path,changed{k}),prior.native));
                    rho=initial_value(rows,'rho_I','kg/m^3'); u=initial_value(rows,'u_I','J/kg');
                    mass=options.branch.sma_pump_manifold_volume_m3*rho;
                    if pressure_only
                        reference_T=initial_value(rows,'T_I','K');
                        inverse_contract=Configure_HeatDriveECC_PressureOnlyInventoryMap(changed{k},options,reference_T);
                        write_json(fullfile(arm,sprintf('pressure_only_inverse_density_map_%d.json',k)),inverse_contract);
                    end
                    set_param(changed{k},'stored_mass_specify','on','stored_mass_priority','High', ...
                        'stored_mass',num2str(mass,'%.17g'),'stored_mass_unit','kg', ...
                        'stored_energy_specify','on','stored_energy_priority','High', ...
                        'stored_energy',num2str(mass*u,'%.17g'),'stored_energy_unit','J');
                    if scale_inventory
                        assert(mass>0 && mass*u>0,'Require positive physical nominal inventory magnitudes.');
                        set_param(changed{k},'stored_mass_nominal_specify','on', ...
                            'stored_mass_nominal_value',num2str(mass,'%.17g'),'stored_mass_nominal_unit','kg', ...
                            'stored_energy_nominal_specify','on','stored_energy_nominal_value',num2str(mass*u,'%.17g'), ...
                            'stored_energy_nominal_unit','J');
                    end
                    initial_targets{k}=struct('block_path',changed{k},'stored_mass_kg',mass, ...
                        'stored_energy_J',mass*u,'source_time_s',0, ...
                        'source_sha256',initial_observation_sha256);
                    if pressure_only,initial_targets{k}.inventory_reference_temperature_K=reference_T;end
                end
                write_json(fullfile(arm,'cold_inventory_targets.json'),initial_targets);
                if buffer_mass_guess
                    tanks={'ColdFluidBuffer','HotFluidBuffer','SHEXFluidBuffer','SMAHotFluidBuffer'};
                    guesses=cell(size(tanks));
                    for k=1:numel(tanks)
                        p=[model '/' tanks{k}];
                        rows=prior.native(cellfun(@(r) strcmp(r.block_path,p),prior.native));
                        mass=initial_value_any(rows,{'mass','stored_mass'},'kg');
                        assert(strcmp(get_param(p,'mass_specify'),'off') && strcmp(get_param(p,'mass_priority'),'None') && ...
                            strcmp(get_param(p,'level_priority'),'High') && strcmp(get_param(p,'T_I_priority'),'High'), ...
                            'Unexpected original buffer initial-state contract.');
                        guesses{k}=struct('block_path',p,'old_guess',get_param(p,'mass'), ...
                            'old_unit',get_param(p,'mass_unit'),'new_guess_kg',mass, ...
                            'mass_specify','off','mass_priority','None','source_time_s',0, ...
                            'source_sha256',initial_observation_sha256);
                        set_param(p,'mass',num2str(mass,'%.17g'),'mass_unit','kg');
                        if buffer_mass_targets
                            set_param(p,'mass_specify','on','mass_priority','High');
                            guesses{k}.mass_specify='on';guesses{k}.mass_priority='High';
                        end
                    end
                    write_json(fullfile(arm,'buffer_mass_guesses.json'),guesses);
                end
                if conservative_buffers
                    set_param(model,'LoadInitialState','off');
                    buffer_records=Apply_HeatDriveECC_ColdConservativeBuffers(model,prior.native, ...
                        [package '_lib'],buffer_mass_formulation);
                    buffer_paths=cellfun(@(b) b.block_path,buffer_records,'UniformOutput',false);
                    write_json(fullfile(arm,'buffer_replacement_contract.json'),struct('buffers',{buffer_records}, ...
                        'source_sha256',initial_observation_sha256,'source_time_s',0));
                end
                if pipe_energy_targets
                    [cold_public_targets,targets]=Build_HeatDriveECC_ColdInventoryTargets(model,prior.native, ...
                        options.branch.sma_pump_manifold_volume_m3,buffer_records,chamber_source);
                    write_json(fullfile(arm,'public_inventory_targets.json'),struct('targets',{targets}, ...
                        'source_sha256',initial_observation_sha256, ...
                        'has_private_data',hasPrivateData(cold_public_targets),'source_time_s',0));
                    runtime_targets=targets;
                    if nonlinear_inventory
                        [cold_public_targets,runtime_targets,record.nonlinear_inventory_contract]= ...
                            Apply_HeatDriveECC_NonlinearColdInventory(repo,model,targets,output_root);
                        chamber_source='ecc_nonlinear_chamber.conservative_chamber';
                        record.chamber_source_file=chamber_source;
                        record.nonlinear_buffer_source_file='ecc_nonlinear_buffer.conservative_buffer';
                    elseif initial_flux_compensation
                        [cold_public_targets,runtime_targets,record.initial_flux_compensation_contract]= ...
                            Build_HeatDriveECC_ColdInitialFluxCompensation(repo,model,prior.native,targets);
                    end
                    write_json(fullfile(arm,'runtime_inventory_targets.json'),struct('targets',{runtime_targets}, ...
                        'physical_target_count',numel(targets),'translated_target_count', ...
                        12*double(nonlinear_inventory),'compensated_high_target_count', ...
                        125*double(initial_flux_compensation),'source_time_s',0));
                    save(fullfile(arm,'cold_public_targets.mat'),'cold_public_targets','-v7.3');
                end
            end
            names={'L_valve_command','SMA_L_valve_command','SMA_pressure_bias_command', ...
                'SMA_pressure_feedback_enable_command','SMA_pressure_feedback_reset_command', ...
                'SE_stage2_pressure_integrator_output_enable_command', ...
                'SE_stage4_pressure_integrator_enable_command', ...
                'SE_stage4_pressure_integrator_output_enable_command'};
            commands=struct();
            for k=1:numel(names)
                v=evalin('base',names{k}); assert(v.Time(1)==0 && ...
                    abs(v.Time(end)-options.schedule.total_time_s)<=1.0e-9 && ...
                    v.Time(end)>=duration-1.0e-9, ...
                    'Require a schedule covering the declared diagnostic window.');
                commands.(names{k})=struct('time_s',v.Time,'values',v.Data);
            end
            if isfield(options.branch,'se_stage4_commutation_precharge_fraction') && ...
                    options.branch.se_stage4_commutation_precharge_fraction > 0.0
                precharge_values = commands.SE_stage4_pressure_integrator_enable_command.values;
                assert(any(precharge_values > 0.0 & precharge_values < 1.0), ...
                    'Requested Stage4 precharge produced no fractional integrator-enable samples.');
            end
            save(fullfile(arm,'configuration.mat'),'options','commands','-v7.3');
            effective_error_filter=struct('tau_s',evalin('base','pressure_pi_error_filter_tau_s'), ...
                'denominator',get_param([model '/PressurePI_ErrorLag'],'Denominator'));
            if isfield(options.branch,'pressure_pi_error_filter_tau_s')
                assert(abs(effective_error_filter.tau_s-options.branch.pressure_pi_error_filter_tau_s)<1e-12, ...
                    'Pressure error-filter override did not reach the runtime workspace.');
            end
            assert(strcmp(effective_error_filter.denominator,'[pressure_pi_error_filter_tau_s 1]'), ...
                'Pressure error lag does not consume the declared time constant.');
            write_json(fullfile(arm,'effective_error_filter.json'),effective_error_filter);
            log_window_cycles=Resolve_HeatDriveECC_NativeInventoryWindow(state_capture_options,cycle_count,pressure_only,diagnostic_arm,endpoint_all_arms);
            record.simscape_log_window_cycles=log_window_cycles;
            log_window_start=max(simulation_start,simulation_stop-log_window_cycles*10);
            record.simscape_log_window_start_s=log_window_start;
            set_param(model,'LoadInitialState','off','SimscapeUseOperatingPoints','off', ...
                'StartTime','0','StopTime',num2str(simulation_stop,'%.17g'), ...
                'Solver',options.simulation.solver,'FixedStep',num2str(options.simulation.fixed_step_s,'%.17g'), ...
                'SimulationMode',arm_simulation_mode,'ReturnWorkspaceOutputs','on', ...
                'SimscapeLogType','all','SimscapeLogName','simlog','SimscapeLogLimitData','off', ...
                'SimscapeLogToSDI','off', ...
                'SaveFinalState','off','SaveOperatingPoint','off','SaveState','off', ...
                'SaveTime','off','SaveOutput','off','SignalLogging','off');
            if cycle_count>1
                set_param(model,'SimscapeLogLimitData','on', ...
                    'SimscapeLogDataHistory',ceil(log_window_cycles*10/ ...
                    options.simscape.local_solver_sample_time_s)+2);
            end
            if use_endpoint_arm && pipe_energy_targets
                assignin('base','cold_public_targets',cold_public_targets);
                set_param(model,'SimscapeUseOperatingPoints','on','SimscapeOperatingPoint','cold_public_targets');
            end
            state_settings=struct();
            if state_capture_enabled
                state_settings=Configure_HeatDriveECC_DiagnosticStateCapture(model,min(cycle_count,11));
            end
            if ~isempty(fieldnames(buffer_factor_options))
                factor_contract=Apply_HeatDriveECC_BufferColdFactorial(model,buffer_records,buffer_factor_options);
                write_json(fullfile(arm,'buffer_factor_contract.json'),factor_contract);
                record.buffer_factor_options=buffer_factor_options;
                record.buffer_factor_contract_sha256=file_hash(fullfile(arm,'buffer_factor_contract.json'));
            end
            pressure_probe_contract=Instrument_HeatDriveECC_PumpPressureProbes(model,arm);
            stage4_controller_probe_contract= ...
                Instrument_HeatDriveECC_Stage4ControllerProbes(model,arm);
            assert(options.simscape.local_solver_enabled && ...
                strcmp(options.simscape.local_solver_choice,'NE_BACKWARD_EULER_ADVANCER') && ...
                options.simscape.local_solver_sample_time_s==.001,'Require the unchanged local BE solver.');
            set_param(model,'SimulationCommand','update');
            metadata=export_metadata(model,changed,buffer_paths);
            write_json(fullfile(arm,'inventory_metadata.json'),metadata);
            write_json(fullfile(arm,'tl_connectivity.json'),Export_HeatDriveECC_TLConnectivity(model));
            write_json(fullfile(arm,'thermal_connectivity.json'), ...
                Export_HeatDriveECC_TLConnectivity(model,'foundation.thermal.thermal'));
            input=Simulink.SimulationInput(model);
            input=input.setModelParameter('CaptureErrors','on', ...
                'SimulationMode',arm_simulation_mode);
            if use_endpoint_arm && pipe_energy_targets
                input=input.setVariable('cold_public_targets',cold_public_targets);
            end
            if diagnostic_resume
                assert(abs(diagnostic_initial_op.snapshotTime-simulation_start)<=1e-9, ...
                    'Snapshot does not match the absolute segment origin.');
                input=input.setInitialState(diagnostic_initial_op);
            end
            % Persist a pre-sim boundary so a hard MATLAB termination is
            % distinguishable from a completed simulation or a model error.
            write_json(fullfile(arm,'simulation_start.json'),struct( ...
                'schema','heatdrive_ecc_cold_arm_simulation_start_v1', ...
                'arm',name,'cycle_count',completed_cycle_count,'start_time_s',simulation_start,'stop_time_s',simulation_stop, ...
                'simulation_run_completed',false,'observations_exported',false, ...
                'production_recovery_allowed',false, ...
                'started_at',char(datetime("now",'Format', ...
                    "yyyy-MM-dd'T'HH:mm:ss.SSS"))));
            if rebuilt_preflight
                restored=Verify_HeatDriveECC_RebuiltCycleRestore(input, ...
                    state_capture_options.restore_source_root,arm);
                record.rebuilt_cycle_preflight_cases{end+1}=restored;
                clear model_cleanup
                continue
            end
            if log_window_cycles==10
                record.native_logging_step_equivalence=Verify_HeatDriveECC_PassiveLoggingWindow( ...
                    input,diagnostic_initial_op,state_capture_options.restore_source_root,arm,changed,buffer_paths);
            end
            if ~isempty(fieldnames(observation_options))
                record.prepared_stop_time_is_not_an_executed_long_segment=true;
                if sensitivity_continuation
                    record.sensitivity_continuation_result=Verify_HeatDriveECC_SensitivityContinuation( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.observation_preflight_pass=record.sensitivity_continuation_result.experiment_completed;
                    record.prepared_segment_cycle_count=cycle_count;
                    record.stop_time_s=record.sensitivity_continuation_result.last_verified_snapshot_time_s;
                    record.cycle_count=record.stop_time_s/10;record.segment_cycle_count=(record.stop_time_s-200)/10;
                    record.actual_observation_preflight_window_s=[200 record.stop_time_s];
                elseif kernel_cold_comparison
                    assert(strcmp(options.constitutive.diagnostic_step_function,'HeatDriveECC_ConstitutiveStateVectorStep21_KernelCandidate'));
                    initial_probe=Verify_HeatDriveECC_SensitivityColdCase( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    assert(initial_probe.probe_only && initial_probe.coordinate_match_pass && ~initial_probe.full_cycle_gates_evaluated);
                    record.kernel_cold_comparison_result=Verify_HeatDriveECC_KernelColdComparison( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.observation_preflight_pass=record.kernel_cold_comparison_result.pass;
                    record.prepared_segment_cycle_count=cycle_count;
                    record.segment_cycle_count=2;record.cycle_count=2;record.stop_time_s=20;
                    record.actual_observation_preflight_window_s=[0 20];
                elseif independent_sensitivity
                    record.sensitivity_cold_result=Verify_HeatDriveECC_SensitivityColdCase( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.observation_preflight_pass=record.sensitivity_cold_result.experiment_completed;
                    record.prepared_segment_cycle_count=cycle_count;record.segment_cycle_count=0;record.cycle_count=0;record.stop_time_s=.001;
                    if ~observation_options.probe_only,record.segment_cycle_count=20;record.cycle_count=20;record.stop_time_s=200;end
                    record.actual_observation_preflight_window_s=[0 record.stop_time_s];
                elseif strcmp(observation_options.mode,'runtime_boundary_horizon_preflight')
                    record.runtime_horizon_preflight=Verify_HeatDriveECC_RuntimeHorizon( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.observation_preflight_pass=record.runtime_horizon_preflight.pass;
                    record.actual_observation_preflight_window_s=record.runtime_horizon_preflight.full_window_s;
                elseif strcmp(observation_options.mode,'split_preflight')
                    record.observation_preflight_requested=true;
                    record.observation_preflight=Verify_HeatDriveECC_SplitObservation( ...
                        input,diagnostic_initial_op,options,arm,changed,buffer_paths, ...
                        state_settings,observation_options,record.execution_commit);
                    record.observation_preflight_pass=record.observation_preflight.pass;
                    record.actual_observation_preflight_window_s=record.observation_preflight.full_window_s;
                elseif any(strcmp(observation_options.mode,{'runtime_boundary_Tc_candidate','runtime_boundary_Tc_continuation','runtime_boundary_Tc_step'}))
                    record.runtime_Tc_candidate=Run_HeatDriveECC_RuntimeTcPackets( ...
                        input,options,arm,changed,buffer_paths,state_settings,observation_options,record.execution_commit);
                    record.runtime_boundary_warmup_pass=record.runtime_Tc_candidate.pass;
                    record.start_time_s=record.runtime_Tc_candidate.collection_window_s(1);
                    record.stop_time_s=record.runtime_Tc_candidate.collection_window_s(2);
                    record.cycle_count=record.runtime_Tc_candidate.total_cycles;
                elseif strcmp(observation_options.mode,'runtime_boundary_warmup')
                    record.runtime_boundary_warmup=Run_HeatDriveECC_BoundedObservationPackets( ...
                        input,options,arm,changed,buffer_paths,state_settings,observation_options,record.execution_commit);
                    record.runtime_boundary_warmup_pass=record.runtime_boundary_warmup.pass;
                    record.start_time_s=record.runtime_boundary_warmup.collection_window_s(1);
                    record.stop_time_s=record.runtime_boundary_warmup.collection_window_s(2);
                    record.cycle_count=record.runtime_boundary_warmup.total_cycles;
                elseif strcmp(observation_options.mode,'runtime_boundary_cold_family')
                    record.runtime_boundary_family_result=Verify_HeatDriveECC_RuntimeBoundaryColdFamily( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.runtime_boundary_family_completed=record.runtime_boundary_family_result.experiment_completed;
                elseif strcmp(observation_options.mode,'boundary_parameter_probe')
                    record.boundary_parameter_probe=Verify_HeatDriveECC_C72BoundaryParameter( ...
                        input,options,arm,changed,buffer_paths,observation_options,record.execution_commit);
                    record.boundary_parameter_probe_completed=record.boundary_parameter_probe.experiment_completed;
                else
                    record.observation_collection=Run_HeatDriveECC_BoundedObservationPackets( ...
                        input,options,arm,changed,buffer_paths,state_settings,observation_options,record.execution_commit);
                    record.observation_collection_pass=record.observation_collection.pass;
                    record.actual_observation_collection_window_s=record.observation_collection.collection_window_s;
                end
                clear model_cleanup
                continue
            end
            output=sim(input);
            if ~isempty(output.ErrorMessage)
                failure_message=output.ErrorMessage;
                Export_HeatDriveECC_FailedColdObservations(output,model,metadata, ...
                    fullfile(arm,'failed_public_observations.mat'));
                error('HeatDriveECC:ColdDiagnosticSimulationFailed','%s',failure_message);
            end
            native_transport=struct('schema','heatdrive_ecc_native_transport_configuration_v1', ...
                'matlab_release',version('-release'),'SimscapeLogToSDI',get_param(model,'SimscapeLogToSDI'), ...
                'actual_savable',logical(output.simlog.savable), ...
                'actual_exportable',logical(output.simlog.exportable), ...
                'whole_model_logging',get_param(model,'SimscapeLogType'), ...
                'shared_preferences_modified',false,'physical_parameters_modified',false, ...
                'native_ledger_evaluated',false,'production_recovery_allowed',false);
            write_json(fullfile(arm,'native_transport_configuration.json'),native_transport);
            if state_capture_enabled
                state_contract=Save_HeatDriveECC_DiagnosticStateCapture(output,arm,state_settings,simulation_stop);
                record.checkpoint_saved=true;
                record.state_capture_contracts{end+1}=state_contract;
                if state_preflight
                    bounded_cold=isfield(options.branch,'pressure_command_domain_closure_enabled') && ...
                        options.branch.pressure_command_domain_closure_enabled;
                    if bounded_cold
                        mechanism=Evaluate_HeatDriveECC_ColdMechanism(output,options,model,arm,record.execution_commit);
                        record.bounded_cold_mechanism_cases{end+1}=mechanism;
                        if ~mechanism.mechanism_pass
                            write_json(fullfile(output_root,'REJECTED_DO_NOT_RESUME.json'), ...
                                struct('reason','original production mechanism failure', ...
                                'failed_checks',{mechanism.failed_checks},'production_recovery_allowed',false));
                            error('HeatDriveECC:BoundedColdMechanismFailed', ...
                                'New bounded cold mechanism failed; preserve and diagnose without propagation.');
                        end
                    end
                    if ~bounded_cold
                        restored=Verify_HeatDriveECC_CoupledStateRestore(input,output,state_contract,duration,arm);
                        record.state_restore_preflight_cases{end+1}=restored;
                        clear model_cleanup output
                        continue
                    end
                end
            end
            if ~isempty(fieldnames(distributed_ff_contract))
                distributed_ff_contract.simulation_run=true;
                write_json(fullfile(arm,'distributed_pressure_ff_contract.json'), ...
                    distributed_ff_contract);
            end
            if specific_inventory && use_endpoint_arm
                inventory_variables={'stored_mass','stored_energy','T_I','p_I'};
                if nonlinear_inventory
                    inventory_variables={'mass_coordinate','energy_delta','T_I','p_I'};
                end
                tags=cell(1,24);tag_count=0;
                for k=1:numel(changed)
                    assert(strcmp(get_param(changed{k},'SourceFile'),chamber_source),'Chamber source changed during trajectory.');
                end
                for block=[changed(:);buffer_paths(:)].'
                    block_name=extractAfter(block{1},[model '/']);parent=output.simlog.child(block_name);
                    variables=inventory_variables;
                    if strcmp(buffer_mass_formulation,'zero_based_offset') && ismember(block{1},buffer_paths)
                        variables={'mass_offset','stored_energy','T_I','p_I'};
                    end
                    for variable=variables
                        node=parent.child(variable{1});
                        tag_count=tag_count+1;
                        tags{tag_count}=struct('block_name',block_name,'variable_name',variable{1}, ...
                            'tag_names',{node.tagNames},'tag_values',{node.tags});
                    end
                end
                assert(tag_count==24,'Incomplete compiled inventory tag coverage.');
                write_json(fullfile(arm,'compiled_inventory_tags.json'),struct('node_metadata',{tags}, ...
                    'chamber_source_file',chamber_source,'post_simulation_source_verified',true));
            end
            export_clock=tic;
            profile on
            signals=struct(); names=output.who;
            for k=1:numel(names)
                v=output.get(names{k});
                if isa(v,'timeseries'), signals.(names{k})=struct('time_s',v.Time,'values',v.Data);
                elseif isstruct(v) && isscalar(v) && isfield(v,'time') && isfield(v,'signals') && ...
                        isscalar(v.signals) && isfield(v.signals,'values')
                    signals.(names{k})=struct('time_s',v.time,'values',v.signals.values);
                end
            end
            thermal_boundary_signals=extract_observed_thermal_boundaries( ...
                output,options,model);
            control_volume_provenance=struct( ...
                'arm',name,'model_name',model, ...
                'simulation_start_s',simulation_start, ...
                'simulation_stop_s',simulation_stop, ...
                'cycle_count',completed_cycle_count, ...
                'production_recovery_allowed',false, ...
                'source','physical Simscape log plus workspace outputs');
            [control_volume_packet,control_volume_audit]= ...
                Capture_HeatDriveECC_ControlVolumePacket( ...
                    output,options,model,control_volume_provenance,metadata);
            control_volume_file=fullfile(arm,'control_volume_observations.mat');
            save(control_volume_file,'control_volume_packet', ...
                'control_volume_audit','-v7.3');
            write_json(fullfile(arm,'control_volume_observation_contract.json'), ...
                control_volume_audit);
            probe_names=fieldnames(signals);
            probe_names=probe_names(startsWith(probe_names,'pump_pressure_'));
            pressure_probe_signals=struct();
            for probe_idx=1:numel(probe_names)
                pressure_probe_signals.(probe_names{probe_idx})=signals.(probe_names{probe_idx});
            end
            pressure_probe_contract.simulation_run=true;
            pressure_probe_contract.observation_signal_names=probe_names;
            write_json(fullfile(arm,'pump_pressure_probe_contract.json'),pressure_probe_contract);
            record.pressure_probe_contracts{end+1}=pressure_probe_contract;
            controller_probe_names=fieldnames(signals);
            controller_probe_names=controller_probe_names(startsWith( ...
                controller_probe_names,'stage4_'));
            stage4_controller_probe_signals=struct();
            for probe_idx=1:numel(controller_probe_names)
                stage4_controller_probe_signals.(controller_probe_names{probe_idx})= ...
                    signals.(controller_probe_names{probe_idx});
            end
            stage4_controller_probe_contract.simulation_run=true;
            stage4_controller_probe_contract.observation_signal_names= ...
                controller_probe_names;
            write_json(fullfile(arm,'stage4_controller_probe_contract.json'), ...
                stage4_controller_probe_contract);
            record.stage4_controller_probe_contracts{end+1}= ...
                stage4_controller_probe_contract;
            public_file=fullfile(arm,'public_observations.mat');
            save(public_file,'signals','pressure_probe_signals', ...
                'stage4_controller_probe_signals','thermal_boundary_signals','-v7.3');
            public_export_s=toc(export_clock);
            write_json(fullfile(arm,'postprocessing_progress.json'), ...
                struct('phase','public_observations_saved','elapsed_s',toc(export_clock), ...
                'full_collection_pass',false,'production_recovery_allowed',false));
            native_log=output.simlog;
            [native,native_api_profile]=Extract_HeatDriveECC_NativeStorageTraces(native_log,model,false,changed,buffer_paths);
            write_json(fullfile(arm,'native_leaf_api_profile.json'),native_api_profile);
            native_export_s=toc(export_clock)-public_export_s;
            write_json(fullfile(arm,'postprocessing_progress.json'), ...
                struct('phase','native_traces_extracted','elapsed_s',toc(export_clock), ...
                'full_collection_pass',false,'production_recovery_allowed',false));
            [source_traces,boundary_metadata]=Extract_HeatDriveECC_BoundaryTraces(native_log,model);
            boundary_export_s=toc(export_clock)-public_export_s-native_export_s;
            save(fullfile(arm,'observations.mat'),'native','source_traces','boundary_metadata', ...
                'signals','pressure_probe_signals','stage4_controller_probe_signals', ...
                'thermal_boundary_signals','-v7.3');
            if state_preflight && bounded_cold
                persisted=Audit_HeatDriveECC_NativeLedgerPersistence( ...
                    fullfile(arm,'observations.mat'),native,source_traces,boundary_metadata);
                write_json(fullfile(arm,'native_ledger_persistence.json'),persisted);
            end
            record.cases{end+1}=struct('arm',name,'simulation_mode',arm_simulation_mode, ...
                'topology_update_pass',true, ...
                'storage_components',numel(metadata.storage_blocks),'native_trace_count',numel(native), ...
                'source_count',boundary_metadata.source_count, ...
                'pressure_probe_count',numel(probe_names), ...
                'pressure_probe_signal_names',{probe_names}, ...
                'stage4_controller_probe_count',numel(controller_probe_names), ...
                'stage4_controller_probe_signal_names',{controller_probe_names}, ...
                'thermal_boundary_extraction_pass', ...
                    thermal_boundary_signals.extraction_pass, ...
                'thermal_boundary_missing_fields', ...
                    {thermal_boundary_signals.missing_fields}, ...
                'control_volume_observation_path', ...
                    'control_volume_observations.mat', ...
                'control_volume_capture_pass', ...
                    control_volume_audit.capture_pass, ...
                'control_volume_complete', ...
                    control_volume_audit.all_required_control_volume_observations_complete, ...
                'observation_sha256',file_hash(fullfile(arm,'observations.mat')));
            arm_completion=struct('schema','heatdrive_ecc_cold_arm_completion_v1', ...
                'execution_commit',record.execution_commit,'arm',name, ...
                'cycle_count',completed_cycle_count,'start_time_s',simulation_start,'stop_time_s',simulation_stop, ...
                'observation_sha256',file_hash(fullfile(arm,'observations.mat')), ...
                'control_volume_observation_sha256',file_hash(control_volume_file), ...
                'control_volume_capture_pass',control_volume_audit.capture_pass, ...
                'control_volume_complete', ...
                    control_volume_audit.all_required_control_volume_observations_complete, ...
                'completed_at',char(datetime("now",'Format', ...
                    "yyyy-MM-dd'T'HH:mm:ss.SSS")), ...
                'production_recovery_allowed',false, ...
                'scientific_gate_evaluated',false,'do_not_use_as_seed',true, ...
                'do_not_use_for_recovery',true);
            write_json(fullfile(arm,'arm_completion.json'),arm_completion);
            profile off
            measured=profile('info');
            timing_rows=measured.FunctionTable;
            [~,order]=sort([timing_rows.TotalTime],'descend');
            hotspots=cell(1,min(numel(order),30));
            for idx=1:numel(hotspots)
                r=timing_rows(order(idx));
                hotspots{idx}=struct('function_name',r.FunctionName, ...
                    'calls',r.NumCalls,'total_time_s',r.TotalTime);
            end
            write_json(fullfile(arm,'postprocessing_profile.json'), ...
                struct('simulation_already_finished',true,'public_export_s',public_export_s, ...
                'native_export_s',native_export_s,'boundary_export_s',boundary_export_s, ...
                'save_and_hash_s',toc(export_clock)-public_export_s-native_export_s-boundary_export_s, ...
                'functions',{hotspots},'profiling_may_add_overhead',true, ...
                'production_recovery_allowed',false));
            write_json(fullfile(arm,'postprocessing_progress.json'), ...
                struct('phase','complete','elapsed_s',toc(export_clock), ...
                'full_collection_pass',true,'production_recovery_allowed',false));
            % The full observations now contain this regenerable sidecar.
            delete(public_file);
            completed_arms=cellfun(@(c) c.arm,record.cases,'UniformOutput',false);
            write_json(fullfile(output_root,'cold_chamber_progress.json'),struct( ...
                'schema','heatdrive_ecc_cold_chamber_progress_v1', ...
                'execution_commit',record.execution_commit,'cycle_count',completed_cycle_count, ...
                'stop_time_s',simulation_stop,'completed_arms',{completed_arms}, ...
                'last_completed_arm',name,'collection_pass',false, ...
                'scientific_gate_evaluated',false,'production_recovery_allowed',false, ...
                'do_not_use_as_seed',true,'do_not_use_for_recovery',true));
            if state_preflight && bounded_cold
                % All native evidence has been persisted before another sim()
                % can invalidate the vendor log's backing storage.
                restored=Verify_HeatDriveECC_CoupledStateRestore(input,output,state_contract,duration,arm);
                record.state_restore_preflight_cases{end+1}=restored;
            end
            if ~isempty(fieldnames(buffer_factor_options))
                mechanism=Evaluate_HeatDriveECC_ColdMechanism(output,options,model,arm,record.execution_commit);
                record.bounded_cold_mechanism_cases{end+1}=mechanism;
                if ~mechanism.mechanism_pass
                    write_json(fullfile(output_root,'REJECTED_DO_NOT_RESUME.json'),struct( ...
                        'reason','original cold production mechanism failure','failed_checks',{mechanism.failed_checks}, ...
                        'production_recovery_allowed',false,'is_independent_factorial_point',true));
                end
            end
            clear model_cleanup output native source_traces signals pressure_probe_signals stage4_controller_probe_signals measured timing_rows native_api_profile
        end
        assert(strcmp(file_hash(op),contract.checkpoint_sha256) && strcmp(file_hash(raw),contract.result_sha256) && ...
            strcmp(file_hash(overrides.model_path),model_hash),'Frozen authority or canonical model changed.');
        record.c200_result_sha256=contract.result_sha256; record.c200_checkpoint_sha256=contract.checkpoint_sha256;
        record.collection_pass=numel(record.cases)==2;
        record.requested_arm_collection_pass=numel(record.cases)==numel(requested_arms);
        record.state_restore_preflight_pass=state_preflight && ...
            numel(record.state_restore_preflight_cases)==numel(requested_arms) && ...
            all(cellfun(@(c) c.same_model_restore_preflight_pass,record.state_restore_preflight_cases));
        record.rebuilt_cycle_preflight_pass=rebuilt_preflight && ...
            numel(record.rebuilt_cycle_preflight_cases)==numel(requested_arms) && ...
            all(cellfun(@(c) c.rebuilt_complete_cycle_pass,record.rebuilt_cycle_preflight_cases));
    catch ME
        record.error_message=ME.message; record.error_identifier=ME.identifier;
        record.error_report=getReport(ME,'extended','hyperlinks','off');
        if independent_sensitivity
            case_path=fullfile(output_root,'native','sensitivity_cold_case','case_result.json');
            if sensitivity_continuation,case_path=fullfile(observation_options.collection_root,'continuation_result.json');end
            if isfile(case_path)
                current=jsondecode(fileread(case_path));
                if sensitivity_continuation,record.sensitivity_continuation_result=current;else,record.sensitivity_cold_result=current;end
                record.prepared_segment_cycle_count=cycle_count;
                record.stop_time_s=current.last_verified_snapshot_time_s;
                record.cycle_count=record.stop_time_s/10;record.segment_cycle_count=record.cycle_count-20*double(sensitivity_continuation);
            end
        end
    end
    write_json(fullfile(output_root,'cold_chamber_execution.json'),record);
    fprintf('%s\n',jsonencode(struct('collection_pass',record.collection_pass, ...
        'completed_arms',numel(record.cases),'state_restore_preflight_pass',record.state_restore_preflight_pass, ...
        'rebuilt_cycle_preflight_pass',record.rebuilt_cycle_preflight_pass, ...
        'production_recovery_allowed',false, ...
        'result_file',fullfile(output_root,'cold_chamber_execution.json'))));
    observation_preflight_pass=isfield(record,'observation_preflight_pass') && record.observation_preflight_pass;
    observation_collection_pass=isfield(record,'observation_collection_pass') && record.observation_collection_pass;
    boundary_probe_completed=isfield(record,'boundary_parameter_probe_completed') && record.boundary_parameter_probe_completed;
    runtime_family_completed=isfield(record,'runtime_boundary_family_completed') && record.runtime_boundary_family_completed;
    runtime_warmup_pass=isfield(record,'runtime_boundary_warmup_pass') && record.runtime_boundary_warmup_pass;
    assert(record.requested_arm_collection_pass || record.state_restore_preflight_pass || record.rebuilt_cycle_preflight_pass || observation_preflight_pass || observation_collection_pass || boundary_probe_completed || runtime_family_completed || runtime_warmup_pass, ...
        'Cold chamber diagnostic failed; inspect execution JSON.');
end

function metadata=export_metadata(model,changed,buffer_paths)
    metadata=struct('schema','heatdrive_ecc_cold_chamber_inventory_v1','storage_blocks',{{}},'settings_tables',{{}});
    types={'Pipe (TL)','Tank (TL)','Constant Volume Chamber (TL)','Thermal Mass','Conservative Buffer (TL)'};
    modes={'dynamic_compressibility','inertia','mass_type','p_nominal','p_nominal_unit','T_nominal','T_nominal_unit','num_ports','num_inlet','volume_spec'};
    params={'area','length','volume','mass','sp_heat','tank_area','g','inlet_height_A', ...
        'port_area','p_environment','gravity','reference_temperature','auxiliary_depth', ...
        'initial_stored_mass','inventory_reference_temperature','inventory_pressure_grid','inventory_density_grid'};
    for kind=1:5
        blocks=find_system(model,'LookUnderMasks','all','FollowLinks','on','Type','Block','MaskType',types{kind});
        if kind==3, blocks=[blocks(:);changed(:)]; end
        if kind==5, blocks=[blocks(:);buffer_paths(:)]; end
        for k=1:numel(blocks)
            p=blocks{k}; dialog=get_param(p,'DialogParameters');
            row=struct('block_path',p,'mask_type',types{kind},'model_modes',struct(),'mask_parameters',struct(), ...
                'initialization_parameters',struct(), ...
                'conservative_diagnostic',ismember(p,[changed(:);buffer_paths(:)]));
            names=fieldnames(dialog);
            for j=1:numel(names)
                n=names{j};
                if ~isempty(regexp(n,'^(p_I|T_I|u_I|mass|mass_offset|stored_mass|initial_stored_mass|stored_energy|level)(_|$)','once'))
                    row.initialization_parameters.(n)=get_param(p,n);
                end
            end
            for j=1:numel(modes)
                n=modes{j}; if isfield(dialog,n),row.model_modes.(n)=get_param(p,n);end
            end
            for j=1:numel(params)
                n=params{j};
                if isfield(dialog,n)
                    expression=get_param(p,n); row.mask_parameters.(n)=struct('expression',expression, ...
                        'value',slResolve(expression,p),'unit',get_param(p,[n '_unit']));
                end
            end
            metadata.storage_blocks{end+1}=row;
        end
    end
    topology=Export_HeatDriveECC_TLConnectivity(model);
    names={'table_dimensions','T_TLU','T_TLU_unit','T_min_1D','T_max_1D','p_min_1D','p_max_1D', ...
        'p_min_1D_unit','p_max_1D_unit','rho_parameterization_1D','rho_TLU_4','rho_TLU_4_unit', ...
        'beta_const_4','beta_const_4_unit','p_ref_4','p_ref_4_unit','u_parameterization_1D', ...
        'u_TLU_4','u_TLU_4_unit','cp_TLU_5','cp_TLU_5_unit'};
    for k=1:numel(topology.blocks)
        block=topology.blocks{k};
        if strcmp(block.source_file,'foundation.thermal_liquid.utilities.thermal_liquid_settings')
            row=struct('block_path',block.block_path,'parameters',struct());
            for j=1:numel(names),row.parameters.(names{j})=get_param(block.block_path,names{j});end
            metadata.settings_tables{end+1}=row;
        end
    end
    assert(numel(metadata.storage_blocks)==119 && numel(metadata.settings_tables)==2,'Incomplete storage inventory.');
end

function observed=extract_observed_thermal_boundaries(sim_out,options,model)
% Persist a compact physical-log boundary contract alongside public probes.
% The source traces remain the authority; this group only prevents the
% cold-run observation package from silently dropping exchanger Q channels.
    observed=struct('schema','heatdrive_ecc_observed_thermal_boundaries_v1', ...
        'extraction_pass',false,'source_function','Extract_HeatDriveECC_PhysicalLogs', ...
        'missing_fields',{{}},'fields',struct());
    try
        physical=Extract_HeatDriveECC_PhysicalLogs(sim_out,options,model,false);
        observed.time_s=physical.time_s;
        observed.fields=struct();
        observed.fields.shex_source_heat_flow_W=series(physical,'Q_SHEX_source_to_sink_W');
        observed.fields.shex_fluid_heat_flow_W=series(physical,'Q_SHEX_sink_to_fluid_W');
        observed.fields.hhex_se_fluid_heat_flow_W=series(physical,'Q_HHEX_sink_to_SE_fluid_W');
        observed.fields.hhex_sma_fluid_heat_flow_W=series(physical,'Q_HHEX_sink_to_SMA_fluid_W');
        observed.fields.hhex_fluid_heat_flow_W=struct('time_s',physical.time_s, ...
            'values',physical.Q_HHEX_sink_to_SE_fluid_W + ...
                physical.Q_HHEX_sink_to_SMA_fluid_W);
        observed.fields.chex_fluid_heat_flow_W=series(physical,'Q_CHEX_sink_to_fluid_W');
        observed.fields.chex_sensor_native_heat_flow_W=series(physical,'Q_CHEX_sensor_native_W');
        observed.fields.chex_sink_mass_heat_flow_W=series(physical,'Q_CHEX_sink_mass_W');
        observed.fields.shex_buffer_temp_K=series(physical,'SHEX_buffer_T_K');
        observed.fields.hhex_buffer_temp_K=series(physical,'HHEX_buffer_T_K');
        observed.fields.sma_hhex_buffer_temp_K=series(physical,'SMA_HHEX_buffer_T_K');
        observed.fields.chex_buffer_temp_K=series(physical,'CHEX_buffer_T_K');
        observed.fields.shex_mass_flow_kgps=series(physical,'SHEX_mdot_kgps');
        observed.fields.hhex_se_mass_flow_kgps=series(physical,'HHEX_mdot_SE_kgps');
        observed.fields.hhex_sma_mass_flow_kgps=series(physical,'HHEX_mdot_SMA_kgps');
        observed.fields.chex_se_mass_flow_kgps=series(physical,'CHEX_mdot_SE_kgps');
        observed.fields.pump_power_sma_W=series(physical,'pump_power_SMA_W');
        observed.fields.pump_power_se_W=series(physical,'pump_power_SE_W');
        observed.fields.sma_constitutive_heat_flow_21_W=series(physical,'Q_SMA_constitutive_21_W');
        observed.fields.se_constitutive_heat_flow_21_W=series(physical,'Q_SE_constitutive_21_W');
        observed.source_field_map=struct( ...
            'shex_fluid_heat_flow_W','Q_SHEX_sink_to_fluid_W', ...
            'hhex_fluid_heat_flow_W','Q_HHEX_sink_to_SE_fluid_W + Q_HHEX_sink_to_SMA_fluid_W', ...
            'chex_fluid_heat_flow_W','Q_CHEX_sink_to_fluid_W', ...
            'pump_power_sma_W','P*q_A reconstructed by extractor', ...
            'pump_power_se_W','P*q_A reconstructed by extractor');
        observed.extraction_pass=true;
    catch ME
        observed.error_identifier=ME.identifier;
        observed.error_message=ME.message;
        observed.error_report=getReport(ME,'extended','hyperlinks','off');
        observed.missing_fields={'physical_log_extraction_failed'};
    end
end

function value=series(physical,name)
    if ~isfield(physical,name)
        error('HeatDriveECC:MissingObservedBoundaryField', ...
            'Physical extraction did not provide %s.',name);
    end
    values=physical.(name);
    value=struct('time_s',physical.time_s,'values',values);
end

function v=initial_value(rows,name,unit)
    selected=rows(cellfun(@(r) strcmp(r.state_name,name),rows));
    assert(isscalar(selected) && selected{1}.time_s(1)==0,'Require actual native cold initial sample.');
    v=value(simscape.Value(selected{1}.values(1),selected{1}.unit),unit);
    assert(isfinite(v),'Nonfinite cold coordinate.');
end

function v=initial_value_any(rows,names,unit)
    for name_idx=1:numel(names)
        selected=rows(cellfun(@(r) strcmp(r.state_name,names{name_idx}),rows));
        if isscalar(selected)
            assert(selected{1}.time_s(1)==0,'Require actual native cold initial sample.');
            v=value(simscape.Value(selected{1}.values(1),selected{1}.unit),unit);
            assert(isfinite(v),'Nonfinite cold coordinate.');
            return;
        end
    end
    error('HeatDriveECC:MissingColdInitialCoordinate', ...
        'Require one declared native cold initial coordinate.');
end

function write_json(file,value)
    fid=fopen(file,'w','n','UTF-8'); assert(fid>=0,'Cannot save JSON.'); cleanup=onCleanup(@() fclose(fid));
    fprintf(fid,'%s\n',jsonencode(value,'PrettyPrint',true));
end
function hash=file_hash(file)
    digest=java.security.MessageDigest.getInstance('SHA-256'); fid=fopen(file,'rb'); assert(fid>=0,'Missing file.');
    cleanup=onCleanup(@() fclose(fid));
    while ~feof(fid),digest.update(fread(fid,8*1024*1024,'*uint8'));end
    hash=upper(reshape(dec2hex(typecast(digest.digest(),'uint8'),2).',1,[]));
end
function value=canonical_path(path)
    value=char(java.io.File(path).getCanonicalPath());
end
function restore_path(folder,oldpath)
    cd(folder);path(oldpath);
end
