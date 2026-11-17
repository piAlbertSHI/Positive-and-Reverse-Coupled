function result=Export_HeatDriveECC_CurrentMaterialParity(repo,folder)
% Execute the frozen material function only; no model, simulation or OP import.
    file=fullfile(folder,'material_parity_inputs.json');spec=jsondecode(fileread(file));
    contract=jsondecode(fileread(fullfile(folder,'current_caloric_contract.json')));
    output=fullfile(folder,'MATLAB_material_parity.json');assert(~isfile(output));
    configured=load(spec.source_options_file,'options');options=configured.options;
    verify(spec.source_options_file,spec.source_options_sha256);
    verify(contract.source_runtime_path,contract.source_runtime_sha256);
    runtime=jsondecode(fileread(contract.source_runtime_path));
    for k=1:numel(runtime.loaded_project_sources)
        row=runtime.loaded_project_sources(k);verify(row.path,row.sha256);
    end
    addpath(repo,fullfile(repo,'verification'));
    [status,commit]=system(sprintf('git -C "%s" rev-parse HEAD',repo));assert(status==0);
    outputs=cell(1,numel(spec.cases));
    for k=1:numel(spec.cases)
        row=spec.cases(k);u=double(row.input(:));assert(numel(u)==253);
        outputs{k}=struct('stage',row.stage,'output',HeatDriveECC_StableKernelCandidate(u,options));
    end
    result=struct('schema','heatdrive_ecc_current_material_native_parity_v1','execution_commit',strtrim(commit), ...
        'producer_sha256',file_hash([mfilename('fullpath') '.m']),'inputs_sha256',file_hash(file), ...
        'contract_sha256',file_hash(fullfile(folder,'current_caloric_contract.json')), ...
        'source_options_sha256',file_hash(spec.source_options_file),'cases',{outputs}, ...
        'frozen_material_source_sha256',file_hash(fullfile(repo,'verification','HeatDriveECC_StableKernelCandidate.m')), ...
        'simulation_or_model_loaded',false,'complete_state_imported',false,'production_recovery_allowed',false);
    f=fopen(output,'w','n','UTF-8');assert(f>=0);clean=onCleanup(@() fclose(f));
    fprintf(f,'%s\n',jsonencode(result,'PrettyPrint',true));clear clean
    disp(jsonencode(struct('material_cases',numel(outputs),'output',output,'production_recovery_allowed',false)));
end
function verify(file,expected),assert(strcmp(file_hash(file),expected),'Frozen source changed: %s',file);end
function h=file_hash(file)
    f=fopen(file,'rb');assert(f>=0);clean=onCleanup(@() fclose(f));d=java.security.MessageDigest.getInstance('SHA-256');
    while ~feof(f),d.update(fread(f,1048576,'*uint8'));end
    h=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
end
