"""Synthesize SE motion on a conservative two-chamber reduction, not a native gate."""
import argparse
from pathlib import Path

import numpy as np
from scipy import sparse

from Audit_HeatDriveECC_NativeAccumulation import energy_tables
from Audit_HeatDriveECC_NativeWindowLedger import validate_grid
from Audit_HeatDriveECC_SegmentedEvidence import sha256
from HeatDriveECC_TraceColumns import load
from Review_HeatDriveECC_SECompliantCycle import DRIVE, PISTON, scalar
from Run_HeatDriveECC_MechanicalMatrix import write
from Run_HeatDriveECC_ReservoirBracket import verified


STAGES=((2,3.5,1),(4,8.5,-1))
AUDIT=Path(__file__).resolve().parents[1]/'outputs_storage_audit'/'SE_rate_limit_20261118'
EXEC_SHA='223B5E596E9734BABF4854FB0196339C21008E971FA1F3590FCBFBA6833E0A67'
READ_SHA='8F289B17E385621F775F07D5E51BDBCDF2392C733D9613798139E15E97821A28'
EXPS=(.5,1.)


def packet(record):
    r=record['packets']['drive'];f=Path(r['path'])
    if sha256(f)!=r['sha256']:
        raise ValueError('Physical drive packet changed')
    d=load(f);return dict(time=d[PISTON,'x']['time_s'],drive=d)


def pair(data,name,unit):
    return np.column_stack([scalar(data,PISTON,name+'_'+s,unit) for s in 'AB'])


def conductance_shape(dp,exponent):
    regularizer=5e3
    square=dp*dp+regularizer**2
    return dp*square**((exponent-1.)/2.),square**((exponent-3.)/2.)*(regularizer**2+exponent*dp*dp)


def mixed_flow(dp,R,K):
    root=np.sqrt(R*R+4.*K*abs(dp))
    return 2.*dp/(R+root),1./root


def actual_openings(data):
    return np.column_stack([scalar(data,DRIVE,f'opening{i}','1') for i in range(1,7)])


def phase_valves(t,opening_s=.02,closure_s=.01):
    """Independent SE valve clocks; neither route is open in an SMA-only stage."""
    if min(opening_s,closure_s)<=0. or opening_s+closure_s>=1.5:
        raise ValueError('Require finite nonoverlapping valve travel inside each blow')
    channels=np.zeros((len(t),6));waveforms=[]
    for phase,start,_ in STAGES:
        a=t-start
        fraction=np.maximum(0.,np.minimum(np.minimum(a/opening_s,(1.5-a)/closure_s),1.))
        target=slice(0,3) if phase==2 else slice(3,6)
        channels[:,target]=fraction[:,None];waveforms.append(fraction)
    return channels,waveforms


def valve_clock_record(data,dt):
    t=data['time'];cmd=actual_openings(data);rows=[]
    for phase,start,sign in STAGES:
        series=cmd[:,0] if sign>0 else cmd[:,3]
        same=cmd[:,0:3] if sign>0 else cmd[:,3:6]
        if not np.array_equal(same,np.tile(series[:,None],(1,3))):
            raise ValueError('Native valve triplets did not share one physical request clock')
        on=(t>=start-1e-12)&(t<=start+1.65+1e-12)
        j=np.flatnonzero(on&(series>1e-6));whole=np.flatnonzero(on&(series>=.999))
        rows.append(dict(stage=phase,start_s=start,first_open_s=float(t[j[0]]),first_fully_open_s=float(t[whole[0]]),
            last_fully_open_observed_s=float(t[whole[-1]]),last_nonzero_observed_s=float(t[j[-1]]),
            unsettled_opening_delay_s=float(t[whole[0]]-start),
            samples_still_open_after_declared_end=int(np.sum(t[j]>start+1.5+dt/2)),
            closing_not_fully_observed=bool(j[-1]==len(t)-1)))
    return rows


class Exchange:
    """Two stocks share mass only through a passive calibrated series pressure loss."""

    def __init__(self,plan,data,tau,exponent,synchronous=False,conductance_factor=1.,preload_Pa=0.,bed_head=None):
        self.t=data['time'];self.dt=plan['step_s'];validate_grid(self.t,0,10,self.dt)
        self.tau=tau;self.exponent=exponent
        self.p=pair(data,'p','Pa');self.mass=pair(data,'stored_mass','kg')
        flow=pair(data,'mdot','kg/s');self.q=flow[:,1]
        self.x=scalar(data,PISTON,'x','m')
        self.p_start=np.asarray(plan['initial_pressure_Pa']);self.C=np.asarray(plan['compliance_m3_Pa'])
        self.base=np.asarray(plan['cases'][0]['charged_compliance_volume_m3'])+plan['cylinder_dead_volume_m3']
        self.area=plan['piston_area_m2'];self.stroke=plan['physical_maximum_stroke_m']
        self.b=self.dt/(self.dt+tau);self.a=1.-self.b
        self.motion=np.array([-self.area,self.area]);self.base[0]+=self.area*self.stroke
        self.wall_zero=pair(data,'wall_offset','m^3')[0] if tau else self.C*(self.p[0]-self.p_start)
        if np.max(abs(flow.sum(axis=1)))>1e-12 or np.max(abs(np.diff(self.mass,axis=0)-self.dt*flow[1:]))>1e-13:
            raise ValueError('Not an isolated conserved two-stock liquid transfer')
        table=energy_tables(plan['fluid_settings'])['rho'];self.grid=table.grid[1]
        T=pair(data,'T','K');self.density=table((T[:,:,None],self.grid[None,None,:]))
        self.slope=np.diff(self.density,axis=2)/np.diff(self.grid)
        if np.any(self.slope<=0.):
            raise ValueError('Nonmonotone pressure-density table')
        dp=self.p[:,0]-self.p[:,1];shape,_=conductance_shape(dp,exponent)
        self.active=abs(self.q)>1e-7
        if np.any(dp[self.active]*self.q[self.active]<=0.):
            raise ValueError('Frozen routes cannot be fitted with a passive series pressure law')
        if conductance_factor<=0.:
            raise ValueError('Require a positive passive conductance')
        self.conductance=np.zeros_like(self.q)
        self.conductance[self.active]=conductance_factor*self.q[self.active]/shape[self.active]
        self.face=pair(data,'face_rho','kg/m^3')
        self.initial_pressure=self.p[0]+preload_Pa
        if not self.grid[0]<self.initial_pressure.min() or not self.initial_pressure.max()<self.grid[-1]:
            raise ValueError('Common preload outside EOS')
        if preload_Pa:
            self.p_start=self.p_start+preload_Pa
            self.base=self.mass[0]/table(np.column_stack((T[0],self.initial_pressure)))-self.wall_zero
        self.leak=np.copy(self.q)
        self.bed_law=None
        if synchronous:
            # Transfer only the measured fully open loss law; do not divide by nearly-zero onset flow.
            old=self.conductance.copy();self.conductance[:]=0.;self.leak[:]=0.
            _,profiles=phase_valves(self.t)
            for (_,a,sign),command in zip(STAGES,profiles):
                allowed=(self.t>=a)&(self.t<=a+1.5)&(self.q*sign>3e-4)&(old>0.)
                if allowed.sum()<900:
                    raise ValueError('Unidentified fully open resistance of the active route')
                time=self.t[allowed];conductance=old[allowed]
                rate=np.interp(self.t,time,conductance)
                self.conductance+=command**(2.*exponent)*rate
            self.active=self.conductance>0.
        if bed_head is not None:
            if not synchronous or conductance_factor!=1. or bed_head.shape!=self.q.shape or bed_head.min()<=0.:
                raise ValueError('Require matched phase-synchronous laminar-center route with no arbitrary conductance multiplier')
            R=bed_head.copy();K=np.zeros_like(R);opens=actual_openings(data)
            side=(opens[:,0]>=.999,opens[:,3]>=.999);q=abs(self.q);remainder=abs(dp)-bed_head*q
            _,profiles=phase_valves(self.t)
            for (_,a,sign),command,full in zip(STAGES,profiles,side):
                use=(self.t>=a)&(self.t<=a+1.5)&(self.q*sign>3e-4)&full
                if np.sum(use)<900 or np.any(remainder[use]<=0.):
                    raise ValueError('Measured fully open active residual is not positive')
                enabled=command>1e-7
                value=np.interp(self.t[enabled],self.t[use],remainder[use]/q[use]**(1./exponent))/command[enabled]**2
                if exponent==1.:R[enabled]+=value
                else:K[enabled]=value
            self.bed_law=(R,K)

    def exchange_rate(self,k,dp):
        if not self.active[k]:
            return self.leak[k],0.
        if self.bed_law is not None:
            R,K=self.bed_law;return mixed_flow(dp,R[k],K[k])
        shape,grad=conductance_shape(dp,self.exponent);g=self.conductance[k]
        return g*shape,g*grad

    def fluid(self,p,k):
        idx=np.clip(np.searchsorted(self.grid,p)-1,0,len(self.grid)-2)
        grad=self.slope[k,(0,1),idx]
        return self.density[k,(0,1),idx]+grad*(p-self.grid[idx]),grad

    @staticmethod
    def solve_pair(D,g,f_a,f_b):
        d_a,d_b=D;det=d_a*d_b+(d_a+d_b)*g
        return ((d_b+g)*f_a+g*f_b)/det,(g*f_a+(d_a+g)*f_b)/det

    def run(self,x):
        x=np.asarray(x)
        if x.shape!=self.x.shape or not np.isfinite(x).all() or x[0]!=0.:
            raise ValueError('Require a finite native-grid shaft path from the same cold stroke origin')
        p=self.p.copy();p[0]=self.initial_pressure
        q=self.q.copy();m=self.mass.copy();w=np.empty_like(p);w[0]=self.wall_zero
        jac=np.empty_like(p);con=np.zeros_like(q);rho=np.empty_like(p);rho[0]=self.fluid(p[0],0)[0]
        residual=0.
        for k in range(1,len(x)):
            candidate=p[k-1].copy();wall=w[k-1];prior=m[k-1]
            fixed=self.base+self.motion*x[k]+self.a*wall
            for _ in range(15):
                r,slope=self.fluid(candidate,k)
                off=self.b*self.C*(candidate-self.p_start);volume=fixed+off;mass=r*volume
                flux,grad=self.exchange_rate(k,candidate[0]-candidate[1])
                f_a=mass[0]-prior[0]+self.dt*flux;f_b=mass[1]-prior[1]-self.dt*flux
                d=slope*volume+r*self.b*self.C;g=self.dt*grad
                if max(abs(f_a),abs(f_b))<4e-15:
                    break
                candidate-=self.solve_pair(d,g,f_a,f_b)
            else:
                raise ValueError(f'Discrete stock solve unresolved at {self.t[k]:g} s')
            if candidate.min()<self.grid[0] or candidate.max()>self.grid[-1] or volume.min()<=0.:
                raise ValueError(f'Pressure or volume outside physical table at {self.t[k]:g} s')
            p[k],q[k],m[k],w[k],rho[k],jac[k],con[k]=candidate,flux,mass,self.a*wall+off,r,d,g
            residual=max(residual,abs(f_a),abs(f_b))
        return dict(p=p,q=q,mass=m,wall=w,x=x,rho=rho,jac=jac,con=con,mass_step_residual_max_kg=residual)

    def sensitivities(self,run,position_basis):
        """Exact derivative of one converged discrete trajectory with respect to speed knots."""
        derivative=np.zeros((len(self.t),2,position_basis.shape[1]));q=derivative[:,0,:].copy()
        previous_wall=np.zeros_like(derivative[0]);previous_mass=q[0].copy();rho=run['rho']
        for k in range(1,len(self.t)):
            r=rho[k,:,None]*(self.motion[:,None]*position_basis[k]+self.a*previous_wall)
            g=run['con'][k];d=run['jac'][k]
            dp_a,dp_b=self.solve_pair(d,g,previous_mass-r[0],-previous_mass-r[1]);derivative[k]=(dp_a,dp_b)
            q[k]=(g/self.dt)*(dp_a-dp_b)
            previous_mass-=self.dt*q[k]
            previous_wall=self.a*previous_wall+self.b*self.C[:,None]*derivative[k]
        return derivative,q


def basis_for_strokes(plan,data,wide=False,synchronous=False):
    dt=plan['step_s'];t=data['time'];cols=[];accels=[];rows=[]
    opening=phase_valves(t)[0] if synchronous else actual_openings(data)
    core_i,k_i=[round(plan['flow_readback'][key]/dt) for key in ('settled_start_s','settled_end_s')]
    for phase,start,sign in STAGES:
        i=round(start/dt);z=i+round(1.5/dt)
        active,idle=(opening[:,:3],opening[:,3:]) if sign>0 else (opening[:,3:],opening[:,:3])
        allow=np.all(active>=plan['model_installed_valve_open_min'],axis=1)&np.all(idle<=plan['other_route_max'],axis=1)
        window=np.arange(i,z+1);eligible=window[allow[window]]
        lo,hi=([int(eligible[0])-i,int(eligible[-1])-i] if wide or synchronous else [round(u/dt) for u in plan['request_window_in_stage_s']])
        early=[45,70,95] if synchronous else []
        ix=np.unique(np.r_[lo,early,110,140,175,210,235,265,301,385,500,650,800,950,1100,1230,1350,1390,1410,1445,1470,1490,hi]).astype(int)
        if np.any(np.diff(ix)<=0) or not np.all(allow[i+lo:i+hi+1]):
            raise ValueError('Motion knots would run outside an entirely allowed native valve window')
        support=ix*dt
        eye=np.eye(len(support));internal=slice(1,-1);B=np.zeros((len(t),len(support)-2))
        for j in range(B.shape[1]):
            B[:,j]=sign*np.interp((np.arange(len(t))-i)*dt,support,eye[:,1+j],left=0.,right=0.)
        cols.append(B);accels.append(1e-3*np.diff(eye[:,internal],axis=0)/np.diff(support)[:,None])
        rows.append(dict(stage=phase,sign=sign,start=i,stop=z,settled=np.arange(i+core_i,i+k_i+1),
                         hydraulic_support_ix=np.arange(i+1,z+1),knot_indices=ix,knot_times_in_stage_s=support))
    v=np.hstack(cols)
    s=dt*1e-3*np.cumsum(v,axis=0);s[0]=0.
    equality=np.vstack([1e3*(s[row['stop']]-s[row['start']])*row['sign'] for row in rows])
    n0=len(accels[0][0]);n1=len(accels[1][0]);accel=np.block([[accels[0],np.zeros((len(accels[0]),n1))],
                                            [np.zeros((len(accels[1]),n0)),accels[1]]])
    return v,s,equality,accel,rows


def metrics(ex,run,stage,plan):
    sign=stage['sign'];h=stage['hydraulic_support_ix'];k=stage['settled'];side=0 if sign>0 else 1
    q=sign*run['q'];p=run['p'];density=ex.face[:,side]
    err=q[k]/plan['nominal_mass_rate_kg_s']-1.
    return dict(stage=stage['stage'],peak=float(abs(err).max()),RMS=float(np.sqrt(np.mean(err**2))),
        supply_face_volume_mL=float(1e6*ex.dt*np.sum(q[h]/density[h])),
        delivery_frozen_density=True,settled_direction_pass=bool(np.all(q[k]>0.)),
        min_max_abs_pressure_Pa=[float(p[stage['start']:stage['stop']+1].min()),float(p[stage['start']:stage['stop']+1].max())],
        peak_settled_and_transition_flow_g_s=float(1e3*abs(q[h]).max()))


def cone_solve(cost,equalities,linear,norms,bounds):
    import clarabel

    n=len(cost)
    E,rhs_e=equalities;A,rhs_a=linear
    E=list(E);rhs_e=list(rhs_e);A=list(A);rhs_a=list(rhs_a)
    for k,(lo,hi) in enumerate(bounds):
        row=np.zeros(n);row[k]=1.
        if hi is not None and lo==hi:
            E.append(row);rhs_e.append(lo)
        else:
            if lo is not None:A.append(-row);rhs_a.append(-lo)
            if hi is not None:A.append(row);rhs_a.append(hi)
    EA=np.asarray(E);eb=np.asarray(rhs_e);AA=np.asarray(A);ab=np.asarray(rhs_a)
    # Remove trivial inactive samples; normalize all mixed-unit linear rows.
    keep=(np.abs(AA).max(axis=1)>0.)|(ab<0.)
    AA=AA[keep];ab=ab[keep]
    scale=np.maximum(1.,np.maximum(np.abs(AA).max(axis=1),abs(ab)))
    blocks=[EA,AA/scale[:,None]];rhs=[eb,ab/scale]
    cones=[clarabel.ZeroConeT(len(E)),clarabel.NonnegativeConeT(len(AA))]
    for K,c,limit in norms:
        # QR reduces the SOC dimension exactly; no sample is dropped from the RMS.
        R=np.linalg.qr(np.column_stack((K,c)),mode='r')
        matrix=np.pad(-R[:,:K.shape[1]]/limit,((1,0),(0,n-K.shape[1])))
        blocks.append(matrix);rhs.append(np.r_[1.,R[:,-1]/limit])
        cones.append(clarabel.SecondOrderConeT(len(matrix)))
    settings=clarabel.DefaultSettings();settings.verbose=False;settings.max_threads=1;settings.max_iter=160
    solver=clarabel.DefaultSolver(sparse.csc_matrix((n,n)),cost,sparse.csc_matrix(np.vstack(blocks)),np.concatenate(rhs),cones,settings)
    result=solver.solve()
    x=np.asarray(result.x)
    return x,dict(cone_status=str(result.status),cone_iterations=int(result.iterations),
        primal_residual=float(result.r_prim),dual_residual=float(result.r_dual),
        direct_max_eq_defect=float(abs(EA@x-eb).max()),direct_max_inequality_defect=float((AA@x-ab).max(initial=0.)))


def screen_limits(plan,reserve,pressure_pad=25e3,rms_target=.045):
    pmin,pmax=plan['design_corridor_Pa']
    if reserve:
        if not 0.<=pressure_pad<(pmax-pmin)/2 or not 0.<rms_target<=.05:
            raise ValueError('Design margins cannot relax native gates')
        return pmin+pressure_pad,pmax-pressure_pad,.14,rms_target
    return pmin,pmax,.15,.05


def choose(exchanges,paths,x0,plan,basis,accel_cap=None,minimize='volume',target_slack=0.,reserve=False,trust_Pa=None,
           maximum_stroke_m=None,free_stroke=False,pressure_pad=25e3,rms_target=.045,switch_cap_g_s=None):
    v,s,equal,accel,stages=basis;n=v.shape[1];steps=len(v)
    if minimize not in ('stroke','volume','accel'):
        raise ValueError('Unknown feasibility projection')
    amplitude=np.r_[np.zeros(n),float(minimize=='accel'),float(minimize=='volume'),-float(minimize=='stroke')]
    equality=np.pad(equal,((0,0),(0,3)));equality[:,-1]=-1.
    available=plan['physical_maximum_stroke_m'] if maximum_stroke_m is None else maximum_stroke_m
    stroke=1000*available
    p_min,p_max,peak,rms=screen_limits(plan,reserve,pressure_pad,rms_target)
    target=1e6*plan['geometric_full_sweep_m3']
    peak_specs=[];norm_specs=[];fixed_A=[];fixed_b=[]
    def padded(a):
        return np.pad(a,((0,0),(0,3)))
    aa=padded(np.r_[accel,-accel]);aa[:,-3]=-1.
    fixed_A.extend(aa);fixed_b.extend(np.zeros(len(aa)))
    for ex,ref in zip(exchanges,paths):
        dp,dq=ex.sensitivities(ref,s)
        nominal=ref['p']/1e6;pc=nominal-np.einsum('tji,i->tj',dp/1e6,x0);dp=dp/1e6
        for side in range(2):
            r=nominal[:,side];tr=np.inf if trust_Pa is None else trust_Pa/1e6
            peak_specs.append((dp[:,side],pc[:,side],np.maximum(r-tr,p_min/1e6),np.minimum(r+tr,p_max/1e6)))
        for stage in stages:
            sign=stage['sign'];j=stage['settled'];h=stage['hydraulic_support_ix'];face=ex.face[:,0 if sign>0 else 1]
            p=dq[j]*sign/plan['nominal_mass_rate_kg_s'];c=ref['q'][j]*sign/plan['nominal_mass_rate_kg_s']-1.-p@x0
            peak_specs.append((p,c,np.full(len(j),-peak),np.full(len(j),peak)));norm_specs.append((p,c,rms*np.sqrt(len(j))))
            if switch_cap_g_s is not None:
                k=dq[h]*1000.;c=ref['q'][h]*1000.-k@x0
                peak_specs.append((k,c,np.full(len(h),-switch_cap_g_s),np.full(len(h),switch_cap_g_s)))
            if minimize!='stroke':
                integral=(1e6*ex.dt*sign/face[h]) @ dq[h];intercept=float((1e6*ex.dt*sign/face[h])@ref['q'][h]-integral@x0)
                fixed_A.append(np.r_[-integral,0.,-1.,0.]);fixed_b.append(intercept-target)
    active=set()
    for spec,(K,c,lower,upper) in enumerate(peak_specs):
        for i in np.unique(np.r_[np.arange(0,len(c),20),len(c)-1]):
            active.add((spec,int(i)))
    bounds=[(0.,None)]*n+[(0.,accel_cap),((None,None) if minimize=='volume' else (0.,target_slack if minimize=='accel' else 0.)),
                          (0. if minimize=='stroke' or free_stroke else stroke,stroke)]
    for iteration in range(12):
        A=list(fixed_A);b=list(fixed_b)
        for spec,i in sorted(active):
            K,c,low,high=peak_specs[spec];row=np.r_[K[i],0.,0.,0.]
            A.extend((row,-row));b.extend((high[i]-c[i],c[i]-low[i]))
        z,solver=cone_solve(amplitude,(equality,np.zeros(2)),(A,b),norm_specs,bounds)
        if solver['cone_status'] not in ('Solved','AlmostSolved'):
            return None,dict(**solver,reserve=reserve,fixed_accel_cap=accel_cap,trust_Pa=trust_Pa)
        if (not np.isfinite(z).all() or max(solver['direct_max_eq_defect'],solver['direct_max_inequality_defect'])>1e-6
                or z[:n].min()<-1e-6):
            return None,dict(**solver,message='No admissible convex solution within numerical residual limits')
        w=np.maximum(z[:n],0.);added=False;worst=0.
        for j,(K,c,low,high) in enumerate(peak_specs):
            point=K@w+c;violation=np.maximum(point-high,low-point)
            worst=max(worst,float(violation.max()))
            for i in np.argsort(violation)[-15:]:
                if violation[i]>1e-8 and (j,int(i)) not in active:
                    active.add((j,int(i)));added=True
        if not added:
            rms_excess=max((np.linalg.norm(K@w+c)-cap)/np.sqrt(len(c)) for K,c,cap in norm_specs)
            if worst>1e-6 or rms_excess>1e-7 or abs(equal@w-z[-1]).max()>1e-6:
                return None,dict(**solver,message='Exhaustive conic readback rejected numerical solution',
                    max_pointwise_excess=worst,max_RMS_excess=rms_excess)
            return w,dict(**solver,accel_epigraph_m_s2=float(z[-3]),delivery_shortfall_epigraph_mL=float(z[-2]),
                predicted_geometric_travel_mm=float((equal@w).min()),max_actual_accel_m_s2=float(abs(accel@w).max()),
                peak_request_m_s=float(1e-3*abs(v@w).max()),active_sample_constraints=len(active),reserve=reserve,trust_Pa=trust_Pa,
                max_pointwise_excess=worst,max_RMS_excess=rms_excess,sample_count=steps,
                optimization_model='convex exact RMS projection on linearized two-stock dynamics')
    return None,dict(status='Unresolved',message='Remaining unregistered active samples; no physical conclusion')


def continue_stroke(exchanges,paths,origin,plan,basis,cap,reserve,count=10,trust=35e3,stroke_reserve_m=0.,
                    delivery_priority=False,pressure_pad=25e3,rms_target=.045,switch_cap_g_s=None):
    v,S,equality,accel,stages=basis
    w=origin.copy();history=[];walked=[];full=False;previous_delivery=None
    nominal_geom=plan['physical_maximum_stroke_m'];stop_geom=nominal_geom+stroke_reserve_m
    if stroke_reserve_m<0. or stroke_reserve_m*plan['piston_area_m2']>=plan['cases'][0]['charged_compliance_volume_m3'][0]:
        raise ValueError('Cannot preserve the original cold stock when resizing stroke')
    if switch_cap_g_s is not None and switch_cap_g_s<=0.:
        raise ValueError('Require a positive diagnostic limit on full-blow flow magnitude')
    pmin,pmax,peak,rms=screen_limits(plan,reserve,pressure_pad,rms_target)
    def observe(paths,knots):
        rows=[]
        for e,q in zip(exchanges,paths):
            force=e.area*(q['p'][:,0]-q['p'][:,1]);power=force*(v@knots/1000.)
            rows.append(dict(exponent=e.exponent,resistance_model='laminar_SE_bed_plus_residual' if e.bed_law is not None else 'series_proxy',
                pressure_Pa=[float(q['p'].min()),float(q['p'].max())],
                predicted_shaft_positive_J=float(e.dt*np.maximum(power[1:],0.).sum()),
                predicted_shaft_peak_N=float(abs(force).max()),stages=[metrics(e,q,row,plan) for row in stages]))
        dose=min(q['supply_face_volume_mL'] for z in rows for q in z['stages'])
        passed=all(pmin<=z['pressure_Pa'][0] and z['pressure_Pa'][1]<=pmax and all(
            r['peak']<=peak and r['RMS']<=rms and r['settled_direction_pass'] and (
                switch_cap_g_s is None or r['peak_settled_and_transition_flow_g_s']<=switch_cap_g_s) for r in z['stages']) for z in rows)
        passed=passed and abs(accel@knots).max()<=cap+1e-8 and (equality@knots).max()<=stop_geom*1000.+1e-6
        return rows,dose,bool(passed)
    initial,delivery,admit=observe(paths,w)
    if admit:
        walked=initial;previous_delivery=delivery
    for iteration in range(count):
        mode='volume' if full or delivery_priority else 'stroke'
        proposed,info=choose(exchanges,paths,w,plan,basis,accel_cap=cap,minimize=mode,reserve=reserve,trust_Pa=trust,
            maximum_stroke_m=stop_geom,free_stroke=delivery_priority,pressure_pad=pressure_pad,rms_target=rms_target,
            switch_cap_g_s=switch_cap_g_s)
        info['objective']=mode
        if proposed is None:
            history.append(info);break
        gain=float((equality@(proposed-w)).min());info['attempted_travel_gain_mm']=gain
        if mode=='stroke' and gain<1e-3:
            info['reason']='linearized stroke projection cannot increase travel on this basis';history.append(info);break
        fraction=1.;reason=''
        while fraction>=1./64.:
            trial=w+fraction*(proposed-w)
            x=S@trial
            try:
                actual=[e.run(x) for e in exchanges]
            except ValueError as err:
                reason=str(err);fraction*=.5;continue
            measured,delivery,okay=observe(actual,trial)
            if okay and (mode=='stroke' or previous_delivery is None or delivery>previous_delivery+1e-5):
                break
            reason=('Independent nonlinear reduced-path pressure or flow reserve not met' if not okay else
                    'No additional worst-route delivery under independent nonlinear readback');fraction*=.5
        else:
            info['reason']=reason;history.append(info);break
        w=trial;paths=actual;walked=measured;previous_delivery=delivery
        info.update(nonlinear_feasible_fraction=fraction,reconstructed_travel_mm=float((equality@w).min()),
                    actual_max_acceleration_m_s2=float(abs(accel@w).max()),
                    actual_peak_requested_velocity_m_s=float(abs(v@w).max()/1000.),nonlinear_forecasts=measured)
        history.append(info)
        full=stop_geom*1000.-(equality@w).min()<1e-5
    return w,dict(steps=history,last_feasible_forecasts=walked,common_travel_mm=(equality@w).tolist(),
        velocity_knots_mm_s=w.tolist(),screening_accel_cap_m_s2=cap,delivery_priority=delivery_priority,
        unchanged_useful_volume_target_mL=1e6*plan['geometric_full_sweep_m3'],
        hardware_stop_m=stop_geom,stroke_reserve_m=stroke_reserve_m,
        end_cap_volume_offset_A_m3=-plan['piston_area_m2']*stroke_reserve_m,unchanged_cold_total_volume_at_equal_preload=True,
        forecast_pressure_interval_Pa=[pmin,pmax],forecast_peak_limit=peak,forecast_RMS_limit=rms,
        projection_full_blow_flow_cap_g_s=switch_cap_g_s,original_numerical_gates_changed=False,initial_anchor_meets_design_limits=admit)


def inputs():
    e=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
    r=verified(AUDIT/'independent_readback'/'continuous_C1_review.json',READ_SHA)
    spec=verified(AUDIT/'feedback_preregistration'/'damped_C1_contract.json',e['contract_sha256'])
    plan=verified(Path(spec['blow_plan_path']),spec['blow_plan_sha256'])
    rate=verified(Path(spec['rate_limit_plan_path']),spec['rate_limit_plan_sha256'])
    old=verified(Path(rate['baseline_execution_path']),rate['baseline_execution_sha256'])
    if e['OP_imported_or_saved'] or r['restart_eligible'] or not r['rate_intervention_comparison']['admitted_as_single_cycle_rate_intervention']:
        raise ValueError('Require frozen range-limited C1 evidence, not a restart')
    return plan,packet(e),packet(old),rate['time_constant_s'],r


def matched_cross_checks(plan,native_limited,native_instant,tau):
    """Forecast each already-measured wall arm using the other arm's measured route conductance."""
    rows=[];basis=basis_for_strokes(plan,native_limited)
    for exponent in EXPS:
        installed=[Exchange(plan,d,w,exponent) for d,w in ((native_limited,tau),(native_instant,0.))]
        for target,cal in ((installed[0],installed[1]),(installed[1],installed[0])):
            reference=target.run(target.x.copy());kp=target.conductance;active=target.active;leak=target.leak
            target.conductance=cal.conductance;target.active=cal.active;target.leak=cal.leak
            try:
                predicted=target.run(target.x.copy())
            finally:
                target.conductance=kp;target.active=active;target.leak=leak
            forecast=[metrics(target,predicted,s,plan) for s in basis[-1]]
            obs=[metrics(target,reference,s,plan) for s in basis[-1]]
            rows.append(dict(exponent=exponent,target_wall_tau_s=target.tau,fit_wall_tau_s=cal.tau,
                in_sample_pressure_error_max_Pa=float(abs(reference['p']-target.p).max()),
                heldout_pressure_error_max_Pa=float(abs(predicted['p']-target.p).max()),
                heldout_signed_volume_error_mL=[a['supply_face_volume_mL']-b['supply_face_volume_mL'] for a,b in zip(forecast,obs)],
                heldout_signed_RMS_error=[a['RMS']-b['RMS'] for a,b in zip(forecast,obs)],
                same_valve_and_motion_only=True,not_a_new_timing_error_bound=True))
    return rows


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--wide',action='store_true');p.add_argument('--reserve',action='store_true');p.add_argument('--out',type=Path)
    p.add_argument('--synchronous',action='store_true')
    p.add_argument('--wall',choices=('instantaneous','rate_limited'),default='rate_limited')
    p.add_argument('--minimize',choices=('volume','accel','stroke'),default='accel');p.add_argument('--slack',type=float,default=0.)
    p.add_argument('--conductance-factor',type=float,default=1.)
    p.add_argument('--continuation-cap',type=float)
    p.add_argument('--max-projections',type=int,default=10)
    p.add_argument('--stroke-reserve-mm',type=float,default=0.)
    p.add_argument('--delivery-priority',action='store_true')
    p.add_argument('--preload-kPa',type=float,default=0.)
    p.add_argument('--cross-checks',action='store_true')
    p.add_argument('--pressure-margin-kPa',type=float,default=25.);p.add_argument('--rms-design',type=float,default=.045)
    p.add_argument('--transition-limit-gps',type=float)
    p.add_argument('--trajectory-anchor',type=Path);p.add_argument('--anchor-sha256')
    p.add_argument('--laminar-head',action='store_true')
    a=p.parse_args();plan,data,old,tau,review=inputs()
    original_clock=valve_clock_record(data,plan['step_s'])
    if not np.array_equal(actual_openings(data),actual_openings(old)):
        raise ValueError('The two observed references did not use the same routing')
    if a.cross_checks:
        result=dict(schema='ecc_se_wall_surrogate_heldout_qualification_v1',native_valve_clock=original_clock,
                    source_sha256=sha256(Path(__file__)),execution_sha256=EXEC_SHA,
                    heldout_checks=matched_cross_checks(plan,data,old,tau),qualifies_an_unobserved_trajectory=False)
        if a.out:write(a.out,result)
        print(result,flush=True);raise SystemExit(0)
    if a.wall=='instantaneous':data,tau=old,0.
    basis=basis_for_strokes(plan,data,a.wide,a.synchronous)
    bed=None;head_evidence=None
    if a.laminar_head:
        from HeatDriveECC_SELaminarHead import laminar_head
        if a.wall!='rate_limited' or not a.synchronous:
            raise ValueError('Mixed head law requires its native rate-limited observations and a declared new valve clock')
        e=verified(AUDIT/'round_storage_closeout'/'continuous_C1_execution.json',EXEC_SHA)
        bed,head_evidence=laminar_head(e,plan,data['time'],pair(data,'mdot','kg/s')[:,1])
    ex=[Exchange(plan,data,tau,n,synchronous=a.synchronous,conductance_factor=a.conductance_factor,
                 preload_Pa=1000.*a.preload_kPa,bed_head=bed) for n in EXPS]
    paths=[e.run(e.x.copy()) for e in ex]
    v,s,equality,accel,stages=basis
    for e,path in zip(ex,paths):
        print('change from recorded C1',e.exponent,'max Pa',abs(path['p']-e.p).max(),'max kg/s',abs(path['q']-e.q).max(),flush=True)
    ref=scalar(data,PISTON,'v','m/s')
    origin=[]
    for row in stages:
        origin.extend(1e3*abs(ref[row['start']+row['knot_indices'][1:-1]]))
    origin=np.array(origin)
    if abs(s@origin-ex[0].x).max()>1e-11:
        raise ValueError('Speed basis does not reproduce the frozen native shaft trajectory')
    if a.trajectory_anchor:
        anchor=verified(a.trajectory_anchor,a.anchor_sha256)
        if (anchor['reference_execution_sha256']!=EXEC_SHA or anchor['synchronous_valve_arm']!=a.synchronous
                or anchor['wall']!=a.wall or anchor['stages']!=[dict(stage=z['stage'],times_in_stage_s=z['knot_times_in_stage_s'].tolist()) for z in stages]):
            raise ValueError('Incompatible motion knots; no stock, heat or private state can be imported')
        origin=np.asarray(anchor['velocity_knots_mm_s']);x=s@origin
        if origin.shape!=(v.shape[1],) or np.any(origin<0.) or abs(x[-1])>1e-10 or x.min()<-1e-9:
            raise ValueError('Invalid immutable motion coefficient vector')
        paths=[e.run(x) for e in ex]
    if a.continuation_cap is not None:
        _,result=continue_stroke(ex,paths,origin,plan,basis,a.continuation_cap,a.reserve,count=a.max_projections,
                                 stroke_reserve_m=a.stroke_reserve_mm/1000.,delivery_priority=a.delivery_priority,
                                 pressure_pad=1000.*a.pressure_margin_kPa,rms_target=a.rms_design,switch_cap_g_s=a.transition_limit_gps)
        result.update(schema='ecc_se_full_stroke_reduced_nomination_v1',native_valve_clock=original_clock,
                      synchronous_valve_arm=a.synchronous,wall=a.wall,wall_tau_s=tau,
                      counterfactual_common_preload_Pa=1000.*a.preload_kPa,
                      conductance_factor=a.conductance_factor,reference_execution_sha256=EXEC_SHA,
                      program_sha256=sha256(Path(__file__)),cold_initial_only=True,qualified_as_native=False,
                      reused_motion_only_anchor_sha256=a.anchor_sha256,laminar_head_witness=head_evidence,
                      stages=[dict(stage=z['stage'],times_in_stage_s=z['knot_times_in_stage_s'].tolist()) for z in stages])
        if a.out:write(a.out,result)
        print({k:result[k] for k in ('common_travel_mm','last_feasible_forecasts','screening_accel_cap_m_s2')},flush=True)
        raise SystemExit(0)
    w,result=choose(ex,paths,origin,plan,basis,minimize=a.minimize,target_slack=a.slack,reserve=a.reserve,
                    pressure_pad=1000.*a.pressure_margin_kPa,rms_target=a.rms_design)
    print(result,flush=True)
    if w is not None:
        # Carry the complete native-grid position, not a mass or wall-state restart.
        for e in ex:
            x=s@w;candidate=e.run(x);print(e.exponent,[metrics(e,candidate,j,plan) for j in stages],flush=True)
    if a.out:
        write(a.out,result)
