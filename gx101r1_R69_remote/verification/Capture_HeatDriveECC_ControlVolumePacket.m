function [packet, audit] = Capture_HeatDriveECC_ControlVolumePacket(sim_out, options, model_name, provenance, inventory_metadata)
% Extract the full physical control-volume contract without changing the model.
% A failed capture is recorded as evidence failure and never blocks raw
% diagnostic preservation or grants a recovery/production claim.
    if nargin < 5
        inventory_metadata=[];
    end
    packet = struct('schema','heatdrive_ecc_control_volume_packet_v1', ...
        'capture_pass',false,'diagnostic_only',true, ...
        'production_recovery_allowed',false);
    audit = struct('schema','heatdrive_ecc_control_volume_audit_v1', ...
        'capture_pass',false,'diagnostic_only',true, ...
        'production_recovery_allowed',false, ...
        'all_required_control_volume_observations_complete',false, ...
        'complete_device_first_law_verified',false, ...
        'periodic_steady_state',false,'outer_solve_eligible',false, ...
        'paired_table4_eligible',false, ...
        'claim_boundary','Control-volume capture failed; diagnostic evidence is incomplete.');
    try
        physical = Extract_HeatDriveECC_PhysicalLogs( ...
            sim_out, options, model_name, true, inventory_metadata);
        physical = crop_physical_to_native_window(physical,provenance);
        [packet, audit] = Build_HeatDriveECC_ControlVolumePacket( ...
            physical, provenance);
    catch ME
        audit.error_identifier = ME.identifier;
        audit.error_message = ME.message;
        audit.error_report = getReport(ME,'extended','hyperlinks','off');
    end
end

function physical = crop_physical_to_native_window(physical, provenance)
% Workspace signals may span the full run while native Simscape logs retain
% only the final audited window.  Crop before finite/completeness checks.
    required={'native_log_window_start_s','simulation_stop_s'};
    if ~all(isfield(provenance,required)) || ~isfield(physical,'time_s')
        return;
    end
    time_s=double(physical.time_s(:));
    start_s=double(provenance.native_log_window_start_s);
    stop_s=double(provenance.simulation_stop_s);
    tolerance=32*eps(max([abs(start_s),abs(stop_s),1]));
    selected=time_s>=start_s-tolerance & time_s<=stop_s+tolerance;
    if ~any(selected) || selected(1) && nnz(selected)==numel(time_s)
        return;
    end
    names=fieldnames(physical);
    for idx=1:numel(names)
        name=names{idx};value=physical.(name);
        if isnumeric(value) && size(value,1)==numel(time_s)
            physical.(name)=value(selected,:);
        end
    end
    physical.time_s=time_s(selected);
end
