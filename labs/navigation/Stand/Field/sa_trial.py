"""Control-response trials on the local, already built game course. Timed keys only."""
from Field.sa_session import run,NATIVE,GAME,CLEAN,status
from Field import *
from scripts.pilot.world_map_lab.record_native_journey import CAPTURE
from contextlib import contextmanager
import re,base64
POINT=r'(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)'
PERSON=re.compile(r'br_observe t=(\d+) xyz='+POINT+r' in_world=(\w+) hp=([\d.]+) driver=(\w+) model=(None|Some)(?:\((?:ModelId\()?(\d+)\)?\))?')
EYE=re.compile(r'br_camera t=(\d+) xyz='+POINT+r' forward='+POINT+r' mode=(\d+) fov=([\d.]+)')
class Observer:
    """Independent, post-run only. Do not pass this log to vision steering."""
    def __init__(self):
        self.body=[];self.eye=[];self.skeleton=[];self.health=[];self.conditions=[]
    def __call__(self,t,line):
        if 'eye_light 'in line:
            self.conditions.append([t,*map(int,line.split('eye_light ')[1].split())])
            return
        if 'eye_health 'in line:
            ms,hp,stars,source=line.split('eye_health ')[1].split(' ',3)
            self.health.append([t,int(ms),float(hp),int(stars),source[:120]])
            return
        if 'eye_sample 'in line:
            self.skeleton.append([t,*map(float,line.split('eye_sample ')[1].split())])
            return
        if m:=PERSON.search(line):
            self.body.append([t,int(m[1]),*map(float,m.group(2,3,4)),m[5]=='true',float(m[6]),m[7]=='true',int(m[9]or 0)])
        if m:=EYE.search(line):
            self.eye.append([t,int(m[1]),*map(float,m.group(2,3,4,5,6,7)),int(m[8]),float(m[9])])
    def export(self,origin):
        def clean(items):return [[round(row[0]-origin,5),*row[1:]]for row in items if row[0]-origin>-.68]
        return dict(body=clean(self.body),eye=clean(self.eye),skeleton=clean(self.skeleton),injuries=clean(self.health),conditions=[[round(a[0]-origin,5),*a[1:]]for a in self.conditions])

@contextmanager
def record(page,name):
    if not name:yield;return
    path=NATIVE/(name+'.webm')
    with path.open('wb')as io:
        page.expose_function('saLocalChunk',lambda s:io.write(base64.b64decode(s)))
        script=getattr(page,'_sphere_record',None)
        if script is not None:del page._sphere_record
        page.evaluate(script or CAPTURE.replace('8000000','14000000'),'saLocalChunk')
        try:yield
        finally:page.evaluate('()=>window.sphereStopVideo()')

def buttons(page,keys,held,origin,changes):
    new=set(keys)
    for k in sorted(held-new):
        page.keyboard.up(k);changes.append([round(time.perf_counter()-origin,5),k,0]);held.remove(k)
    for k in sorted(new-held):
        page.keyboard.down(k);changes.append([round(time.perf_counter()-origin,5),k,1]);held.add(k)
def protocol(name,seq,video=True,overlay=None,bone=False):
    obs=Observer()
    with run('range',observe=obs,overlay=overlay,bone=bone)as page:
        if bone:
            if not obs.skeleton:raise RuntimeError('No real head data')
            page.keyboard.press('F8',delay=85)
            page.wait_for_timeout(650)
            if not obs.skeleton[-1][12]:raise RuntimeError('Eye mount rejected '+str(obs.skeleton[-1]))
        with record(page,name if video else None):
            start=time.perf_counter();held=set();changes=[]
            try:
                for keys,wait in seq:
                    buttons(page,keys,held,start,changes)
                    page.wait_for_timeout(wait)
            finally:buttons(page,[],held,start,changes)
            end=time.perf_counter()-start
        out=dict(keys=changes,elapsed=end,status=status(page),**obs.export(start))
        write(NATIVE/(name+'.json'),out)
        print(name,len(out['body']),len(out['eye']),round(end,2),str(out['body'][-1:]),flush=True)
if __name__=='__main__':
    alt=['AltLeft','w']
    protocol('response',[([],760),(alt,3330),(alt+['d'],120),(alt,1800),(alt+['d'],150),(alt,1600),([],1200),(['w'],1460),([],1250)])
