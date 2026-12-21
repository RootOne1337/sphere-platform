"""Independent CPU oracle for quantisation and all phase angles, including split dispatches."""
from Field.rings import *
def oracle(rows,depth,query):
    c=rows[:,2:10].astype('f').astype(np.int32)
    y=(c>>11)*2.46+((c>>5)&63)*2.22+(c&31)*1.23
    d=depth[:,2:10]
    y=np.where(d,np.minimum(.70,d*.000030)*(189-y)+y,218)
    x=y-y.mean(2,keepdims=True)
    ref=np.rint(np.clip(x/np.sqrt(256+(x*x).mean(2,keepdims=True)),-2.5,2.5)*50.)
    q=query.reshape(2,72,8)
    rot=np.stack([np.roll(q,i,axis=1) for i in range(72)]).reshape(144,-1)
    scores=ref.transpose(0,2,1).reshape(len(ref),-1)@rot.T
    return scores
def inspect(path):
    data=read(path);rows=[]
    queries={q['id']:q for q in read(WORLD/'queries.json')}
    rgb,dep=[np.load(WORLD/('world-'+n+'.npy'),mmap_mode='r')for n in ('rgb565','depth-cm')]
    for r in data['queries']:
        if not r['hits']:continue
        views=read_frames([WORLD/f['path'] for f in queries[r['id']]['frames']])
        q,_=descriptor(views)
        ids=[p['index'] for p in r['hits']]
        ref=oracle(rgb[ids],dep[ids],q)
        pos=np.rint(np.array([p['heading']for p in r['hits']])*144/math.tau).astype(int)%144
        score=np.asarray([p['score']for p in r['hits']])
        err=abs(ref[np.arange(len(pos)),pos]-score)
        opt=np.max(ref,axis=1)-ref[np.arange(len(pos)),pos]
        rows.append((r['id'],float(err.max()),float(opt.max()),len(pos),int(((err>.00025)|(opt>.00025)).sum())))
    print(path.name,'candidates',sum(x[3]for x in rows),'bad',sum(x[4]for x in rows),'max',max(rows,key=lambda a:a[1]),flush=True)
    write(RUNS/(path.stem+'-oracle.json'),dict(rows=rows,sha256=digest(path)))
    return rows
if __name__=='__main__':
    for name in sys.argv[1:]:inspect(RUNS/(name+'.json'))
