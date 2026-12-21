"""Isolated test page. Hooks only a local, ephemeral browser context, never the served lab."""
from Field import *
from contextlib import contextmanager
import tempfile,base64
from probe import browse,sync_playwright
import cv2

@contextmanager
def viewer(detail=960):
    if detail not in (320,640,960):raise ValueError(detail)
    with tempfile.TemporaryDirectory(dir=TEMP,prefix='field-view-',ignore_cleanup_errors=True) as temp,sync_playwright() as pw:
        ctx=browse(pw,temp)
        try:
            p=ctx.pages[0]
            p.on('pageerror',lambda exc:print(str(exc)[:160],flush=True))
            def inject(r):
                resp=r.fetch()
                r.fulfill(response=resp,body=resp.text()+'\nwindow.field={T,assets,cameraCanvas,profile};')
            p.route('**/stand.mjs*',inject)
            p.goto('http://127.0.0.1:8937/?vehicle=faggio&detail='+str(detail),wait_until='domcontentloaded',timeout=25000)
            p.wait_for_function('window.standReady && window.field?.assets',timeout=25000)
            p.evaluate("""()=>{const {assets:a,cameraCanvas:c}=field;
                if(c.width!==1920||c.height!==1080)throw Error('Incorrect camera size');
                a.vehicle(null);
                field.profile('day');
                field.sensorFov=a.camera.fov;
                field.reset=()=>{a.camera.fov=field.sensorFov;a.camera.updateProjectionMatrix();a.vehicle(null)};
                return a.stats();
            }""")
            yield p
        finally:ctx.close()

def load_area(p,xyz,weather):
    t=time.perf_counter()
    meta=p.evaluate("""async ({pos,weather})=>{
        const {profile,assets:a}=field;
        const mode=profile(weather);
        await a.ensure(...pos);
        return {...a.stats(),clip:mode.farClip,fog:mode.fogStart,profile:mode.name};
    }""",dict(pos=list(map(float,xyz)),weather=weather))
    return dict(**meta,seconds=scale(time.perf_counter()-t))

def image_bytes(p,pose):
    return base64.b64decode(p.evaluate("""pose=>{
        const {assets:a,cameraCanvas:c}=field;
        a.draw(pose);return c.toDataURL('image/jpeg',.94).split(',')[1];
    }""",list(map(float,pose))))

def views(p,eye,yaw,pitch,n=8):
    for j in range(n):
        yield image_bytes(p,[*eye,yaw-j*math.tau/n,pitch])

def decode(bytes_,size=(640,360),gray=False):
    arr=cv2.imdecode(np.frombuffer(bytes_,np.uint8),0 if gray else 1)
    if arr is None or arr.shape[:2]!=(1080,1920):raise RuntimeError('invalid input')
    return cv2.resize(arr,size,interpolation=cv2.INTER_AREA)

def pilot():
    label=sys.argv[1]if len(sys.argv)>1 else 'quarter-material'
    a=np.load(RUNS/(label+'.npz'))['pose']
    q=a[int(sys.argv[2]) if len(sys.argv)>2 else 0];eye=q[1:4].copy();eye[2]+=1.55
    with viewer() as p:
        print(load_area(p,eye,'day'),flush=True)
        stats=p.evaluate("""()=>{const {assets:a,T}=field;const s=a.scene;
            a.vehicle([0,0,0],0,true);
            const m=s.getObjectByName('wheel_rear');
            const gl=a.renderer.getContext(),info=gl.getExtension('WEBGL_debug_renderer_info');
            const models=[];
            if(m) {let car=m;while(car.parent!==s)car=car.parent;
                car.position.set(0,0,0);car.rotation.set(0,0,0);car.updateMatrixWorld(true);
                car.traverse(o=>{if(o.isMesh||o.name){const b=new T.Box3().setFromObject(o);
                if(!b.isEmpty())models.push([o.name,o.position.toArray(),b.min.toArray(),b.max.toArray()].map(v=>Array.isArray(v)?v.map(x=>+x.toFixed(3)):v))}});}
            a.vehicle(null);
            return {models,gpu:info?gl.getParameter(info.UNMASKED_RENDERER_WEBGL):'n/a',camera:[a.camera.fov,a.camera.aspect],
                version:T.REVISION,lights:s.children.filter(o=>o.isLight).map(o=>[o.type,o.position.toArray(),o.intensity])};
        }""")
        print(stats['gpu'],stats['version'],stats['lights'],stats['camera'],len(stats['models']),flush=True)
        write(CACHE/'webgl.json',stats)
        now=time.perf_counter()
        for b in views(p,eye,q[4],-.085,4):
            print(len(b),round(time.perf_counter()-now,3),flush=True);now=time.perf_counter()
        print(p.evaluate('()=>field.assets.renderer.info.render'))
if __name__=='__main__':pilot()
