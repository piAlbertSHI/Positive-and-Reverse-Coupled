function Test_HeatDriveECC_PrescribedSETransport()
    ticks=(0:20000)';t=ticks*.001;phase=mod(ticks,10000)*.001;alpha=zeros(size(t));v=zeros(numel(t),6);
    for k=1:2
        starts=[3.5 8.5];s=starts(k);a=min(max((phase-s)/.15,0),1).*min(max((s+1.5-phase)/.15,0),1);
        alpha=alpha+a;v(:,(1:3)+3*(k-1))=repmat(a,1,3);
    end
    options=struct('branch',struct('m_dot_se_the_kg_per_s',.0032,'m_dot_se_chex_kg_per_s',.0032), ...
        'schedule',struct('tau_cycle_s',10));
    [commands,record]=Build_HeatDriveECC_PrescribedSETransport(options,timeseries(alpha,t),timeseries(v,t));
    assert(numel(commands)==2 && all(commands{1}.Data<=0) && all(commands{2}.Data<=0));
    assert(max(abs(commands{1}.Data.*commands{2}.Data))==0);
    for k=1:2
        assert(abs(record.commands{k}.first_cycle_commanded_mass_kg-.00432)<1e-14);
        assert(isequal(commands{k}.Time,t) && isequal(commands{k}.Data(1:10000),commands{k}.Data(10001:20000)));
    end
    assert(~record.shared_piston_position_or_volume_constraint_implemented && ...
        ~record.paper_rectangular_flow_equivalence_claimed && ~record.production_recovery_allowed);
    invalid=alpha;invalid(10)=-1;reject(@() Build_HeatDriveECC_PrescribedSETransport(options,timeseries(invalid,t),timeseries(v,t)));
    invalid=v;invalid(4000,:)=1;reject(@() Build_HeatDriveECC_PrescribedSETransport(options,timeseries(alpha,t),timeseries(invalid,t)));
    bad=options;bad.branch.m_dot_se_chex_kg_per_s=.0033;
    reject(@() Build_HeatDriveECC_PrescribedSETransport(bad,timeseries(alpha,t),timeseries(v,t)));
    disp('PRESCRIBED_SE_TRANSPORT_UNIT_TESTS_PASS');
end
function reject(call)
    rejected=false;try,call();catch,rejected=true;end;assert(rejected);
end
