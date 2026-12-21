"""Audit disconnections against static map geometry and local movement, without any control trajectory."""
from Field.footprint import *
from scipy.sparse.csgraph import connected_components

def summarize(nav,surface,k,n):
    job=read(RUNS/(number(k,n)+'.json'))
    graph=Paths(nav,surface,job['design']['center']);points=graph.points
    base=graph.weights.copy();targets=job['request']
    _,indices=graph.nearest.query(targets)
    report=verified(graph)
    _,labels=connected_components(graph.weights,directed=False)
    sizes=np.bincount(labels)
    result=dict(mask=report,component=labels[indices].tolist(),counts=sizes[labels[indices]].tolist(),gaps=[])
    print(k,result['component'],result['counts'],flush=True)
    for i,(a,b)in enumerate(zip(indices,indices[1:])):
        if labels[a]==labels[b]:continue
        one=np.flatnonzero(labels==labels[a]);two=np.flatnonzero(labels==labels[b])
        tree=cKDTree(points[two])
        d,sel=tree.query(points[one])
        j=d.argmin();s=one[j];t=two[sel[j]]
        costs,pred=dijkstra(base,indices=a,return_predecessors=True)
        path=[b]
        while path[-1]!=a:
            q=int(pred[path[-1]])
            if q<0:raise ValueError('Original graph disconnected')
            path.append(q)
        path=np.array(path[::-1])
        valid=np.array(graph.weights.getnnz(axis=1)).ravel()[path]>0
        spans=np.flatnonzero(np.diff(np.r_[0,(~valid).astype('i4'),0])).reshape(-1,2)
        gaps=[dict(start=points[path[max(u-1,0)]].tolist(),end=points[path[min(v,len(path)-1)]].tolist(),steps=int(v-u))for u,v in spans]
        print('leg',i,'nearest',scale(d[j]),np.round(points[s],2),np.round(points[t],2),'interruption',[(q['steps'],np.round(q['start'],1).tolist())for q in gaps[:6]],flush=True)
        result['gaps'].append(dict(leg=i,separation=scale(d[j]),a=points[s].tolist(),b=points[t].tolist(),spans=gaps))
    if not result['gaps']:
        arc,marks=graph.plan(targets)
        errors,raw=inspect_segment(arc,nav,surface)
        for j,reason in errors:
            p=raw[j];q=raw[j+1]
            movement=movement_step(nav,p,q[:2],'walk')
            result['gaps'].append(dict(reason=reason,a=p.tolist(),b=q.tolist(),actual=np.asarray(movement['position']).tolist()))
            print(reason,j,np.round(p,3),np.round(q,3),str(movement)[:160],flush=True)
    write(CACHE/f'breaks-{k}.json',result)
if __name__=='__main__':
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,n in [(4,5),(18,10)]:summarize(nav,surface,i,n)
