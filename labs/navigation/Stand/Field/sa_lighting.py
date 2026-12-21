"""Search by the angular distribution of high-frequency details under arbitrary illumination."""
from Field.sa_exposure import exposures
from Field.sa_basin import *
from Field.sa_packed import Packed
from Field.sa_sky import Sky
from Field.spectrum import Spectrum
from Field.fast_roof import FastRoof
from Field.parallax import Reproject

def prepare_maps(bank):
    bank.wide=Spectrum()
    bank.vertical=Vertical()
    bank.roof=FastRoof(bank.vertical)
    bank.shared=Packed()
    bank.detail=Sky(bank.shared,218)
    bank.neutral=Sky(bank.shared,127)
    bank.haze=Sky(bank.shared,72)
    bank.map=bank.profile(bank.wide.eyes,bank.detail.ctx)
    bank.warp=Reproject(bank.map.color,bank.map.depth,bank.map.ctx)
    bank.deviceBytes=sum(v.bytes for v in (bank.wide,bank.vertical,bank.roof,bank.shared,bank.detail,bank.neutral,bank.haze))

def proposals(bank,sw):
    start=time.perf_counter()
    layers=dict(exposures(sw));rows={}
    for ch,ref in [('horizontal',bank.detail),('edged',bank.detail),('broad',bank.detail),('micro',bank.neutral),('grain',bank.haze)]:
        raw=ref.evaluate(layers[ch])
        m=raw if ch=='edged'else raw*ref.factor
        rows[ch]=selected(ref.eyes,m,ref.heading,140 if ch=='micro'else 8)
    return rows,scale(time.perf_counter()-start)

def angular(scene,sw,src,rows):
    # First search a neighbourhood of each channel leader. Preserve the best depth
    # candidates independently, since repeated edges can dominate almost all scores.
    anchors=np.vstack([q[:8]for q in rows.values()])
    proposed=spaced(anchors,40,1.8,5.)
    near=plane(scene,grid(proposed,ring(1.34,True)))
    points=np.vstack([near,plane(scene,rows['micro'][8:]),src['iter3'][:230,:6]])
    v,e,ix=order_set(scene,sw,points,184,LAT,2)
    return v,e

def choose(scene,sw,v,e):
    raw=np.vstack([v[:12],v[np.argsort(-e[:,3])[:12]],v[np.argsort(-e[:,5])[:9]]])
    pts=spaced(raw,22,1.)
    cross=np.vstack([plane(scene,grid(pts,ring(k,True)))for k in (1.34,.68)])
    q,y,_=order_set(scene,sw,cross,240,MID,1)
    centres=spaced(np.vstack([q[:20],raw,q[np.argsort(-y[:,3])[:15]]]),38,.43)
    take=plane(scene,grid(centres,ring(.31,True)))
    f,x,_=order_set(scene,sw,take,384,FINE,1)
    order=np.stack([f[np.argsort(-x[:,i])[:16]]for i in [3,0,5]],1)
    return spaced(order.reshape(-1,6),12,.28,2.)

def separated(scene,sw,result):
    if result['accept']or not result['hold']:return
    hold=result['hold'];area=result['context']
    c=hold['check']
    if not c['accepted']or c['views']<5 or c['ratio']<.89 or c['residual']>.44:return
    if np.linalg.norm(c['shift'][:3])>.014 or abs(c['shift'][3])>.004:return
    above=hold['above'];far=hold['far']
    if above['agree']<175 or above['spread']<6 or above['ratio']<.85 or above['median']>.43:return
    if far['agree']<145 or far['spread']<5 or far['ratio']<.86 or far['median']>.43:return
    if hold['near']['ratio']<.87 or hold['all']['spread']<10 or area['total']<.47:return
    left=set(range(len(sw.original[0])))-set(indices(sw))-set(indices(sw,phase=.5))-set(hold['views'])
    if len(left)<3:return
    pose=result['test']
    q,_=level(scene,sw,np.array(pose['eye']),pose['heading'],pose['pitch'],sorted(left),544)
    result['unused']=q
    if not q or not q['accepted']or q['views']<3 or q['inliers']<600 or q['ratio']<.87 or q['residual']>.40:return
    if np.linalg.norm(q['shift'][:3])>.022 or abs(q['shift'][3])>.006:return
    result.update(accept=True,distinct='unused bearings')
def repeat_check(scene,sw,out):
    """With a sparse skyline require new views AND an explicit test against repeated paving.
    Every comparison uses the full map independent of any proposed destination.
    """
    if out['accept']or not out['hold']:return
    hold=out['hold'];area=out['context'];pose=out['test']
    m=hold['check']
    if not m['accepted']or m['views']<5 or m['ratio']<.92 or m['residual']>.53:return
    if np.linalg.norm(m['shift'][:3])>.014 or abs(m['shift'][3])>.004:return
    def good(k,n,ratio,spread,error):
        p=hold[k]
        return p['agree']>=n and p['ratio']>=ratio and p['spread']>=spread and p['median']<=error
    if not good('all',2400,.92,10,.56) or not good('near',1850,.95,9,.56):return
    if area['total']<.52 or area['strong']<10 or area['positive']<14:return
    long_range=good('above',110,.90,5,.59)and good('far',90,.9,4,.60)
    few=good('above',26,.82,2,.73)and good('far',24,.81,2,.78)and area['total']>.67
    if not (long_range or few):return
    left=set(range(len(sw.original[0])))-set(indices(sw))-set(indices(sw,phase=.5))-set(hold['views'])
    if len(left)<3:return
    q,_=level(scene,sw,np.array(pose['eye']),pose['heading'],pose['pitch'],sorted(left),544)
    out['confirm']=q
    if not trusted(q) or q['ratio']<.91 or q['inliers']<975 or q['sectors']<8 or q['views']<3:return
    if np.linalg.norm(q['shift'][:3])>.014 or abs(q['shift'][3])>.004:return
    from Field.periods import shifts,axis_shifts
    opts=axis_shifts(scene,pose['eye'],step=.5)+shifts(scene,pose['eye'])
    if len(opts)<24:return
    rows=np.array([[*e,pose['heading'],0.,0.]for e in [pose['eye']]+[a[0]for a in opts]],'f')
    v,e,ids=order_set(scene,sw,rows,384,FINE,2)
    if ids[0]!=0:return
    gaps=e[0]-e[1:].max(0)
    out['alternate']=dict(options=len(opts),score=e[0].tolist(),gaps=gaps.tolist())
    if e[0,0]<.31 or e[0,5]<.145 or min(gaps[0],gaps[2],gaps[3])<.067:return
    if gaps[5]<-.035:return
    out.update(accept=True,distinct='displaced terrain and independent views')
