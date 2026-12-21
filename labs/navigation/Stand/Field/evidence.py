"""Small, reproducible scorecard, with exact links to hashed local evidence. No rendered dump."""
from Field.arc import *
WALK=['visual-city-day','visual-city-mixed','visual-steppe-fog','visual-steppe-mixed','visual-lake-night']
RIDE=['climb-dock-0-day','climb-dock-3-mobile-slot','climb-dock-4-night','climb-dock-5-day','climb-dock-6-fog']
REJECTS=['ride-outer-north-day','ride-outer-south-night','ride-dock-1-fog']
KNOWN=['dock-'+str(i)for i in [0,1,3,4,5,6]]
PAINT=['outer-north','outer-south','inner-north','inner-south']
MEDIA=['sight','country','drive','right','walk','corner']

def one(name):
    job=read(RUNS/(name+'.json'));camera='detector'in job
    q=dict(id=name,result=job['result'])
    if camera:
        d=job['detector']
        q.update(route=job['route'],preset=job['condition'],seed=job['seed'],camera=job.get('camera','Camera'),
                 cold=dict(accepted=d['accepted'],capture=job['captureTime'],fix=d['total'],
                           index=job['loadIndex'],total=scale(d['total']+job['captureTime']),
                           candidates=len(d.get('attempts',[]))))
    if 'trace'not in job:
        if job['result']not in ('rejected_start','outside_route'):raise ValueError(name)
        return q
    f=RUNS/(name+'.npz')
    if job['revision']!=REV or digest(f)!=job['trace']['sha256']:raise ValueError(name)
    a=np.load(f)['pose']
    if not np.isfinite(a).all()or np.max(abs(np.diff(a[:,0])-1/30))>1.e-6:raise ValueError('Timing')
    ds=np.linalg.norm(np.diff(a[:,1:3],axis=0),axis=1)
    if np.max(abs(ds-np.diff(a[:,7])))>.003:raise ValueError('Distance')
    q.update(trace=job['trace']['sha256'],kind='ride'if'road'in job else 'walk',
             duration=job['time'],metres=job['distance'],tickCount=len(a),stops=len(job['stations']),
             visited=len(job['visits']),stopError=max(k[2]for k in job['visits']),farthest=scale(max(np.linalg.norm(a[:,1:3]-a[0,1:3],axis=1))),
             endpoint=scale(xy(a[0,1:4],a[-1,1:4])),maxSpeed=scale(a[:,5].max()),finalSpeed=scale(a[-1,5]))
    if job['result']=='arrived'and(q['visited']!=q['stops']or q['finalSpeed']>.08):raise ValueError(f'Bad finish {name}')
    if camera:
        stream=RUNS/(name+'-observations.npz');ev=np.load(stream)['events']
        if not job['evalOnly']or job['initialPrior']:raise ValueError('Invalid information boundary')
        if len(ev)!=job['observationFrames']or ev[:,1].sum()!=job['matched']:raise ValueError('Invalid observations')
        idx=np.rint(ev[:,0]*30).astype(int);col=17 if q['kind']=='ride'else 10
        residual=np.linalg.norm(a[:,1:3]-a[:,col:col+2],axis=1)
        if np.max(abs(residual[idx]-ev[:,6]))>1.e-5:raise ValueError(f'Bad measurement {name}')
        q.update(observationHash=digest(stream),feedbackHz=job['rate'],images=job['observationFrames'],
                 matched=job['matched'],holds=job['holds'],p95Frame=job['sensing']['p95'],worstFrame=job['sensing']['max'],
                 late=int((ev[:,9]>1/job['rate']).sum()),errXY=stats(residual),errYaw=job['yawError'],errZ=job['zError'],
                 firstLoad=job['loads'][0]['seconds'],groundTruthInController=False)
    if 'paint'in job:q['paint']=job['paint']
    if q['kind']=='ride':
        p=RUNS/(name+'-axis.json')
        if p.exists():
            axis=read(p)
            if axis['trace']!=job['trace']:raise ValueError('Outdated divider audit')
            turns=axis['observedTurns']
            q.update(bodyClearance=axis['body']['min'],axisOverlap=axis['bodyOverlap'],negative=axis['negative'],
                    left=sum(r['deg']>0 for r in turns),right=sum(r['deg']<0 for r in turns),
                    wrongTurns=axis['unexpectedDirection'],steer=job['maxSteer'],lean=job['maxLean'],lat=job['lat']['max'],
                    goal=job.get('goal'),bearing=job.get('bearing'))
    else:
        z=read(RUNS/(name+'-support.json'))
        if z['trace']!=q['trace']:raise ValueError('Stale ground audit')
        q.update(footing={k:z[k]for k in ('rays','missingRays','highSteps','gapLength')},
                 material=job.get('grade',job.get('surfaces',{})).get('meters'),
                 crossingFaults=job.get('grade',{}).get('failures'))
    return q

def media(label):
    p=RUNS/('field-'+label+'.webm')
    job=read(p.with_name(p.stem+'-check.json'));s=job['trace'];m=job['media']
    if digest(p)!=m['sha256']or digest(p.with_suffix('.jpg'))!=job['posterSHA']:raise ValueError('Bad media')
    if digest(RUNS/(s['name']+'.npz'))!=s['trace']:raise ValueError('Stale video')
    if s.get('observations')and digest(RUNS/(s['name']+'-observations.npz'))!=s['observations']:raise ValueError('Stale HUD')
    return dict(label=label,source=s['name'],start=s['start'],seconds=s['seconds'],frames=m['frames'],fps=m['fps'],
        size=m['size'],sha256=m['sha256'],poster=job['posterSHA'],bytes=m['bytes'],maxBone=job['maxBoneRatio'],
        maxCameraRate=job['cameraRateDeg']['max'],footDrift=s['maxContactDrift'],floor=s['floor'],vision=bool(s.get('observations')))

def group(keys):
    runs=[one(n)for n in keys]
    full=[r for r in runs if r['result']=='arrived']
    counts={k:round(sum(r.get(k,0)for r in full),4)for k in ('metres','visited','images','matched','left','right')}
    return dict(attempts=len(runs),completed=len(full),**counts,runs=runs)

def motion():
    before=one('ride-dock-0-day')
    sets=dict(walking=group(WALK),riding=group(RIDE+REJECTS),known=group(KNOWN),paint=group(PAINT))
    result=dict(version='0.5.0',revision=REV,mode='offline-simulator',timing='post-scene eight shots, index ready',
        beforeGrade=before,negative=[read(p)for p in sorted(RUNS.glob('negative-*.json'))],
        videos=[media(k)for k in MEDIA],**sets)
    for k,v in sets.items():print(k,{i:j for i,j in v.items()if i!='runs'})
    save('motion',result)
    return result
if __name__=='__main__':motion()
