from Field.landmarks import *
from Field.context import archived_sweep
def example(name):
    if name.startswith('R'):return archived_sweep(read(RUNS/f'bundle-{name[1:]}.json'))
    if name.startswith('S'):return basis(get_images(name))
    if name.startswith('W'):
        return observe(read_frames([WORLD/f'frames/{name}-{i}.jpg'for i in range(4)]))
    return observe(next(ims for key,ims,data in retained() if key==name))
if __name__=='__main__':
    bank=Spectrum();w=Words(bank)
    print('loaded',w.seconds,flush=True)
    for name in sys.argv[1:]:
        sweep=example(name)
        (q,P,D,m,s),stats_=w.detect(sweep)
        print(name,stats_,round(s.max().item(),4),flush=True)
        a=regions(P,m)
        print('centers',np.asarray(a[:6]).astype(int).tolist(),flush=True)
        np.savez_compressed(CACHE/f'landmarks-{name}.npz',queries=q,xyz=P,dirs=D,weight=m,similarity=s)
