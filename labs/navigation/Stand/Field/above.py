"""Disambiguate a lattice using upward-facing rays, then run full geometry verification."""
from Field.ground import *
from Field.word_probe import example
from Field.projected_search import prove,partial_scene
from Field.context import directions,polar,Hit,agreement
from scipy.ndimage import gaussian_filter

def fold(layout):
    groups=[]
    for mid,raw in layout.items():
        a=np.array(raw,dtype='f')
        for q in groups:
            if math.dist(q[0][:2],a[0,:2])<180:
                q[1].append(a)
                break
        else:groups.append([a[0],[a]])
    return [np.concatenate(g)for _,g in groups]

def contrast(v):
    gray=v@np.array([.3,.55,.15],dtype='f')
    smooth=gaussian_filter(gray,(0,1.3,1.3),mode=('nearest','nearest','wrap'))
    r=gray-smooth
    return r/np.sqrt(gaussian_filter(r*r,(0,2.,2.),mode=('nearest','nearest','wrap'))+7.)

def find(layout,sweep,az=160,nlat=12):
    latitude=np.linspace(.52,.018,nlat)
    base=directions(np.arange(az)*math.tau/az,latitude)
    pixels,valid=polar(sweep.images,sweep.angles,sweep.pitch,az,latitude)
    live=contrast(pixels[None])
    picks=[]
    for group in fold(layout):
        x,y=group[:,:2].T
        scene=sc.Scene((x.min()-63.,x.max()+63.,y.min()-63.,y.max()+63.),REV,texture_limit=160)
        for i in range(0,len(group),60):
            poses=group[i:i+60]
            a=np.cos(poses[:,3,None,None]);b=np.sin(poses[:,3,None,None])
            dr=np.broadcast_to(base,(len(poses),*base.shape)).copy()
            dr[:,:,:,0]=a*base[...,0]-b*base[...,1];dr[:,:,:,1]=a*base[...,1]+b*base[...,0]
            orig=np.broadcast_to(poses[:,None,None,:3],dr.shape)
            color,d=scene.sample(orig.reshape(-1,3),dr.reshape(-1,3))
            ref=contrast(color.reshape(dr.shape).astype('f'))
            depth=d.reshape(ref.shape)
            keep=valid&(depth>2.)&(depth<116.)
            z=ref*keep
            score=(z*live).sum((1,2))/np.sqrt(((z*z).sum((1,2))+20)*((keep*live*live).sum((1,2))+20))
            for row,s in zip(poses,score):
                picks.append(Hit(-1,row[:3].tolist(),row[3].item(),s.item()))
        del scene
    picks.sort(key=lambda h:-h.score)
    return picks

def measure(name,material,verify=3):
    from dataclasses import asdict
    doc=read(CACHE/f'ground-{name}-{material}.json')
    sweep=example(name)
    t=time.perf_counter()
    rank=find(doc['layout'],sweep)
    hud=dict(id=name,total=len(rank),seconds=scale(time.perf_counter()-t),leaders=[asdict(v)for v in rank[:20]],checks=[])
    print(hud['seconds'],len(rank),[(np.round(h.eye,1).tolist(),scale(h.heading),scale(h.score))for h in rank[:3]],flush=True)
    for h in rank[:verify]:
        scene=partial_scene(h.eye)
        trial,area,ok=prove(scene,h,sweep,allow_sift=True)
        del scene
        hud['checks'].append(dict(test=trial,context=area,accept=ok))
        print('test',ok,trial.get('eye'),trial['projection'].get('correlation'),str(area)[:86],flush=True)
    write(RUNS/f'floor-{name}.json',hud)
if __name__=='__main__':
    measure(sys.argv[1]if len(sys.argv)>1 else 'R02-10',int(sys.argv[2])if len(sys.argv)>2 else 3324)
