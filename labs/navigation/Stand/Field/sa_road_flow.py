"""Monocular motion prior on both sides of the pavement, independent of global pose."""
from Field.sa_strip_ncc import TILT,stretch,score,np,cv2,math,gray
from Field.sa_strip_ncc import estimate,coast,grade_seed,dark,preload
from functools import lru_cache

@lru_cache(maxsize=3)
def rays(field,w):
    h=w*9//16
    f=w*.5/math.tan(math.radians(field*.5))
    y,x=np.mgrid[0:h,0:w].astype('f')
    u=(x+.5)/w;v=(y+.5)/h
    ok=(abs(u-.5)>.23)&(abs(u-.5)<.44)&(v>.58)&(v<.87)
    j,i=np.nonzero(ok)
    right=(x[j,i]-.5*(w-1))/f
    q=(y[j,i]-.5*(h-1))/f
    fw=math.cos(TILT)+math.sin(TILT)*q
    up=math.sin(TILT)-math.cos(TILT)*q
    return f,j,i,np.column_stack((right,fw,up))

def frame(im,w=384):
    return stretch(gray(cv2.resize(im,(w,w*9//16),interpolation=cv2.INTER_AREA)))

def grid(distance,yaw,grade):
    # Reproject current pavement samples to the preceding frame. This
    # order keeps features close to the imager origin on a forward move.
    d,a=np.broadcast_arrays(np.asarray(distance,'f').reshape(-1,1),np.asarray(yaw,'f'))
    return np.column_stack([z.ravel()for z in (-d*np.sin(a*.5),-d*np.cos(a*.5),-d*grade,-a)]).astype('f')

def match(previous,image,field,turn,grade,expected):
    if previous is None or abs(turn)>.102 or abs(grade)>.22:return
    f,j,i,xyz=rays(field,image.shape[1])
    dist=1.575/(xyz[:,1]*grade-xyz[:,2])
    sample=image[j,i]
    good=(abs(sample)>.25)&(dist>1.)&(dist<7.)
    if good.sum()<1250:return
    pts=np.column_stack(((xyz*dist[:,None])[good],sample[good])).astype('f')
    test=np.arange(len(pts))%3==0
    data=pts[~test]
    a=np.linspace(-.15,max(1.7,min(2.4,expected+.67)),35)
    d=grid(a,turn+np.array([-.018,0.,.018]),grade)
    small=data[::max(1,len(data)//380)].copy()
    top=score(previous,small,f,d)
    n=int(top.argmax())
    if top[n]<.20:return
    t=-d[n,1];yaw=-d[n,3]
    for m in (1.,.34):
        proposals=grid(t+np.arange(-5,6)*.014*m,yaw+np.arange(-3,4)*.005*m,grade)
        small=data[::max(1,len(data)//630)].copy()
        top=score(previous,small,f,proposals)
        n=int(top.argmax())
        t=-proposals[n,1];yaw=-proposals[n,3]
    verify=grid(t+np.array([0.,-.13,.13,-.31,.31]),yaw,grade)
    proof=[]
    for sign in (-1,1):
        select=pts[test&(sign*pts[:,0]>0.)]
        if len(select)<175:return
        z=score(previous,select,f,verify)
        proof.append([z[0],z[0]-max(z[1:])])
    worst=np.min(proof,axis=0)
    if worst[0]<.25 or worst[1]<.08:return
    return float(t),float(yaw),[round(float(z),4)for z in worst]

def advance(previous,im,field,turn,grade,expected,dt):
    current=frame(im)
    if previous is None or not all(math.isfinite(x)for x in (field,turn,grade,expected,dt)):
        return current,None
    if not 0.<dt<.245 or not 0.<=expected<=2. or abs(grade)>.135 or not 1.<field<179.:
        return current,None
    hit=match(previous,current,field,turn,grade,expected)
    if not hit:return current,None
    t,yaw,proof=hit
    if not all(math.isfinite(x)for x in (t,yaw,proof[0],proof[1])):return current,None
    if proof[0]<.46 or proof[1]<.145 or abs(t-expected)>.82 or t<-.06 or abs(yaw-turn)>.027:
        return current,None
    return current,dict(metres=round(t,5),radians=round(yaw,6),support=proof,prior=round(expected,5))
