"""Calibrate camera appearance into the three immutable descriptor spaces.

Convolutions wrap in azimuth only. Inference reads numeric weights and
image samples, without camera history, labels or location candidates.
"""
import numpy as np
from scipy.ndimage import gaussian_filter1d
from Field import CACHE,digest,read

def features(rgb):
    if rgb.shape[1:]!=(32,384,3):raise ValueError('Angular lattice')
    a=rgb.astype('f')
    lum=a@np.array([.30,.55,.15],'f')
    log=np.log(lum+10.)
    def low(x,s):
        return gaussian_filter1d(x,s,axis=2,mode='wrap',truncate=2.5)
    def shrink(x):
        return gaussian_filter1d(low(x,.68),.58,axis=1,mode='nearest',truncate=2.5)[:,::2,::2]
    def normal(x):
        t=x-x.mean(2,keepdims=True)
        return t/np.sqrt((t*t).mean(2,keepdims=True)+.0016)
    r=(a[:,:,:,0]-a[:,:,:,1])/(lum+21.)
    b=(a[:,:,:,2]-a[:,:,:,1])/(lum+21.)
    q=shrink(log)
    delta=q-low(q,3.8)
    dev=np.sqrt(low(delta**2,4.)+.00064)
    lum2=low(log,1.3)
    detail=shrink(np.abs(log-lum2))
    az=np.roll(q,-1,2)-np.roll(q,1,2)
    v=np.gradient(q,axis=1)
    mag=np.sqrt(az*az+v*v+.0016)
    alt=np.broadcast_to(np.linspace(1.,-1.,16,dtype='f')[None,:,None],q.shape)
    out=[alt,q-4.,normal(q),3.*shrink(r),3.*shrink(b),normal(shrink(b-r)),
         delta/dev,dev*4.,az/mag,v/mag,detail*12.,normal(detail),normal(mag),
         normal(np.gradient(low(q,.9),axis=1))]
    return np.stack(out,1).astype('f').clip(-4.,4.)

def simulate(x,weights):
    # Filter a circular image using small matrix products with 3-by-3 kernels.
    # No training runtime is needed on the navigation path.
    n=x.shape[0]
    for i in range(len(weights)//2):
        w,b=weights['w'+str(i)],weights['b'+str(i)]
        if w.shape[1]!=x.shape[1]:raise ValueError('Invalid feature map')
        k=w.shape[-1]
        if k==3:
            q=np.pad(x,((0,0),(0,0),(1,1),(0,0)),mode='edge')
            q=np.concatenate([q[:,:,:,-1:],q,q[:,:,:,:1]],3)
            q=np.lib.stride_tricks.sliding_window_view(q,(3,3),axis=(2,3))
        elif k==1:q=x[:,:,:,:,None,None]
        else:raise ValueError('Invalid filter size')
        y=q.transpose(0,2,3,1,4,5).reshape(n*16*192,-1)@w.reshape(len(b),-1).T
        x=(y+b).reshape(n,16,192,len(b)).transpose(0,3,1,2)
        if i+1<len(weights)//2:x=np.maximum(x,x*.10)
    if x.shape[1]!=3 or not np.isfinite(x).all():raise ValueError('Invalid response')
    return x

def packed(out):
    def one(a):
        u=a-a.mean(-1,keepdims=True)
        p=.5*(u[:,:,::2]+u[:,:,1::2])
        return p/np.maximum(np.linalg.norm(p,axis=(1,2),keepdims=True),.001)
    return (one(out[:,0]),one(out[:,1]),one(out[:,2,:8]))
