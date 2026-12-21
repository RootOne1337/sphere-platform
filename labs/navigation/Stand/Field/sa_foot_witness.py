"""Corroborate a dismount with the entire image, beyond repeated road textures."""
from Field.sa_vision import native_f,gray,cv2,np
from Field.sa_strip_ncc import stretch


def distinct(scene,image,eye,h,pitch,w=448):
    height=w*9//16
    rgb,dep,rays=scene.view(eye,h,pitch,w=w,h=height,focal=native_f(w))
    g=stretch(gray(cv2.resize(image,(w,height),interpolation=cv2.INTER_AREA)))
    a=stretch(cv2.GaussianBlur(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),(3,3),.65))
    ok=(dep<108.)&(dep>2.65)&(abs(a)>.28)
    high=(rays[:,:,2]*dep>-1.2)
    result=[]
    for mask in (ok&high,ok&~high):
        b,c=g[mask],a[mask]
        result.append((len(b),round(float((b@c)/max(1.,np.linalg.norm(b)*np.linalg.norm(c))),4)))
    (n1,k1),(n2,k2)=result
    return dict(high=k1,low=k2,support=[n1,n2],confirmed=n1>=300 and n2>=1000 and k1>=.22 and k2>=.24)
def corroborate(scene,image,eye,h,pitch):
    """The place of dismount must be stronger than a competing view on either side.
    An alternative is veto-only. It cannot change the measured stopping position.
    """
    from Field.sa_vision import alignment,valid,bearing,angle
    initial=distinct(scene,image,eye,h,pitch)
    if not initial['confirmed']:return initial
    comparisons=[]
    for step in np.arange(-12,13)*.6:
        if abs(step)<2.:continue
        pos=eye+step*bearing(h)
        az=h
        tilt=pitch
        for w in (256,320,384):
            match=alignment(scene,image,pos,az,tilt,w)
            if not valid(match,w==384):break
            dx=np.asarray(match['shift'])
            pos+=dx[:3]
            az=angle(az+dx[3])
            tilt+=dx[4]
            if abs(tilt-pitch)>.032 or abs(angle(az-h))>.20:break
        else:
            change=float((pos-eye)@bearing(h))
            if abs(change)<1.7:continue
            trial=distinct(scene,image,pos,az,tilt)
            if min(trial['support'])<240:continue
            gap=(initial['high']+initial['low'])-(trial['high']+trial['low'])
            comparisons.append(dict(shift=round(change,3),high=trial['high'],low=trial['low'],gap=round(gap,4)))
    if comparisons:
        winner=min(comparisons,key=lambda x:x['gap'])
        initial.update(alternative=winner,confirmed=winner['gap']>=.09)
    return initial
