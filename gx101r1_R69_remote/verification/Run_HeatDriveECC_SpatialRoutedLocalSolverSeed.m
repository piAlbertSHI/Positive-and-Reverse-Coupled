function record = Run_HeatDriveECC_SpatialRoutedLocalSolverSeed(authority_path, output_root)
% Run one authority-bound 10 s seed with an explicit 1 ms Simscape local solver.
    authority = jsondecode(fileread(authority_path));
    execution = jsondecode(fileread(authority.created_from_execution.path));
    repo = fileparts(fileparts(mfilename('fullpath')));
    c2 = execution.c2_inputs;
    candidate = execution.candidate_library;
    adapter = execution.adapter_target_package;
    template = authority.model;
    private_inventory = execution.private_endpoint_inventory_json;
    record = Run_HeatDriveECC_SpatialRoutedFullShort( ...
        repo, c2.path, c2.sha256, candidate.path, candidate.sha256, ...
        output_root, 'template_override', [], false, {}, true, [], ...
        adapter.path, true, 'route_cold_temperature', private_inventory, ...
        10, 0.001, template.path, template.sha256, '', '', true, 'accelerator');
end
