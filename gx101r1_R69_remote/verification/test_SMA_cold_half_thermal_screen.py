import hashlib
from pathlib import Path
import tempfile
import unittest

import h5py
import numpy as np

from Run_HeatDriveECC_SMAColdHalfThermalScreen import DT, N, gate_schedule, increment, phase_step, sha256


class ColdHalfThermalTests(unittest.TestCase):
    def test_signed_open_boundary_and_wall_cancel_the_interior_faces(self):
        flow=np.array([.05,.05,.05])
        cp=np.array([4100.,4200.,4300.])
        tf=np.array([[1.,2.,3.],[3.,4.,5.]])
        ta=np.array([[8.,9.,10.],[1.,2.,3.]])
        supply=np.array([100.,-200.])
        gd,gc=np.full(3,4.),np.full(3,25.)
        rate,q,b=increment(flow,cp,cp,tf,ta,gc,gd,np.zeros(3),supply)
        np.testing.assert_allclose(b,.05*(supply-cp[0]*tf[:,0]))
        np.testing.assert_allclose(rate.sum(1)-q.sum(1),b,atol=1e-12,rtol=0.)

    def test_zero_stress_fixed_temperature_recovers_exact_signed_latent_law(self):
        p=dict(stiffness=np.zeros(2),signed=np.repeat([-1.,1.],N),stress_ratio=np.ones(2),
            strain=np.ones(2*N),modulus=np.ones(2*N),As=np.full(2*N,300.),span=np.zeros(2*N),
            slope=np.ones(2*N),width=np.ones(2*N),rate=np.full(2*N,8.),volume=np.ones(2*N),
            latent=np.full(2*N,20.))
        x=np.full((2,2*N),.5)
        t=np.repeat([280.,320.],N)
        y,w=phase_step(x,t,p,32)
        analytic=.5*np.exp(-8.*(-np.expm1(-20.))*DT)
        np.testing.assert_allclose(y[:,:N],1.-analytic,rtol=0.,atol=1e-13)
        np.testing.assert_allclose(y[:,N:],analytic,rtol=0.,atol=1e-13)
        np.testing.assert_allclose(w,20.*(y-x)/DT,rtol=0.,atol=1e-13)

    def test_readback_authenticates_each_zero_order_held_gate_waveform(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'workspace.mat'
            t=np.array([0.,1.,2.],dtype='<f8')
            profiles={'hold':np.array([1e6,2.,2.]),'cool':np.array([.01,4.,1e6])}
            with h5py.File(p,'x') as f:
                f['sma_pipe_fa']=3e-5
                for name,q in profiles.items():
                    f[name+'_time_s']=t
                    f[name+'_values']=q
            hashes={name:hashlib.sha256(t.tobytes()+q.tobytes()).hexdigest().upper() for name,q in profiles.items()}
            origin=dict(path=str(p),sha256=sha256(p))
            sampled,area=gate_schedule(origin,hashes,tuple(profiles),np.array([0.,.5,1.2,2.]))
            np.testing.assert_array_equal(sampled,[1e6,1e6,4.,1e6])
            self.assertEqual(area,3e-5)
            with self.assertRaisesRegex(ValueError,'waveforms'):
                gate_schedule(origin,dict(hashes,hold='wrong'),tuple(profiles),t)


if __name__=='__main__':
    unittest.main()
