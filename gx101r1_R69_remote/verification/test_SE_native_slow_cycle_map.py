import unittest

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from Probe_HeatDriveECC_SENativeSlowCycleMap import FrozenWaveform


def fixture(tank=False):
    time=np.linspace(0.,.4,5); T=np.array([280.,300.,320.]); p=np.array([8e5,9e5])
    u=4000.*T[:,None]+np.zeros((len(T),len(p)))
    rho=(1000.-.5*(T-300.))[:,None]+np.zeros((len(T),len(p)))
    props={k:RegularGridInterpolator((T,p),z) for k,z in [('u',u),('rho',rho)]}
    temp=np.array([300.,301.,300.2,300.7,301.2]); pres=np.full_like(time,8.5e5)
    flow=np.array([0.,.002,-.002,0.,.001]); M=.1+np.r_[0.,np.cumsum(np.diff(time)*flow[1:])]
    V=M/(1000.-.5*(temp-300.)); C=4.; g_area=2500.; E_el=.1+time
    df=dict(auxiliary_J_K=C,reference_temperature_K=300.,conductance_kg_s=.0004)
    U=M*4000.*temp+E_el+C*(temp-300.)
    if tank:
        df.update(environment_Pa=pres[0],half_g_over_area=g_area)
        U+=(pres+g_area*M)*V
    work=3.+time; heat=.2*time; phi=np.r_[0.,np.diff(U)/np.diff(time)]-work-heat
    return dict(time=time,temperature=temp,pressure=pres,port_pressure=pres,mass=M,energy=U,mdot=flow,
                phi=phi,heat=heat,volume=V,work=work,elastic=E_el),props,df


class FrozenMapTests(unittest.TestCase):
    def test_reconstructs_affine_and_reciprocal_density_inventories(self):
        for tank in (False,True):
            trace,props,df=fixture(tank)
            m=FrozenWaveform(trace,props,df,[.2,.4]); result=m.advance(trace['energy'][0],trace['mass'][0])
            for name,tol in [('energy',5e-10),('temperature',1e-11),('mass',1e-16),('volume',1e-16)]:
                np.testing.assert_allclose(result[name],trace[name],rtol=0,atol=tol)

    def test_independent_initial_perturbation_closes_known_BE_update(self):
        trace,props,df=fixture()
        m=FrozenWaveform(trace,props,df,[.2,.4]); shift=20.
        result=m.advance(trace['energy'][0]+shift,trace['mass'][0]); error=shift
        for k,dt in enumerate(np.diff(trace['time']),1):
            error/=1+dt*m.out_weight[k]*4000./(trace['mass'][k]*4000.+df['auxiliary_J_K'])
            self.assertAlmostEqual(error,result['energy'][k]-trace['energy'][k],places=9)
        self.assertNotEqual(result['mass'][0],result['mass'][-1])

    def test_conservative_update_does_not_project_to_the_table_edge(self):
        trace,props,df=fixture(True)
        m=FrozenWaveform(trace,props,df,[.2,.4]); e=m.initial_energy_at(280.,trace['mass'][0])
        with self.assertRaises(ValueError):
            m.advance(e-1.,trace['mass'][0])
