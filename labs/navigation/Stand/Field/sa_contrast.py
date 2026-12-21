"""Shared angular filters. Apply the same transform to calibration samples and incoming imagery."""
import numpy as np
from scipy.ndimage import gaussian_filter1d

def signals(image,depth=None,width=192,rows=16,mode=0):
    scale=384//width;step=32//rows
    if 384%width or 32%rows:raise ValueError('Grid dimensions')
    s=image.astype('f')
    if depth is not None:s=np.where(depth>0,s,84.).astype('f')
    y=np.log(s+12.)
    def avg(a,n,axis=2):return gaussian_filter1d(a,n,axis,mode='wrap'if axis==2 else 'nearest',truncate=2.5)
    def g(a,t):return avg(avg(a,t),t*.70,1)
    if depth is None or mode==1:
        y=avg(avg(y,.76*scale/2),.53*step/2,1)[:,::step,::scale]
    else:y=y[:,::step,::scale]
    def high(a,t):return a-avg(a,t)
    def contrast(x,noise=.025):
        return x/np.sqrt(g(x*x,2.4)+noise**2)
    x=g(y,.64)
    u=np.roll(x,-1,2)-np.roll(x,1,2)
    v=np.gradient(x,axis=1)*1.3
    z=np.sqrt(u*u+v*v+.065**2)
    yield 'contrast',contrast(high(x,3.8))
    yield 'detail',high(x,3.2)
    yield 'horizontal',u/z
    yield 'vertical',v/z
    yield 'long',contrast(g(y,.8)-g(y,2.3))
    yield 'ypositive',np.maximum(v,0.)/z
    yield 'polarity',(u*u-v*v)/z**2
    yield 'edge',contrast(y-g(y,1.1))
    yield 'energy',np.sqrt(abs(y-g(y,.9)))
    yield 'yline',abs(v/z)
    yield 'xline',abs(u/z)
    yield 'angled',v/z+u/z*.5
    yield 'angled2',v/z-u/z*.5
    yield 'mix',v/z-.55*contrast(high(x,3.8))+.25*u/z
    yield 'relief',v/z+.55*contrast(high(x,3.8))-.25*u/z

def indexed(x,quant=0,weights=None):
    if weights is None:weights=np.interp(np.arange(x.shape[1])*16/x.shape[1],[0.,2.,8.,12.,16.],[.63,1.,1.,.96,.68]).astype('f')
    y=x-x.mean(-1,keepdims=True)
    s=np.sqrt((y*y).mean(-1,keepdims=True))
    z=(y/(s+s.mean(1,keepdims=True)*.4+.0001)).clip(-2.5,2.5)
    if quant:z=np.rint(z*quant)/quant
    w=z*weights[None,:,None]
    return w/np.sqrt((w*w).sum((1,2),keepdims=True)+100.)
