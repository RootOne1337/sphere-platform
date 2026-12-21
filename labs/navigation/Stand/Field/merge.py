"""Fusing distributed feature rankings. Never accepts a position by descriptor score alone."""
from Field.validation import *
from Field import horizon

class MapSearch:
    def __init__(self):
        started=time.perf_counter()
        self.wide=Spectrum()
        self.detail=horizon.Horizon()
        self.init=scale(time.perf_counter()-started)

    def candidates(self,sweep,k=64):
        rankings=horizon.pool(self.detail,sweep,k)
        for channel,desc in variants(sweep):
            if channel not in ('lum','sky'):continue
            raw=self.wide.evaluate(desc)
            rankings['q4'+channel]=self.wide.select(raw,k,4.)
            rankings['q4'+channel+'N']=self.wide.select(raw*self.wide.factor,k,4.)
        return rankings

def combine(rankings,spatial=4.8):
    # Score agreeing physical regions once per channel. Match heading across the +-pi boundary.
    edges=[]
    for key,rows in rankings.items():
        for i,h in enumerate(rows):
            edges.append((i,key,h))
    if not edges:return []
    loc=np.array([h.eye for i,k,h in edges])
    az=np.array([h.heading for i,k,h in edges])
    tree=cKDTree(loc)
    chosen=[]
    for j,(rank,key,h)in enumerate(edges):
        group=tree.query_ball_point(loc[j],spatial)
        votes={}
        for g in group:
            r,s,q=edges[g]
            if abs(angle(az[g]-az[j]))>.105:continue
            factor=1.04 if s.endswith('N')else .98
            if s.startswith('q4'):factor*=.78
            v=factor/(2.4+r)*(.72+.28*math.exp(-math.dist(loc[j],loc[g])**2/9.))
            votes[s]=max(votes.get(s,0),v)
        value=sum(votes.values())+.15/(rank+1)
        chosen.append((value,h))
    final=[]
    for value,h in sorted(chosen,key=lambda z:-z[0]):
        if any(math.dist(h.eye,prev.eye)<3.6 and abs(angle(h.heading-prev.heading))<.12 for prev in final):continue
        final.append(Hit(h.index,h.eye,h.heading,value))
        if len(final)>=64:break
    return final

def leaders(rankings):
    full=combine(rankings)
    wide=combine({k:v for k,v in rankings.items()if k.startswith('q4')})
    detail=combine({k:v for k,v in rankings.items()if not k.startswith('q4')})
    result=[]
    # Retrieve one strong hypothesis from each survey before revisiting weaker votes.
    for candidate in wide[:1]+detail[:1]+full[:1]+rankings['lumN'][:1]+rankings.get('skyN',[])[:1]+wide[1:3]+full+detail:
        if any(math.dist(candidate.eye,p.eye)<2.45 and abs(angle(candidate.heading-p.heading))<.085 for p in result):continue
        result.append(candidate)
        if len(result)>=50:break
    return result
def fused(bank,sweep):
    return leaders(bank.candidates(sweep))
def tandem(bank,sweep,budget=8.,attempts=4):
    return locate_sweep(bank,sweep,budget=budget,attempts=attempts,ranker=fused)
def cold_start(bank,images,budget=8.,search=tandem):
    tick=time.perf_counter()
    try:
        sweep=basis(images)
    except ValueError as ex:
        return None,None,dict(accepted=False,fix=None,error=str(ex),total=scale(time.perf_counter()-tick))
    ready=time.perf_counter()
    fix,scene,record=search(bank,sweep,budget-(ready-tick))
    record.update(calibration=scale(ready-tick),total=scale(time.perf_counter()-tick))
    return fix,scene,record

def cache(tag):
    root=RUNS/f'az192-{tag}.json'
    g=read(RUNS/f'g2-{tag}.json')
    d={k['id']:k['record'].get('candidates',[])for k in g}
    rows=read(root)
    out={}
    for row in rows:
        channels={k:[Hit(**h)for h in v]for k,v in row['ranking'].items()}
        channels['q4combined']=[Hit(**h)for h in d.get(row['id'],[])]
        out[row['id']]=combine(channels)
    return out

def report(tag,hits):
    truth=labels(tag);ranks=[]
    for key,options in hits.items():
        v=truth[key]
        good=[j for j,h in enumerate(options,1)if math.dist(h.eye,v['pos'])<5 and abs(angle(h.heading-v['yaw']))<.2]
        rank=min(good,default=0)
        ranks.append(rank)
    counts=[sum(0<r<=n for r in ranks)for n in [1,3,8,16,32,64]]
    print(tag,counts,[(key,r)for key,r in zip(hits,ranks)if not 0<r<4],flush=True)

if __name__=='__main__':
    bank=MapSearch()
    for tag in sys.argv[1:]or ['departures','survey','real','classic','blind-v2','holdout-v3','retained']:
        run(bank,tag,'g3',search=tandem)
