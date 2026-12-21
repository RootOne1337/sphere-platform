"""Cross-check an uncertain match against translated views and macroscopic context.
No location hints, road labels, weather codes or previous trial answers are read here.
"""
from Field.sa_focus import *
from Field.periods import shifts,axis_shifts
from Field.sa_solids import volumes

def clear_body(out):
    test=out['test']
    point=np.array(test['eye'],'d');point[2]-=1.665
    if not volumes().blocked([point]):return True
    out.update(accept=False,collision=True)
    return False

def competition(scene,sw,pose,peers=()):
    point=np.array(pose['eye'])
    circle=np.arange(12)*math.tau/12
    radial=np.c_[np.cos(circle),np.sin(circle)]
    delta=np.vstack([radial*r for r in (3.4,8.,14.)])
    rows=np.array([[*point,pose['heading'],0.,0.]],'f')
    local=plane(scene,grid(rows,delta))
    options=axis_shifts(scene,point,step=.56)+shifts(scene,point,span=24.)
    selected=np.array([[*a[0],pose['heading'],0.,0.]for a in options],'f').reshape(-1,6)
    other=np.array([r[:6]for r in peers if xy(point,r)>4.],'f').reshape(-1,6)
    points=np.vstack([rows,local,selected,other[:40]])
    v,e,ix=order_set(scene,sw,points,384,FINE,2)
    j=int(np.flatnonzero(ix==0)[0])
    q=e[j];rest=e[ix!=0]
    gaps=q-rest.max(0)
    return dict(count=len(rest),rank=j+1,score=q.tolist(),difference=gaps.tolist())

def confirm(scene,sw,out,peers=()):
    if out.get('accept')or not out.get('hold')or out.get('collision'):return
    hold=out['hold'];area=out['context'];pose=out['test'];m=hold['check']
    if not m['accepted']or m['views']<4 or m['ratio']<.915 or m['residual']>.52:return
    if np.linalg.norm(m['shift'][:3])>.014 or abs(m['shift'][3])>.004:return
    if not clear_body(out)or area.get('total',0)<.435:return
    def good(k,n,ratio,spread,error):
        p=hold[k]
        return p['agree']>=n and p['ratio']>=ratio and p['spread']>=spread and p['median']<=error
    if not good('all',2300,.915,10,.53)or not good('near',1550,.91,8,.53):return
    z=[(w.get('total')or 0.)for w in area['witnesses']]
    strong=good('above',110,.85,4,.63)and good('far',60,.80,3,.68)
    # With many accurate distant tracks, use the same sub-pixel tolerance above
    # and beyond the horizon. Both groups must be spread across five sectors.
    geometric=good('all',2800,.975,11,.45)and all(
        good(k,95,.935,5,.70)for k in ('above','far'))
    if geometric:
        if area['positive']<10 or max(z[1:3])<.15 or z[3]<.44:return
    elif area['positive']<12 or z[0]<.16 or max(z[1:3])<.255 or z[3]<.34:return
    sparse=good('above',30,.60,2,.61)and good('far',8,.55,0,.72)and z[2]>.29 and hold['all']['ratio']>=.946
    if not (geometric or strong or sparse):return
    unused=set(range(len(sw.original[0])))-set(indices(sw))-set(indices(sw,phase=.5))-set(hold['views'])
    if len(unused)<3:return
    q=out.get('confirm')or out.get('unused')
    if not q:q,_=level(scene,sw,np.array(pose['eye']),pose['heading'],pose['pitch'],sorted(unused),544)
    out['confirm']=q
    if not q or not q['accepted']or q['ratio']<.905 or q['residual']>.46 or q['sectors']<7 or q['views']<3 or q['inliers']<875:return
    if np.linalg.norm(q['shift'][:3])>.014 or abs(q['shift'][3])>.004:return
    check=competition(scene,sw,pose,peers)
    out['translations']=check
    score=check['score'];gap=check['difference']
    if geometric and q['ratio']>=.96 and q['residual']<=.35 and q['sectors']>=10:
        # Strong 3-D support in at least five distant sectors and little photometric
        # agreement (glare or fog). Require a unique winner in three separate scores.
        if check['rank']==1 and min(gap[0],gap[2],gap[3])>.075 and check['count']>=36:
            out.update(accept=True,distinct='long-range geometry and displaced terrain')
            return
    if not (strong or sparse):return
    if check['rank']!=1 or score[0]<.27 or gap[0]<.050 or gap[2]<.042 or gap[3]<.039:return
    if score[5]<.109 or gap[5]<-.016:return
    if not strong and (gap[0]<.077 or score[0]<.34 or score[5]<.17):return
    out.update(accept=True,distinct='alternative surroundings and three bearing groups')
