"""Numerical parity oracle for the existing frozen 32-substep material kernel.

The continuous caloric reference reuses its existing phase RHS, not this frozen
temperature advance. This separates constitutive-law and time-splitting claims.
"""
import numpy as np
from Reference_HeatDriveECC_CaloricCoupling import compatibility,reduced_phase_rates


def frozen_advance(inputs,contract):
    u=np.asarray(inputs,dtype=float)
    if u.shape!=(253,) or not np.isfinite(u).all():raise ValueError('Expected the frozen 253-value material interface')
    t=u[0];ta,tr=u[1:22],u[22:43];xa,xr=u[43:64].copy(),u[64:85].copy()
    if t<0 or min(xa.min(),xr.min())<0 or max(xa.max(),xr.max())>1:raise ValueError('Invalid frozen initial material state')
    stage=int(np.searchsorted(np.cumsum(contract['stage_durations_s']),t%10,side='right'))+1
    g,materials,kinetics=contract['geometry'],contract['materials'],contract['kinetics']
    mass_a=contract['solid_mass_kg']['SMA']/21;mass_r=contract['solid_mass_kg']['SE']/21
    c=compatibility(xa,xr,g,materials);energy=np.zeros((21,4));h=.001/32;clamps=0
    def rates(a,r):
        return reduced_phase_rates(ta,tr,a,r,compatibility(a,r,g,materials),materials,kinetics,stage)
    def bound(x):
        nonlocal clamps
        clamps+=int(np.count_nonzero((x<0)|(x>1)))
        return np.clip(x,0,1)
    for _ in range(32):
        old_a,old_r,old_c=xa.copy(),xr.copy(),c
        k1a,k1r=rates(xa,xr);k2a,k2r=rates(bound(xa+.5*h*k1a),bound(xr+.5*h*k1r))
        k3a,k3r=rates(bound(xa+.75*h*k2a),bound(xr+.75*h*k2r))
        xa=bound(xa+h*((2/9)*k1a+(1/3)*k2a+(4/9)*k3a))
        xr=bound(xr+h*((2/9)*k1r+(1/3)*k2r+(4/9)*k3r));c=compatibility(xa,xr,g,materials)
        energy[:,0]+=-mass_a*materials['SMA']['Delta_h_J_per_kg']*(xa-old_a)
        energy[:,1]+=-mass_r*materials['SE']['Delta_h_J_per_kg']*(xr-old_r)
        energy[:,2]+=c['sigma_a_Pa']*(c['epsilon_a']-old_c['epsilon_a'])*g['S_a_m2']*g['L_a_m']/21
        energy[:,3]+=c['sigma_r_Pa']*(c['epsilon_r']-old_c['epsilon_r'])*g['S_r_m2']*g['L_r_m']/21
    a,r=materials['SMA'],materials['SE'];ca,cr=kinetics['drive_width_a_Pa'],kinetics['drive_width_r_Pa']
    sa=a['T_As_K']+(a['T_Ms_K']-a['T_As_K'])*xa;sr=r['T_As_K']+(r['T_Ms_K']-r['T_As_K'])*xr
    pa=a['C_A_Pa_per_K']*(ta-sa)-c['sigma_a_Pa'] if stage<3 else c['sigma_a_Pa']-a['C_M_Pa_per_K']*(ta-sa)
    pr=c['sigma_r_Pa']-r['C_M_Pa_per_K']*(tr-sr) if stage<3 else r['C_A_Pa_per_K']*(tr-sr)-c['sigma_r_Pa']
    ra,rr=rates(xa,xr)
    y=np.r_[-(energy[:,0]+energy[:,2])/.001,(-energy[:,1]+energy[:,3])/.001,xa,xr,
        np.full(21,c['sigma_a_Pa']),np.full(21,c['sigma_r_Pa']),c['epsilon_a'],c['epsilon_r'],pa,pr,ra,rr]
    return y,clamps
