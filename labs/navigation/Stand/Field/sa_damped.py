"""Visual steering with the measured residual response after releasing a key."""
from Field import *
from Field.sa_response import inputs,history,features,HORIZON,PAST,FUTURE,DT

PROFILE=RESULTS/'summary-sa-response.json'
class Damp:
    def __init__(self):
        a=read(PROFILE)
        if a['source']!=digest(SOURCE/'sa_response.py')or abs(a['seconds']-HORIZON)>1e-8:
            raise ValueError('Different response model')
        self.b=np.asarray(a['coefficients'])
        if self.b.shape!=(4*(1+PAST+FUTURE),)or not np.isfinite(self.b).all():
            raise ValueError('Invalid response profile')
        self.sha=digest(PROFILE)
        self.last=0;self.reversed=-math.inf
        self.flush()
    def flush(self):
        self.last=0;self.active=0;self.stamp=-math.inf;self.reversed=-math.inf
    def predict(self,t,lag,speed,rate,events,interval):
        # The brake and accelerator do not alter the steering state. Retain the
        # last value even if a key has been held longer than the response window.
        e=[]
        for item in reversed(events):
            if item[1]not in ('a','d'):continue
            e.append(item)
            if item[0]<t-.55:break
        state=inputs(e[::-1])
        ending=t+lag
        neutral=history(np.array([t]),state,cut=np.array([ending]))
        u=t+np.arange(-PAST,FUTURE+1)*DT
        order=np.diff(np.minimum(np.maximum(u-ending,0.),interval))/DT
        commands=neutral+np.array([-1.,0.,1.])[:,None]*order
        prediction=features(np.full(3,speed),np.full(3,rate),commands)@self.b
        return float(prediction[1]),float((prediction[2]-prediction[0])*.5)
    def steer(self,t,lag,speed,rate,course,follow,tangent,lateral,events,row):
        interval=.082
        if t-self.stamp>.25:self.flush()
        self.stamp=t
        residual,increment=self.predict(t,lag,speed,rate,events,interval)
        if not math.isfinite(residual+increment)or increment<.002 or lag>.15:return
        # Current look-ahead already points along a curved chord. A fraction
        # of its signed angle helps keep steering through a sustained bend.
        same=course*follow>0 and tangent*follow>0
        feed=limit(follow*.085,-.055,.055)if same else 0.
        need=course+feed-residual
        sign=1 if need>=0 else -1
        switch=sign*self.last<0
        straight=abs(follow)<.063 and abs(tangent)<.10 and abs(lateral)<.45
        threshold=max(.038 if straight else .030,increment*.55)
        if sign==self.active:threshold*=.82
        if switch:threshold+=.022 if t-self.reversed<.43 else .009
        # Release before a counter-steer. The next frame observes the new yaw.
        if self.active*sign<0 and abs(need)<.155:threshold=max(threshold,.156)
        decision=sign if abs(need)>threshold else 0
        if decision:
            if switch:self.reversed=t
            self.last=decision
        self.active=decision
        row.update(steerPredict=scale(need),released=scale(residual),pulse=scale(increment),
                   gated=scale(threshold),feed=scale(feed),decided=decision)
        return decision
