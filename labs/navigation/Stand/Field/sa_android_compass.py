"""Re-estimate an Android camera bearing from an already confirmed world position.

No input comes from a session log. The panorama estimates angles only. The caller
must verify the original frame independently before a candidate becomes a fix.
"""
import cv2
import numpy as np
import math
from Field import angle,limit

class Compass:
    def __init__(self):
        self.eye=None
        self.ref=None
        self.scale=112
        self.half=85
        self.span=math.ceil(math.pi*self.scale)

    def structure(self,img):
        g=cv2.GaussianBlur(img.astype('f'),(3,3),.65)
        d=g-cv2.GaussianBlur(g,(0,0),2.6)
        return d/np.sqrt(15.+cv2.GaussianBlur(d*d,(0,0),4.))

    def render(self,scene,eye):
        if self.eye is not None and math.dist(eye,self.eye)<.085:return
        s=self.scale
        az=-np.arange(-self.span-self.half,self.span+self.half+1,dtype='f')/s
        z=-np.arange(-85,86,dtype='f')[:,None]/s
        ray=np.empty((len(z),len(az),3),dtype='f')
        ray[:,:,0]=np.cos(az)
        ray[:,:,1]=np.sin(az)
        ray[:,:,2]=z
        ray/=np.linalg.norm(ray,axis=2,keepdims=True)
        origin=np.broadcast_to(np.array(eye,'f'),(len(z)*len(az),3))
        rgb,_=scene.sample(origin,ray.reshape(-1,3))
        self.ref=self.structure(cv2.cvtColor(rgb.reshape(ray.shape),cv2.COLOR_RGB2GRAY))
        self.eye=np.array(eye)

    def seek(self,scene,im,eye,pitch,focal):
        self.render(scene,eye)
        s=self.scale
        pitch=limit(pitch,-.42,.34)
        mid=round(-s*.88*math.tan(pitch))
        col=np.arange(-self.half,self.half+1,dtype='f')/s
        v0=35
        z=-(np.arange(-v0,v0+1,dtype='f')[:,None]+mid)/s
        cp,sp=math.cos(pitch),math.sin(pitch)
        x=np.cos(col);d=cp*x+sp*z
        u=focal*np.sin(col)/d+319.6
        v=focal*(sp*x-cp*z)/d+170.5
        lum=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        query=cv2.remap(lum,u.astype('f'),v.astype('f'),cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
        q=self.structure(query)
        scores=cv2.matchTemplate(self.ref,q,cv2.TM_CCOEFF_NORMED)
        base=85-v0+mid
        y,x=np.unravel_index(scores.argmax(),scores.shape)
        margin=float(scores[y,x])
        mask=scores.copy()
        for other in (x-2*self.span,x,x+2*self.span):
            if other>=-7 and other<len(mask[0])+7:
                mask[max(0,y-6):y+7,max(0,other-6):other+7]=-1.
        gap=margin-float(mask.max())
        return angle((self.span-int(x))/s),float(pitch+.90*(base-int(y))/s),margin,gap

class Reorientation:
    def __init__(self,seed):
        self.home=Compass()
        self.current=Compass()
        self.origin=np.array(seed['eye'])
        self.focal=seed['focal']
        self.pitch=seed['pitch']
        self.last=-1.e6

    def retry(self,scene,im,t,eye,h,pitch,last):
        from Field.sa_client import clip_pose,credible
        from Field.sa_structures import stable
        from Field import scale
        if t-self.last<.38:return None
        self.last=t
        refs=[(self.current,eye,pitch,'recent')]
        if math.dist(eye,self.origin)>.16:
            refs.append((self.home,self.origin,self.pitch,'start'))
        for compass,point,prior,label in refs:
            yaw,tilt,peak,gap=compass.seek(scene,im,point,prior,self.focal)
            if peak<.27 or gap<.075 or abs(tilt-prior)>.18:continue
            if math.dist(point,eye)>min(1.7,.26+3.8*(t-last)):continue
            test=clip_pose(scene,im,point,yaw,tilt,focal=self.focal)
            if not (credible(test)or stable(test)):continue
            if math.dist(test['eye'],point)>.27 or math.dist(test['eye'],eye)>min(1.70,.26+3.8*(t-last)):continue
            if abs(angle(test['az']-yaw))>.045 or abs(test['pitch']-tilt)>.042:continue
            note=dict(anchor=label,score=scale(peak),gap=scale(gap),secondsSince=scale(t-last),
                      degrees=scale(math.degrees(angle(test['az']-h))))
            return test,note
