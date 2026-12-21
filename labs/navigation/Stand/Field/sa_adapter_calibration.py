"""Audit full-map ranks for three ways to correlate the same calibration. CPU reference only."""
from Field.sa_teacher import *
from Field.sa_adapter import simulate,features as prep,packed
from Field.sa_adaptive import get_weights
from Field.sa_skyline import query as old,reference
from scipy import fft

def rank(tag):
    codes,xyz,obs,keys,target=get()
    miss=["a-01","a-06","a-21","a-22","b-05","b-21","c-15","c-20","d-06"]
    names=['trial-'+c for c in miss]
    i=[keys.index(n)for n in names]
    target=target[i];obs=obs[i]
    eyes,_=origin()
    atlas=np.memmap(STORE,dtype='u1',mode='r',shape=(len(eyes),STEP))
    overlay=Overlay()
    state=get_weights()
    proposal=simulate(prep(obs),state)
    main=packed(proposal)[-1]
    p1=packed(np.roll(proposal,-1,axis=3))[-1]
    base=old(obs)
    queries=np.concatenate([main,p1,base*.55+main*.45],0)
    tic=time.perf_counter()
    qr=fft.rfft(queries).conj()
    n=len(eyes)
    indexes=np.empty((len(queries),0),np.int32)
    values=np.empty_like(indexes,dtype='f')
    yaw=np.empty_like(indexes)
    for i in range(0,n,BLOCK):
     m=min(BLOCK,n-i)
     c=np.frombuffer(overlay.apply(atlas[i:i+m].tobytes(),i,m),"u1").reshape(-1,STEP)
     a,b=reference(c)
     v=fft.rfft(a*b[:,None,None])
     scores=fft.irfft(np.einsum('ijk,njk->nik',v,qr,optimize=False),axis=2,workers=3)
     indices=np.broadcast_to(np.arange(i,i+m,dtype='i'),(len(queries),m))
     indexes=np.hstack([indexes,indices])
     yaw=np.hstack([yaw,scores.argmax(2).astype('i')])
     values=np.hstack([values,scores.max(2)])
     rank=np.argpartition(values,-1300,axis=1)[:,-1300:]
     indexes,values,yaw=[np.take_along_axis(x,rank,1)for x in (indexes,values,yaw)]
     if i%(BLOCK*32)==0:print('full',i,scale(time.perf_counter()-tic),flush=True)
    rank=np.argsort(-values,axis=1)
    indexes,values,yaw=[np.take_along_axis(x,rank,1)for x in (indexes,values,yaw)]
    results=[]
    for k,name in enumerate(names):
     rows={}
     report={}
     for j,label in enumerate(('network','phase','fusion')):
        i=k+j*len(names)
        a=indexes[i]
        p=np.column_stack([eyes[a],(yaw[i]*2-int(j==1))*math.tau/WIDTH,values[i],a]).astype('f')
        rows[label]=p
        d=np.linalg.norm(p[:,:3]-target[k,:3],axis=1)
        r=abs((p[:,3]-target[k,3]+math.pi)%math.tau-math.pi)
        hit=np.flatnonzero((d<4.)&(r<.13))
        good=np.flatnonzero((d<1.6)&(r<.065))
        report[label]=[int(hit[0])+1 if len(hit)else 0,int(good[0])+1 if len(good)else 0]
     np.savez(CACHE/f'adapter-peak-{name}.npz',**rows)
     print(name,report,flush=True)
     results.append(dict(id=name,ranks=report))
    save('sa-extended-sky-'+tag,dict(keys=names,n=n,test=results,
      scope='Previously missed development views. Ranks of the nearest full-map heading. Zero denotes absence from top 1300. Coordinates are used for diagnostics only.'))

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    rank(sys.argv[1])
