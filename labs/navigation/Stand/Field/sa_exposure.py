"""Additional spherical proposals under strong night illumination. No labelled poses used by channels."""
from Field.sa_seeds import *
from Field.horizon import Horizon,LOBES,BANDS,descriptor
from scipy.ndimage import gaussian_filter1d

def exposures(sw):
    im,angles=sw.original
    samples,mask=polar(im,angles,sw.pitch,LOBES*4,BANDS,sw.focal640)
    x=samples@np.array([.30,.55,.15],'f')
    def avg(a,sigma):
        return gaussian_filter1d(a,sigma,axis=1,mode='wrap')
    y=avg(x,1.9)[:,::4];m=mask[:,::4]
    w=np.array([0.,0.,.65,1.,1.,1.,1.,1.,1.,1.,1.,.94,.85,.82,.8,.68])
    def highs(x,r):
        return x-avg(x,r)
    lumi=np.where(m,y,0.)
    floor=np.percentile(lumi[m],9);ceil=np.percentile(lumi[m],95)
    c=np.clip((lumi-floor)*130./(ceil-floor+1.),0.,130.)
    yield 'micro',descriptor(highs(c,2.1),m,w)
    yield 'broad',descriptor(highs(c,9.),m,w)
    edge=avg(abs(x-avg(x,1.8)),3.1)[:,::4]
    yield 'edged',descriptor(highs(c,4.5)+edge*2.,m,w)
    ag=(np.roll(c,-1,1)-np.roll(c,1,1))
    grad=np.gradient(c,BANDS,axis=0)*.05
    e=ag/np.sqrt(ag**2+grad**2+25)
    yield 'horizontal',descriptor((np.roll(e,1,1)-np.roll(e,-1,1))*35.,m,w)
    # Estimate angular variation at five times the map resolution.
    x,m=polar(im,angles,sw.pitch,LOBES*5,BANDS,sw.focal640)
    y=x@np.array([.30,.55,.15],'f')
    a=avg(abs(y-avg(y,1.))**.5,3.8)[:,::5]
    yield 'grain',descriptor(a*25.,m[:,::5],w)

def ablate(names):
    for sky in (218,127,72):
        bank=Horizon(sky=sky)
        for name in names:
            sw,_=raw_sweep(*packet(name),1)
            q=next(p for p in read(NATIVE/f'{name}-truth.json')['skeleton']if p[0]>=0)
            d=np.linalg.norm(bank.eyes-q[13:16],axis=1)
            near=np.flatnonzero(d<10.)
            records=[]
            for key,query in exposures(sw):
                start=time.perf_counter()
                scores=bank.evaluate(query)
                elapsed=scale(time.perf_counter()-start)
                err=abs((bank.heading[near]*math.tau/192.-q[9]+math.pi)%math.tau-math.pi)
                ok=near[err<.16]
                if not len(ok):continue
                for flag,p in (('A',scores),('N',scores*bank.factor)):
                    hit=ok[p[ok].argmax()]
                    j=np.count_nonzero(p>p[hit])
                    records.append([int(j),key+flag,scale(d[hit])])
            print(name,sky,elapsed,round(float(d.min()),2),sorted(records)[:6],flush=True)

if __name__=='__main__':ablate(sys.argv[1:])
