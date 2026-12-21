"""Remove first-use compilation from the online camera budget without using any reference site."""
from Field.sa_global import *
from Field.sa_wide import LiveSweep,F,OPTICS,remap
from Field.sa_campaign import decide_case

def prime(bank):
    start=time.perf_counter()
    # Deterministic noise contains no street geometry, weather or location.
    random=np.random.default_rng(81490)
    frames=[random.integers(16,202,(360,640,3),dtype='u1')for _ in range(16)]
    az=-np.arange(16)*math.tau/16
    field,pitch=OPTICS[1]
    converted=[cv2.remap(im,*remap(640,360,field,pitch,pitch,F),cv2.INTER_LINEAR)for im in frames[::2]]
    sw=LiveSweep(converted,az[::2]);sw.pitch=pitch;sw.original=frames,az
    sw.focal640=320./math.tan(math.radians(.5*field))
    with ThreadPoolExecutor(max_workers=1)as executor:
        other=executor.submit(bank.material.search,sw)
        first,rows,details,src=collect(bank,sw)
        other.result()
    proposals(bank,sw)
    if not len(rows)or not np.isfinite(rows).all():raise ValueError('Initialization check failed')
    probe=rows[0,:3].astype('f')
    scene=bank.scene
    scene.view(probe,0.,pitch,w=192,h=108,focal=sw.focal640*.30)
    query=observed(sw,144,LAT)
    project(scene,query,rows[:2,:6],144,LAT)
    duration=scale(time.perf_counter()-start)
    bank.init=scale(bank.init+duration)
    print('primed with noise',duration,'total',bank.init,flush=True)
    return duration

if __name__=='__main__':
    with closing(Global())as bank:
        prime(bank)
        for key in sys.argv[2:]:decide_case(bank,key,sys.argv[1],lambda b,q:search(b,q,budget=8.))
