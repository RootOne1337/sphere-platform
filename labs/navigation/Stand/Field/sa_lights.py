"""Consensus of elevated highlights in angular coordinates, as a proposal only."""
from Field.sa_bike import TILT,cv2,math,np


def peaks(im,field=114.61):
    w=448;h=w*9//16
    sensor=cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA)
    img=cv2.cvtColor(sensor[:int(h*.386)],cv2.COLOR_BGR2GRAY)
    v=cv2.GaussianBlur(img,(3,3),.79).astype('f')
    a=v-cv2.GaussianBlur(v,(0,0),4.4)
    y,x=np.nonzero((a>12)&(v>33)&(cv2.dilate(a,np.ones((7,13),np.uint8))==a))
    alive=(x>3)&(x<w-4)&(y>2)&(y<img.shape[0]-3)
    x=x[alive];y=y[alive]
    inds=np.argsort(-a[y,x])[:30]
    x=x[inds];y=y[inds]
    f=w*.5/math.tan(math.radians(field/2.))
    u=x-.5*(w-1);z=y-.5*(h-1)
    fw=f*math.cos(TILT)+z*math.sin(TILT)
    up=f*math.sin(TILT)-z*math.cos(TILT)
    return np.column_stack((np.arctan2(u,fw),np.arctan2(up,np.hypot(u,fw)),a[y,x],x,y))


def consensus(left,right):
    if left is None or min(len(left),len(right))<3:return
    # A small pitch change is expected from the translation. A group of lights must
    # share the same horizontal displacement, vertical order and a plausible brightness.
    diff=right[None,:,:3]-left[:,None,:3]
    yaw=diff[:,:,0]
    valid=(abs(diff[:,:,1])<.045)&(abs(yaw)<.48)&(abs(diff[:,:,2])<36.)
    pairs=np.column_stack(np.nonzero(valid))
    if len(pairs)<3:return
    if len(pairs)>156:return
    i,j=pairs.T
    z=yaw[i,j]
    weights=np.minimum(1.,np.minimum(left[i,2],right[j,2])/41.)/(1.+(diff[i,j,1]/.022)**2)
    distance=abs(z[:,None]-z[None,:])
    signal=np.maximum(0.,1.-(distance/.032)**2)@weights
    k=signal.argmax()
    rival=signal[distance[k]>.042].max(initial=0.)
    if signal[k]<1.64 or signal[k]-rival<.86:return
    mask=distance[k]<.025
    # Select unique correspondences by increasing angular error, never a voting
    # majority obtained by counting the same lamp several times.
    indices=[]
    seen=set()
    dest=set()
    for m in np.argsort(distance[k]-.007*weights):
        if not mask[m]or i[m]in seen or j[m]in dest:continue
        indices.append(m);seen.add(i[m]);dest.add(j[m])
    if len(indices)<3:return
    picked=left[i[indices]]
    if np.ptp(picked[:,0])<.31 or np.ptp(picked[:,1])<.045:return
    span=z[indices]
    if np.ptp(span)>.035 or weights[indices].sum()<1.74:return
    motion=float(np.median(span))
    return dict(radians=round(motion,6),count=len(indices),spread=round(float(np.ptp(span)),5),
                lead=round(float(signal[k]-rival),4))


def lights(previous,frame,field):
    found=peaks(frame,field)
    return found,consensus(previous,found)
