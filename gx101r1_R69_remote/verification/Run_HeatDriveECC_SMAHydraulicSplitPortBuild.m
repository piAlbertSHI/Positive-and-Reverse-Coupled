function record = Run_HeatDriveECC_SMAHydraulicSplitPortBuild()
% Execute only the fresh 3.8 mm hydraulic port build from its manifest.
% This entry point never imports an operating point and never simulates.
    verification_dir = fileparts(mfilename('fullpath'));
    remote_root = fileparts(verification_dir);
    project_root = fileparts(remote_root);
    manifest_path = fullfile(remote_root, 'outputs_storage_audit', ...
        'SMA_hydraulic_split_port_build_inputs_20261125.json');
    manifest = jsondecode(fileread(manifest_path));

    builder_path = fullfile(project_root, strrep(manifest.builder.path, '/', filesep));
    target_model = char(string(manifest.target_model.path));
    selector_inputs = char(string(manifest.selector_fixture.path));
    output_root = char(string(manifest.builder.output_root));
    assert(strcmp(file_sha256(builder_path), upper(manifest.builder.sha256)), ...
        'HeatDriveECC:HydraulicPortBuilderChanged', ...
        'The builder does not match the manifest.');
    assert(strcmp(file_sha256(target_model), upper(manifest.target_model.sha256)), ...
        'HeatDriveECC:HydraulicPortTargetChanged', ...
        'The target model does not match the manifest.');
    assert(strcmp(file_sha256(selector_inputs), upper(manifest.selector_fixture.sha256)), ...
        'HeatDriveECC:HydraulicPortSelectorChanged', ...
        'The selector fixture does not match the manifest.');
    assert(~isfolder(output_root) && ~isfile(output_root), ...
        'HeatDriveECC:HydraulicPortOutputNotFresh', ...
        'The output root must be absent before the one-shot build.');

    addpath(verification_dir, '-begin');
    record = Build_HeatDriveECC_SMAHydraulicSplitPort( ...
        target_model, manifest.target_model.sha256, ...
        selector_inputs, manifest.selector_fixture.sha256, output_root);
    record.wrapper_path = mfilename('fullpath');
    record.wrapper_sha256 = file_sha256(record.wrapper_path);
    record.manifest_path = manifest_path;
    record.manifest_sha256 = file_sha256(manifest_path);
    assert(record.simulation_calls == 0 && ~record.operating_point_imported, ...
        'The structural build must remain MATLAB-free and state-free.');
end

function digest = file_sha256(path_name)
    fid = fopen(path_name, 'rb');
    assert(fid >= 0, 'Cannot open %s.', path_name);
    cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
    md = java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(fid)
        md.update(fread(fid, 1048576, '*uint8'));
    end
    digest = upper(reshape(dec2hex(typecast(md.digest(), 'uint8'), 2).', 1, []));
end
