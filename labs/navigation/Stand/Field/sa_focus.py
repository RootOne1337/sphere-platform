"""Warm, multi-resolution pose search with a coverage gate before motion."""
from Field.sa_axiscast import *

def spaced(rows,count,radius=.78,deg=4.5):
    result=[]
    for p in rows:
        if any(math.dist(q[:3],p[:3])<radius and abs(angle(p[3]-q[3]))<math.radians(deg)for q in result):continue
        result.append(p)
        if len(result)>=count:break
    return np.asarray(result,'f')

def balanced(all_values,evidence,source):
    # A monotone coloured wall can dominate the ordinary colour-map ranking.
    # Preserve separate queues for high-pass detail, coherent geometry, chroma and depth.
    pieces=[all_values[:42],source['iter3'][:18,:6],source['slope'][:10,:6]]
    for j,k in ((3,24),(5,10),(6,12),(2,8)):
        pieces.append(all_values[np.argsort(-evidence[:,j])[:k]])
    return unique(np.vstack(pieces),124)

def grid(points,delta):
    group=np.repeat(points,len(delta),axis=0)
    group[:,:2]+=np.tile(delta,(len(points),1))
    return group

def plane(scene,points):
    origin=points[:,:3].copy()
    depth=scene.sample(origin,np.broadcast_to(np.array([0.,0.,-1.],'f'),origin.shape))[1]
    result=points.copy()
    valid=(depth>.82)&(depth<2.48)
    result[valid,2]+=1.665-depth[valid]
    return result

def ring(step,diagonal=False):
    a=[[0.,0.],[step,0.],[-step,0.],[0.,step],[0.,-step]]
    if diagonal:a+=[[i*step,j*step]for i in [-1,1]for j in [-1,1]]
    return np.asarray(a,'f')

MID=np.linspace(.232,-.402,25).astype('f')
FINE=np.r_[np.linspace(.23,-.163,28),np.linspace(-.19,-.82,14)].astype('f')
class Refocus:
    def __init__(self,scene,sw):
        self.scene=scene;self.sw=sw
        self.clock=time.perf_counter();self.online={};self.saved={}
    def stage(self,key,rows,n,lat,span=1):
        tic=time.perf_counter()
        vals,ev,_=order_set(self.scene,self.sw,rows,n,lat,span)
        self.online[key]=scale(time.perf_counter()-tic)
        self.saved[key]=vals
        return vals,ev
    def tune(self,values,evidence,src):
        pts=balanced(values,evidence,src)
        mid=np.vstack([pts,plane(self.scene,grid(pts,ring(1.05)))])
        candidates,_=self.stage('neighbours',mid,216,MID,2)
        groups=spaced(candidates,16,radius=.82,deg=4.)
        q=plane(self.scene,grid(groups,ring(.49,True)))
        # Retain exact RGB-D reprojected points before changing the height.
        vals,ev=self.stage('detail',np.vstack([groups,src['iter3'][:9,:6],q]),432,FINE,2)
        return spaced(vals,14,radius=.89),ev
    def direct(self,src):
        pts=merge(src)
        vals,evidence=self.stage('broad',pts,144,LAT,1)
        return self.tune(vals,evidence,src)

def corroborated(hold,area):
    if not hold:return False
    r=hold['check']
    if not r['accepted']or r['views']<4 or np.linalg.norm(r['shift'][:3])>.023 or abs(r['shift'][3])>.006:return False
    allp,near,above,far=[hold[k]for k in ('all','near','above','far')]
    def good(p,count,spread):
        return p['agree']>=count and p['ratio']>=.92 and p['spread']>=spread and p['median']<.74
    if not good(allp,1950,10)or not good(above,340,5)or not good(near,450,5):return False
    if area.get('total',0)<.49 or area.get('positive',0)<13 or (area.get('p10')or 0.)<.30:return False
    return bool(good(far,270,4)or(good(above,410,9)and good(far,45,2)and area['strong']>=10))

def prove(scene,sw,row):
    h=Hit(int(row[5]),row[:3].tolist(),angle(float(row[3])),float(row[4]))
    candidate=converge(scene,sw,h,levels=(192,288,384,512))
    last=candidate['checks'][-1]
    area={};hold={}
    if candidate['accepted']and last and last['ratio']>.86 and .4<last['residual']<.60 and last['inliers']>850:
        # A narrowly failed residual is checked against the alternate bearings
        # at higher resolution. The admissible residual remains unchanged.
        last,_=level(scene,sw,np.array(candidate['eye']),candidate['heading'],candidate['pitch'],indices(sw),704)
        candidate['checks'].append(last)
    if candidate['accepted']and trusted(last):
        area=agreement(scene,candidate,sw)
        hold=independent_test(scene,sw,candidate)
    accepted=bool(hold and (hold['passed']or corroborated(hold,area)))
    return dict(test=candidate,accept=accepted,initial=dict(eye=h.eye,heading=h.heading,score=h.score),kind='resident',
                context=area,hold=hold)

def refine_candidates(scene,sw,rows,budget=2.2,max_count=6):
    tick=time.perf_counter();attempts=[];fix=None
    for v in rows[:max_count]:
        if time.perf_counter()-tick>budget-.26:break
        result=prove(scene,sw,v)
        attempts.append(result)
        if result['accept']:
            fix={k:result['test'][k] for k in ('eye','heading','pitch')}
            break
    return fix,dict(fix=fix,accepted=bool(fix),attempts=attempts,seconds=scale(time.perf_counter()-tick))

def debug(scene,name,run):
    p=cache('p2',name)
    if not p.exists():return
    f=cache(run,name)
    if not f.exists():
        sw,_=raw_sweep(*packet(name),1)
        worker=Refocus(scene,sw)
        with np.load(p,allow_pickle=False)as data,np.load(cache('p1',name),allow_pickle=False)as src:
            ranked,_=worker.tune(data['values'],data['evidence'],src)
        tic=time.perf_counter()
        fix,trace=refine_candidates(scene,sw,ranked,1.9,5)
        np.savez(f,ranked=ranked,**worker.saved,step=sum(worker.online.values()),verify=scale(time.perf_counter()-tic),source=digest(p),code=digest(Path(__file__)))
        write(f.with_suffix('.json'),trace)
    with np.load(f,allow_pickle=False)as data:
        if str(data['source'])!=digest(p):raise ValueError('Different seed batch')
        trace=read(f.with_suffix('.json'))
        truth=read(NATIVE/f'{name}-truth.json')
        q=next(s for s in truth['skeleton']if s[0]>=0)
        def where(key):
            row=data[key];d=np.linalg.norm(row[:,:3]-q[13:16],axis=1)
            err=abs((row[:,3]-q[9]+math.pi)%math.tau-math.pi)
            valid=np.flatnonzero((d<1.38)&(err<.072))
            return f'{valid[0]}:{d[valid[0]]:.2f}'if len(valid)else '-'
        fix=trace['fix'];attempts=trace['attempts']
        result=scale(xy(fix['eye'],q[13:16]))if fix else None
        print(name,round(float(data['step']),2),float(data['verify']),*[where(k)for k in ('neighbours','detail','ranked')],
               result,len(attempts),flush=True)

if __name__=='__main__':
    with closing(WorldRays())as world:
        for key in sys.argv[2:]or [f'district-{k:02d}'for k in range(24)]+[f'offset-{k:02d}'for k in range(14)]:
            debug(world,key,sys.argv[1])
