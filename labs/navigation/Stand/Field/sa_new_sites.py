"""Second, disjoint survey. Keep this cohort sealed until evaluation of the candidate algorithm."""
from Field.sa_regions import *
from Field.sa_regions_retry import Watch
GROUP='sa-districts-02'
MANIFEST=RESULTS/f'summary-{GROUP}.json'

def reserve():
    if not MANIFEST.exists():
        skip=[row['start']for row in read(CONFIG)['plan']]
        specification=propose(91460723,exclude=skip,prefix='hold',tag=GROUP,lights=((13,1),(7,9),(23,8),(18,4)))
        write(MANIFEST,specification)
    spec=read(MANIFEST)
    if spec['revision']!=REV or spec['tag']!=GROUP or len(spec['plan'])!=24:raise ValueError('Survey identity')
    print(GROUP,len(spec['plan']),digest(MANIFEST),min(q['previous']for q in spec['plan']),flush=True)
if __name__=='__main__':
    reserve()
    if 'plan'not in sys.argv:capture_all(*map(int,sys.argv[1:]),spec=MANIFEST,cam_class=Watch)
