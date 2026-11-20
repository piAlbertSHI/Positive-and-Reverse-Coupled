function cmds=Read_HeatDriveECC_SMARoutedCommands(model,horizons)
% Sign the actual From Workspace sources, including their absolute clocks.
    b=find_system(model,'LookUnderMasks','all','FollowLinks','on','BlockType','FromWorkspace');
    names=unique(cellfun(@(k)get_param(k,'VariableName'),b,'UniformOutput',false));
    assert(isequal(sort(names(:)),sort(fieldnames(horizons))));
    cmds=struct();
    for k=1:numel(names)
        n=names{k};x=evalin('base',n);assert(isa(x,'timeseries'));
        assert(isequal([x.Time(1) x.Time(end)],horizons.(n)(:).'));
        d=java.security.MessageDigest.getInstance('SHA-256');
        d.update(typecast(double(x.Time(:)),'uint8'));d.update(typecast(double(x.Data(:)),'uint8'));
        cmds.(n)=upper(reshape(dec2hex(typecast(d.digest(),'uint8'),2).',1,[]));
    end
end
