function contract=Read_HeatDriveECC_CostPhysicalContract(file)
% JSON preserves values, not MATLAB row-vector/cell container orientation.
    contract=jsondecode(fileread(file));
    assert(strcmp(contract.schema,'heatdrive_ecc_endpoint_CV_inventory_v1'));
    contract.type_names=reshape(cellstr(string(contract.type_names)),1,[]);
    contract.type_counts=reshape(double(contract.type_counts),1,[]);
    assert(isequal(contract.type_names,{'Pipe (TL)','Tank (TL)','Constant Volume Chamber (TL)','Thermal Mass'}) && ...
        isequal(contract.type_counts,[46 3 2 46]));
    for entry={'storage_paths','endpoint_chamber_paths','endpoint_buffer_paths','workspace_variables','required_workspace_variables'}
        name=entry{1};contract.(name)=reshape(cellstr(string(contract.(name))),1,[]);
    end
    if isstruct(contract.storage_blocks),contract.storage_blocks=num2cell(contract.storage_blocks);end
    assert(iscell(contract.storage_blocks) && numel(contract.storage_blocks)==97 && ...
        numel(unique(contract.storage_paths))==97 && numel(contract.endpoint_chamber_paths)==2 && ...
        numel(contract.endpoint_buffer_paths)==3);
    declared=cellfun(@(r)r.block_path,contract.storage_blocks,'UniformOutput',false);
    assert(isequal(sort(declared(:)),sort(contract.storage_paths(:))));
end
