"""Directional rank screening on a sampled atlas. Never a localization accuracy estimate."""
from Field import *
from Field.sa_teacher import labels,poses,origin,STEP,STORE,LOOK,polar,raw_sweep,packet
from Field.sa_split_index import Overlay
from Field.sa_adapter import features,simulate,packed
from Field.sa_adaptive import pool,get_weights,WEIGHTS
from Field.sa_session import NATIVE
from scipy import fft
from scipy.spatial import cKDTree
import psutil,cv2

def transforms():
    models={'initial':get_weights()}
    stamps={'initial':WEIGHTS}
    for label in ('expanded','angular'):
        src=CACHE/f'camera-{label}-v1.npz'
        doc=read(RESULTS/f'summary-sa-visibility-{label}.json')
        if digest(src)!=doc['sha256']:raise ValueError('Different model')
        stamps[label]=doc['sha256']
        with np.load(src,allow_pickle=False)as f:models[label]=dict(f)
    return models,stamps

def sweeps():
    keys=[];images=[];reject=[];dim=[]
    for group in ('range','factor'):
        tag=f'single-{group}-a'
        doc=read(RESULTS/f'summary-sa-global-{tag}.json')
        fog={r['ids'][-1]for r in read(RESULTS/f'summary-sa-paired-{tag}.json')['siteResults']}
        for q in doc['trials']:
            name=q['id']
            if digest(NATIVE/(name+'-ring.npz'))!=q['packet']:raise ValueError('Camera samples')
            try:sw,_=raw_sweep(*packet(name),1)
            except ValueError:
                reject.append(name)
                continue
            rgb,ok=polar(*sw.original,sw.pitch,384,LOOK,sw.focal640)
            if ok.mean()<.975:raise ValueError('Not a full panorama')
            keys.append(name)
            dim.append(bool(group=='factor'and name in fog))
            images.append(rgb)
            if len(keys)%24==0:print('input',len(keys),flush=True)
    truth=poses(keys)
    return keys,np.asarray(images,'f'),truth,reject,np.asarray(dim)

def reference(target):
    eyes,_=origin()
    tree=cKDTree(eyes)
    local=tree.query(target[:,:3],k=48)[1]
    sel=np.random.default_rng(10863).choice(len(eyes),12000,replace=False)
    sel=np.unique(np.r_[sel,local.ravel()])
    xyz=eyes[sel]
    data=np.memmap(STORE,dtype='u1',mode='r',shape=(len(eyes),STEP))[sel]
    patch=Overlay()
    _,i,j=np.intersect1d(sel,patch.ids,return_indices=True)
    data[i]=patch.rows[j]
    chunks=[labels(data[b:b+384])for b in range(0,len(data),384)]
    return xyz,[fft.rfft(np.concatenate(v,axis=0).astype('f'))for v in zip(*chunks)]

def scores(bank,query):
    values=[];heads=[]
    for ref,obs in zip(bank,query):
        obs=fft.rfft(obs).conj()
        v=fft.irfft(np.einsum('ijk,jk->ik',ref,obs,optimize=False),axis=1,workers=1)
        values.append(v.max(1));heads.append(v.argmax(1).astype('i2')*2)
    order=[2,0,1]
    pooled=pool([values[i]for i in order],[heads[i]for i in order])
    return [*zip(values,heads),pooled]

def screen():
    models,stamps=transforms()
    keys,rgb,target,reject,dim=sweeps()
    xyz,bank=reference(target)
    result={k:[]for k in models}
    print('reference',len(xyz),len(keys),len(reject),flush=True)
    for i,k in enumerate(keys):
        near=np.linalg.norm(xyz-target[i,:3],axis=1)<4.
        azimuth=target[i,3]*192./math.tau
        x=features(rgb[i:i+1])
        for method,weights in models.items():
            z=[a[0]for a in packed(simulate(x,weights))]
            ranks=[]
            for score,angle in scores(bank,z):
                aligned=np.abs((angle-azimuth+96)%192-96)<4.1
                match=near&aligned
                ranks.append(1+int(np.sum(score>np.max(score[match])))if match.any()else len(score)+1)
            result[method].append(ranks)
        if i%16==0:print('comparison',i,k,flush=True)
    summary={}
    for name,q in result.items():
        rank=np.min(q,axis=1)
        stats_={}
        for part,mask in [('all',np.ones(len(q),bool)),('nightFog',dim)]:
            v=rank[mask]
            stats_[part]=dict(n=len(v),median=float(np.median(v)),top1=int((v<=1).sum()),top5=int((v<=5).sum()),
                top25=int((v<=25).sum()),top100=int((v<=100).sum()))
        summary[name]=stats_
        print(name,stats_,flush=True)
    save('sa-visibility-screen',dict(stamps=stamps,reference=len(xyz),queries=keys,missing=reject,ranks=result,summary=summary,
        limits='Sampled CPU ranking only. Random atlas sites plus 48 nearest stations to each camera. Within 4 m and 7.7 degrees. Approximate, unquantized reference. Best rank across four different proposal channels. Development after first runs, no season images.'))

if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    cv2.setNumThreads(1)
    screen()
