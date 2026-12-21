"""Alternative lighting hypotheses for ambiguous daytime, night and mixed-weather observations.
Use the same station grid. Do not select candidates with an area prior or logged pose.
"""
from Field.validation import *
from Field import horizon,partials
from Field.check_horizon import verify as check_bank
from scipy.ndimage import gaussian_filter1d
import gc

def channels(sweep):
    ims=[cv2.GaussianBlur(im,(0,0),2.6)for im in sweep.images]
    pixel,ok=polar(ims,sweep.angles,sweep.pitch,horizon.LOBES,horizon.BANDS)
    rgb=pixel.astype(float)
    y=rgb@[.3,.55,.15]
    heights=horizon.BANDS[:,None]
    even=[.63,.8,1.,1.15,1.3,1.32,1.27,1.2,1.1,1.06,1.03,1.,.98,.92,.79,.64]
    lower=[.08,.14,.23,.47,.54,.69,.78,.85,1.3,1.52,1.5,1.41,1.34,1.22,1.2,.9]
    yield 'lum',horizon.descriptor(y,ok,even)
    yield 'low',horizon.descriptor(y,ok,lower)
    # At high latitudes the upper part of the picture may be unobserved, e.g. a head-down pitch.
    blurred=gaussian_filter1d(y,6,axis=1,mode='wrap')
    detail=y-blurred
    yield 'edges',horizon.descriptor(detail,ok,even)
    # A geometry-oriented channel for a planted roadside and a coloured skyline.
    a,b,c=np.moveaxis(rgb,-1,0)
    plant=(b-.5*(a+c))
    sky=(c-.7*a-.3*b)
    corrected=y-2.8*np.maximum(plant,0.)+1.6*sky*(heights>0)
    yield 'tint',horizon.descriptor(corrected,ok,even)

def samples():
    for key in ('S043','S044','S050','S051','S057','S060','S069'):
        yield key,basis(get_images(key))
    for k,batch in packets(ids={'D001','D002','D004','D007','D008'}):
        yield k,basis(batch)
    for k,b in data('real'):yield k,b
    yield from partials.candidates()

def experiment(sky,material):
    bank=horizon.Horizon(sky=sky)
    check_bank(bank,queries=1)
    results=[]
    for key,sweep in material:
        heads={}
        for tag,q in channels(sweep):
            scores=bank.evaluate(q)*bank.factor
            candidates=bank.select(scores,64,5.)
            heads[tag]=[asdict(h)for h in candidates]
        results.append(dict(id=key,heads=heads))
        print(sky,key,flush=True)
    write(CACHE/f'light-{sky}.json',results)
    del bank;gc.collect()
    return results

def diagnose(sky):
    truth={**labels('survey'),**labels('departures')}
    rows=read(CACHE/f'light-{sky}.json')
    for item in rows:
        k=item['id']
        if k not in truth:
            print('rec',sky,k,[np.round(v[0]['eye'][:2]).astype(int).tolist()for v in item['heads'].values()],flush=True)
            continue
        t=truth[k];test=[]
        for tag,arr in item['heads'].items():
            test.append(next((i+1 for i,c in enumerate(arr) if math.dist(c['eye'],t['pos'])<6.6 and abs(angle(c['heading']-t['yaw']))<.14),0))
        print('ranks',sky,k,test,flush=True)
if __name__=='__main__':
    material=list(samples())
    for sky in (78,127,218):
        experiment(sky,material)
        diagnose(sky)
