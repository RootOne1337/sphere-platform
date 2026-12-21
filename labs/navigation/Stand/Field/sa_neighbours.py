"""Profile sensitivity to a metre-grid keyframe shift on previously inspected scans only."""
from Field.sa_sensors import *

def dense_path(n):
    return diagnostic_path(n).with_suffix('.near.npz')
def near(n):
    base=diagnostic_path(n);dest=dense_path(n)
    if dest.exists():raise FileExistsError(dest)
    with np.load(base)as q:
        if str(q['revision'])!=REV or q['keys'].tolist()!=dev():raise ValueError('Different calibration')
        target=q['target']
    eyes=np.load(WORLD/'positions.npz')['eyes'].astype('f')
    tree=cKDTree(eyes)
    neighbours=tree.query(target[:,:3],k=20)[1]
    ids=np.unique(neighbours)
    xyz=eyes[ids]
    with closing(WorldRays())as world:
        t=time.perf_counter()
        block=[sample(world,xyz[i:i+48])for i in range(0,len(ids),48)]
        reference=np.concatenate(block)
        print('sampled',len(reference),reference.nbytes,scale(time.perf_counter()-t),flush=True)
    np.savez(dest,index=ids,xyz=xyz,reference=reference,source=digest(base))

def trial(n):
    with np.load(diagnostic_path(n))as q,np.load(dense_path(n))as r:
        if digest(diagnostic_path(n))!=str(r['source']):raise ValueError('Different signals')
        xyz=np.vstack([q['xyz'],r['xyz']])
        pixels=np.vstack([q['reference'][:len(q['xyz'])],r['reference']])
        return q['keys'].tolist(),q['target'],xyz,pixels,q['query'],len(q['xyz'])

if __name__=='__main__':near(int(sys.argv[1]))
