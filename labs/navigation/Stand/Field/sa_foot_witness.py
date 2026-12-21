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
