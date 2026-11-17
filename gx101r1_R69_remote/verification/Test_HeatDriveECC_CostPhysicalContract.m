function result=Test_HeatDriveECC_CostPhysicalContract(file)
    contract=Read_HeatDriveECC_CostPhysicalContract(file);
    assert(isrow(contract.type_names) && isrow(contract.type_counts) && isrow(contract.storage_paths));
    assert(isequal(contract.type_counts,[46 3 2 46]) && numel(contract.storage_blocks)==97);
    assert(all(ismember(contract.required_workspace_variables,contract.workspace_variables)));
    result=struct('typed_JSON_contract_preflight_pass',true,'storage_paths',97, ...
        'source_physical_values_modified',false,'simulation_performed',false);
    disp(jsonencode(result));
end
