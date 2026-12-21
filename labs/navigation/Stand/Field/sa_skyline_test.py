"""Check feature packing, all returned votes and yaw before exercising the full atlas."""
from Field.sa_skyline import *
from Field.sa_sky_study import get,compare
import psutil

def test():
    code,xyz,images,keys,target=get()
    profile=Skyline(len(code))
    tile=cl.Buffer(profile.ctx,cl.mem_flags.READ_ONLY,BLOCK*STEP)
    for first in range(0,len(code),BLOCK):
        data=code[first:first+BLOCK]
        cl.enqueue_copy(profile.queue,tile,data)
        profile.add(profile.queue,tile,len(data),first)
    raw=np.empty((len(code),COLS,4),'u1')
    norm=np.empty(len(code),'f')
    cl.enqueue_copy(profile.queue,raw,profile.bank)
    cl.enqueue_copy(profile.queue,norm,profile.energy)
    unpack=np.stack((raw&15,raw>>4),3).reshape(len(code),COLS,8).astype('f').transpose(0,2,1)-7.
    ref=np.empty_like(unpack);worst=0.
    for i in range(0,len(code),512):
        cpu,n=reference(code[i:i+512])
        worst=max(worst,float(abs(n-norm[i:i+len(cpu)]).max()))
        ref[i:i+len(cpu)]=cpu
    err=abs(ref-unpack)
    assert err.max()<=1 and err.mean()<.0001 and worst<.0005,(err.max(),err.mean(),worst)
    q=query(images)
    ranks=compare(ref*norm[:,None,None],q,xyz,target)
    checks=[]
    for i,x in enumerate(q):
        score,yaw=profile.evaluate(x)
        rank=np.argsort(-score)
        j=rank[:96]
        table=np.fft.irfft(np.einsum('ijk,jk->ik',np.fft.rfft(unpack[j]),np.fft.rfft(x).conj()),axis=1)*norm[j,None]
        peak=np.abs(table.max(1)-score[j])
        at=np.abs(table[np.arange(len(j)),yaw[j]//2]-score[j])
        assert max(peak.max(),at.max())<.005,(peak.max(),at.max())
        row=target[i];dist=np.linalg.norm(xyz[rank]-row[:3],axis=1)
        error=(yaw[rank].astype('f')*(math.tau/WIDTH)-row[3]+math.pi)%math.tau-math.pi
        match=np.flatnonzero((dist<4.)&(abs(error)<.021*math.tau))
        checks.append(dict(id=keys[i],rank=int(match[0]+1)if len(match)else None,cpu=int(ranks[i][0]+1)if ranks[i][1]>=0 else None,
            topVoteError=round(float(peak.max()),6),yawVoteError=round(float(at.max()),6)))
    # An artificial rotation of a non-degenerate row must yield the inverse yaw.
    for j in (0,9,83,400):
        for k in (0,1,29,55,95):
            x=np.roll(unpack[j],k,axis=1)*norm[j]
            s,a=profile.evaluate(x)
            assert int(a[j])==(-2*k)%WIDTH,(j,k,a[j])
    out=dict(positions=len(code),cases=len(q),rank1=sum(t['rank']==1 for t in checks),
          quantization=dict(maximum=int(err.max()),changed=int((err!=0).sum()),count=int(err.size),maxNorm=worst),
          rotations=20,tests=checks,scope='Development subset and previously disclosed refusals. Ranks alone do not count as successful fixes.')
    save('sa-sky-check',out);print('skyline',out['rank1'],out['quantization'],flush=True)
if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    test()
