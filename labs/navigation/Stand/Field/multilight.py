"""One label-free cold start for bright, dim, foggy and partial observations.
Reranking uses competing brightness hypotheses, never weather metadata.
"""
from Field.projected_search import *
from Field.palette import channels
from Field import partials

class LightingMap(MapSearch):
    def __init__(self):
        started=time.perf_counter()
        super().__init__()
        self.neutral=horizon.Horizon(sky=127)
        self.init=scale(time.perf_counter()-started)
        self.deviceBytes=self.wide.bytes+self.detail.bytes+self.neutral.bytes
        print('all maps',self.deviceBytes,'ready',self.init,flush=True)

def ranked(bank,sweep):
    original=list_hits(bank,sweep)
    signatures=dict(channels(sweep))
    edges=bank.detail.select(bank.detail.evaluate(signatures['edges'])*bank.detail.factor,16,6.)
    low=bank.neutral.select(bank.neutral.evaluate(signatures['low'])*bank.neutral.factor,16,6.)
    return prioritize(original,edges,low)

def prioritize(original,edges,low):
    def margin(a):return a[0].score-a[1].score
    lead=low[:1] if margin(low)>.04 else []
    strong=edges[:1]if margin(edges)>.008 else[]
    result=[]
    for h in lead+original[:1]+strong+original[1:4]+edges[:1]+original[4:8]+low[:1]+original[8:]:
        if any(math.dist(h.eye,p.eye)<3. and abs(angle(h.heading-p.heading))<.075 for p in result):continue
        result.append(h)
    return result

def full_search(bank,sweep,budget=8.,attempts=12):
    tick=time.perf_counter()
    hits=ranked(bank,sweep)
    return check_list(hits,sweep,tick,budget,attempts)
def locate(bank,images,budget=8.):
    return cold_start(bank,images,budget,search=full_search)

def probe_partial(bank):
    reports=[]
    for name,sensor in partials.candidates():
        t=time.perf_counter()
        try:
            fix,scene,record=full_search(bank,sensor)
            del scene
        except ValueError as ex:record=dict(accepted=False,error=str(ex))
        record.update(total=scale(time.perf_counter()-t),permitMotion=False)
        reports.append(dict(id=name,record=record))
        print('partial',name,record['accepted'],record.get('error'),record.get('fix'),record['total'],flush=True)
        write(RUNS/'g5-partial.json',reports)
if __name__=='__main__':
    bank=LightingMap()
    for tag in sys.argv[1:]or ['departures','survey','real','partial','classic','blind-v2','holdout-v3','retained']:
        if tag=='partial':probe_partial(bank)
        else:run(bank,tag,'g5',search=full_search)
