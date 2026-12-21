"""Candidate screening with distractors selected before this experiment."""
from Field.sa_teacher import *
from Field.sa_adapter import features as pixels,simulate,packed
from Field.sa_skyline import query as skyline

def test(tag):
    codes,xyz,query,keys,target=get()
    file=CACHE/f'adapter-{tag}.npz'
    stamp=read(RESULTS/f'summary-sa-adapter-{tag}.json')
    if digest(file)!=stamp['sha256']or set(keys)&set(stamp['train']+stamp['validation']):raise ValueError('Data isolation')
    c=[labels(codes[i:i+288])for i in range(0,len(codes),288)]
    references=[np.concatenate(a,0)for a in zip(*c)]
    del c
    with np.load(file,allow_pickle=False)as f:state=dict(f)
    start=time.perf_counter()
    y=simulate(pixels(query),state)
    learned=packed(y)
    timing=scale((time.perf_counter()-start)/len(keys))
    raw=query@np.asarray([.30,.55,.15],'f')
    ordinary=[]
    for mode,v in signals(raw):
        if mode not in ('contrast','relief'):continue
        q=indexed(v,0,np.ones(16,'f'))
        u=(q[:,:,::2]+q[:,:,1::2])*.5
        ordinary.append(u/np.maximum(np.linalg.norm(u,axis=(1,2),keepdims=True),.001))
    ordinary.append(skyline(query))
    ranks={}
    for mode,c,q,v in zip(stamp['modes'],references,ordinary,learned):
        for name,value in [('raw',q),('learned',v),('mean',q+v)]:
            k=mode+'-'+name
            arr=compare(c,value,xyz,target)
            ranks[k]=[y[0]+1 for y in arr]
            print(k,*[sum(r<=limit for r in ranks[k])for limit in (1,5,50)],flush=True)
    save('sa-adapter-study-'+tag,dict(keys=keys,ranks=ranks,distractorPool=len(xyz),seconds=timing,sha256=stamp['sha256'],
             scope='Supervised diagnostics on historical failures. Rank 1 means best neighbour within 4 m and 7.6 degrees. No verification or timing credit.'))

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    test(sys.argv[1])
