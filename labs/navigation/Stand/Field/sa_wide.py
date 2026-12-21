"""Paired first-person lens trials on the same actor. Only the local test camera changes."""
from Field.sa_long import *
from Field.sa_lens import check as optical_measure
from Field.sa_optics import optimize
from Field.sa_sweep import LiveSweep,native_f,F
from Field.sa_overlap import bearings
from Field.sa_benchmark import grade as grade_fix
from Field.sa_places import Places,fixtures
from functools import lru_cache

# Measured from the client archives. The seated lens has no independent reference.
OPTICS={0:(70.,PITCH),1:(114.61,math.radians(-16.80)),2:(115.02,math.radians(-10.06))}
def select_lens(page,profile):
    if profile not in OPTICS:raise ValueError(profile)
    for _ in range(profile):
        page.keyboard.press('F6',delay=86)
        page.wait_for_timeout(145)
    page.wait_for_timeout(810)

def save_packet(tag,images,times,elapsed,observer,origin):
    dest=NATIVE/(tag+'-ring.npz')
    meta=NATIVE/(tag+'-truth.json')
    if dest.exists()or meta.exists():raise FileExistsError(tag)
    np.savez(dest,times=times,**{f'v{j}':cv2.imencode('.jpg',im,[cv2.IMWRITE_JPEG_QUALITY,96])[1]for j,im in enumerate(images)})
    log=observer.export(origin)
    for k in log:log[k]=[p for p in log[k]if -.15<p[0]<elapsed+.25]
    write(meta,dict(seconds=elapsed,source=digest(dest),**log))
    return log

def paired(tag,location='town'):
    if not re.fullmatch('[a-z0-9-]+',tag)or list(NATIVE.glob(tag+'-?-ring.npz')):raise FileExistsError(tag)
    code,_,_=cases[location]
    fixture=getroute(code)
    setup=preset()[0]
    setup.update(scenario('lens',fixture,12,1,traffic_test=True)[0])
    obs=Observer()
    packets=[]
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=86);page.wait_for_timeout(810)
        cam=Camera(page);cam.get()
        for profile in (0,1,2):
            if profile:select_lens(page,1)
            key=tag+'-'+str(profile)
            t,still=cam.get()
            cv2.imwrite(str(NATIVE/(key+'.png')),still)
            st=time.perf_counter()
            images,times,duration=photograph(page,cam)
            page.wait_for_timeout(165)
            log=save_packet(key,images,times,duration,obs,st)
            lens=sorted(set(r[-1]for r in log['eye']))
            print(key,'reported',lens,'duration',duration,flush=True)
            packets.append(dict(key=key,profile=profile,reported=lens,shot=duration))
    for row in packets:
        try:
            m=optical_measure(row['key'])
            f,q=OPTICS[row['profile']]
            row.update(measured=m,deltaField=scale(abs(m['horizontalDeg']-f)),deltaPitch=scale(abs(m['pitchDeg']-math.degrees(q))))
            row.update(passLens=bool(row['deltaField']<.7 and row['deltaPitch']<.7 and m['residualHeldOutPx']['p50']<1.6))
        except ValueError as ex:row.update(passLens=False,error=str(ex))
    save('sa-'+tag,dict(location=location,results=packets,standOnly=True,
        limits='Paired camera projection, no claim of Android lighting or movement equivalence. First-person views measured from pixels.'))
    print('confirmed',sum(p['passLens']for p in packets),flush=True)

@lru_cache(maxsize=8)
def remap(width,height,field,pitch,reference,focal):
    # Project actual, measured rays to the chosen pinhole. Never fill areas outside the sensor.
    x=(np.arange(width,dtype='f')[None,:]-(width-1)*.5)/focal
    y=(np.arange(height,dtype='f')[:,None]-(height-1)*.5)/focal
    d=reference-pitch
    z=math.cos(d)+y*math.sin(d)
    f=width*.5/math.tan(math.radians(field*.5))
    u=(width-1)*.5+f*x/z
    v=(height-1)*.5+f*(y*math.cos(d)-math.sin(d))/z
    v=np.broadcast_to(v,u.shape)
    if z.min()<=0:raise ValueError('Camera does not see requested arc')
    return cv2.convertMaps(u.astype('f'),v.astype('f'),cv2.CV_16SC2)

class WideCamera:
    def __init__(self,page,profile,*,sensor=False):
        self.raw=Camera(page,sensor=sensor)
        self.profile=profile;self.riding=False
    def get(self):
        stamp,image=self.raw.get()
        self.observed=(image,OPTICS[self.profile][0])if self.riding else None
        return stamp,forward(image,self.profile,self.riding)

def forward(image,profile,riding=False):
    if not profile:return image
    field,pitch=OPTICS[profile]
    reference=PITCH
    if riding:pitch=reference=math.radians(-10.)
    h,w=image.shape[:2]
    return cv2.remap(image,*remap(w,h,field,pitch,reference,native_f(w)),cv2.INTER_LINEAR)

def raw_sweep(frames,times,profile):
    if not profile:return prepare(frames,times)
    tic=time.perf_counter()
    field,q=OPTICS[profile]
    try:
        ids,angles,proof=bearings(frames,times,field,q)
    except ValueError as ex:
        # The narrower common region still supplies a complete sequence of overlapping views.
        ids,angles,proof=relative([forward(im,profile)for im in frames],times)
        proof.update(method='features',fallback=str(ex))
        if proof.get('interpolated'):
            # A wide frame still covers the gap. A guessed bearing, however,
            # must never count as a measurement in the pose verifier.
            keep=~np.isin(ids,proof['interpolated'])
            if keep.sum()<12 or not keep[0]:raise ValueError('Too few measured bearings')
            ids=ids[keep];angles=angles[keep]
            from Field.sa_angular import refine
            from Field.rings import polar
            angles,details=refine([frames[i]for i in ids],angles,field,q)
            proof.update(count=len(ids),measuredDegrees=np.degrees(angles).round(2).tolist(),subpixel=details)
            _,ok=polar([frames[i]for i in ids],angles,q,384,np.linspace(.232,-.88,32,dtype='f'),320./math.tan(math.radians(.5*field)))
            if ok.mean()<.975:raise ValueError('Missing angular coverage after excluding interpolated frames')
    f=320./math.tan(math.radians(.5*field))
    # Retain all camera cuts for independent confirmation. Use eight roughly equal
    # directions at the map focal length for the coarse GPU search.
    nearest=np.abs((angles[None,:]+np.arange(8)[:,None]*math.tau/8+math.pi)%math.tau-math.pi)
    indices=np.unique(nearest.argmin(1))
    if len(indices)<7:raise ValueError('Too few directions in wide sweep')
    images=[frames[i]for i in ids]
    converted=[]
    for j in indices:
        img=cv2.resize(images[j],(640,360),interpolation=cv2.INTER_AREA)
        converted.append(cv2.remap(img,*remap(640,360,field,q,q,F),cv2.INTER_LINEAR))
    sweep=LiveSweep(converted,angles[indices])
    sweep.pitch=q;sweep.original=(images,angles)
    sweep.focal640=f
    proof.update(prepared=scale(time.perf_counter()-tic),lens=profile)
    return sweep,proof

def verify_catalogue(tag):
    bank=Places(fixtures())
    summary=[]
    for p in (0,1,2):
        name=tag+'-'+str(p);version='optical'
        path=NATIVE/f'{name}-{version}.json'
        if path.exists():raise FileExistsError(path)
        tic=time.perf_counter();frames,ts=packet(name)
        try:
            sw,cal=raw_sweep(frames,ts,p)
            _,_,out=bank.locate(sw)
        except ValueError as ex:print('invalid',name,str(ex),flush=True);continue
        write(path,dict(preparation=cal,time=scale(time.perf_counter()-tic),response=out))
        g=grade_fix(name,version)
        if out['attempts']:print(str(out['attempts'][-1]['test']['checks'][-1])[:225],flush=True)
        print(name,g['combined'],g.get('error'),g.get('degrees'),out['votes'],flush=True)
        summary.append(g)
    save('sa-'+tag+'-search',dict(results=summary,accurate=sum(p['accurate']for p in summary),total=3))

if __name__=='__main__':
    if '--search'in sys.argv:verify_catalogue(sys.argv[1])
    else:paired(sys.argv[1])
