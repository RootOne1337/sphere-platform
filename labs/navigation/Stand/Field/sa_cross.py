"""Cross-check an actual supplied Android view against the stationary offline renderer.
Camera placement is a previous estimate. This lab intentionally uses known poses and cannot score localization.
"""
from Field.sa_wide import *
from Field.archive import captures
from Field.source_sweep import extract

# References, lighting guesses and lens choices. The game server's time / weather codes are unknown.
VIEWS={
    'station': ('R02',0,2,22,1),
    'waterfront': ('R03',2,1,18,1),
    'garage': ('R16',3,1,22,1),
    'waterfront2': ('R07',5,1,18,1),
    'garage2': ('R19',4,1,22,1)
}
def reference(view):
    label,j,opt,hour,w=VIEWS[view]
    info=next(r for r in read(RESULTS/'summary-sa-client-03.json')['results']if r['id']==label)
    q=next(c for c in read(RUNS/'sa-client-03-checks.json')if c['id']==label)
    row=q['rows'][j];f=info['decision']['fix']
    if not row['credible']or j not in f['frames']:raise ValueError('Missing observation')
    return dict(id=label,sha256=info['sha256'],frame=info['sampleIds'][j],time=info['times'][j],
        az=row['az'],pitch=row['pitch'],eye=f['cameraXYZ'],lens=opt,hour=hour,weather=w)

def original(ref):
    p=captures()[int(ref['id'][1:])]
    if digest(p)!=ref['sha256']:raise ValueError('Changed video')
    return extract(p,{ref['frame']:ref['time']})[ref['frame']]

def fixture(ref):
    data=read(SOURCE_GAME/'sphere-route.json')
    direction=bearing(ref['az'])
    start=np.array(ref['eye'])-.209*direction-[0.,0.,1.596]
    data['start']=start.tolist()
    path=[data['start'],(start+direction).tolist(),data['vehicle']]
    data['legs'][0].update(path=path,length=length(path))
    return data

def render(prefix,view,mode='base',hour=None,weather=None):
    if not re.fullmatch('[a-z0-9-]+',prefix):raise ValueError(prefix)
    ref=reference(view)
    tag=prefix+'-'+view
    dest=NATIVE/f'{tag}.png';meta=NATIVE/f'{tag}.json'
    if dest.exists()or meta.exists():raise FileExistsError(tag)
    hour=ref['hour']if hour is None else hour;weather=ref['weather']if weather is None else weather
    setup,source=preset(light=mode)
    setup.update(scenario('comparison',fixture(ref),hour,weather,traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground())as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(800)
        select_lens(page,ref['lens']);cam=Camera(page)
        cam.get();page.wait_for_timeout(870)
        t,im=cam.get();page.wait_for_timeout(175)
        log=obs.export(t)
        a=min(log['skeleton'],key=lambda x:abs(x[0]))
        if not a[12]or a[11]:raise ValueError('Expected stationary view')
        eye=a[13:16];h=math.atan2(a[17],a[16]);z=math.asin(a[18])
    cv2.imwrite(str(dest),im)
    g=dict(tag=tag,view=view,reference=ref,mode=mode,light=[hour,weather],observed=log['conditions'][-1:],
        sensor=source['tables']['light']['overlay']if mode=='base'else source['tables']['light']['table'],
        eye=eye,az=h,pitch=z,deltaXYZ=[scale(k)for k in np.array(eye)-ref['eye']],
        deltaYaw=scale(math.degrees(angle(h-ref['az']))),sha256=digest(dest))
    write(meta,g)
    print('PAIRED',tag,g['deltaXYZ'],g['deltaYaw'],flush=True)
    return g

if __name__=='__main__':
    for name in sys.argv[3:]:render(sys.argv[1],name,sys.argv[2])
