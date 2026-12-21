"""One-to-one replays with the last completed observation from the corresponding camera stream."""
from Field.film import *
CUTS={
 'sight':('visual-city-day','day','АРЗАМАС','По зрению',92,58,12),
 'country':('visual-lake-night','night','ОЗЕРО','По зрению',100,36,10),
 'drive':('climb-dock-0-day','day','НИЖНИЙ','По зрению',117,243,12)
}
def replay(label):
    tag,weather,area,action,cover,t,dur=CUTS[label]
    job=read(RUNS/(tag+'.json'))
    frames,meta=clip(tag,t,dur)
    p=RUNS/(tag+'-observations.npz')
    events=np.load(p)['events']
    if not np.all(events[1:,0]>events[:-1,0])or len(events)!=job['observationFrames']:raise ValueError('Observation count')
    for row in frames:
        j=int(np.searchsorted(events[:,0],row['time'],side='right'))-1
        if j<0:raise ValueError('No observation')
        r=events[j]
        row['fix']=dict(ok=bool(r[1]),hz=job['rate'],n=int(r[2]),error=float(100*r[6]),
                        age=min(1.,float((row['time']-r[0])*job['rate'])+.1),id=j+1)
    meta.update(observations=digest(p),first=frames[0]['fix']['id'],last=frames[-1]['fix']['id'])
    print(meta,flush=True)
    write(CACHE/(tag+'-frames.json'),dict(frames=frames,meta=meta))
    WORK[label]=(tag,weather,area,action,cover)
    render(label)
if __name__=='__main__':
    for label in sys.argv[1:]or ['sight']:replay(label)
