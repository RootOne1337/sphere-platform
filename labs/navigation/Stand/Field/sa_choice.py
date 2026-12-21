"""Choose an executable trip after localization. Inputs contain no scene or test identifiers."""
from Field import xy,scale
import math

# Nominal m/s and transition overhead from completed offline rides.
# Costs are estimates, not the simulator clock or a promise of time to arrival.
WALK=1.40
RIDE=6.10
TRANSITIONS=6.80

def estimates(origin,goals,vehicles):
    # A straight XY chain through the requested points is optimistic.
    # Allow up to 1.6 m of tracking and snapping tolerance per endpoint
    # on either adjacent segment. Ignore the final dismount for this bound.
    length=sum(max(0.,xy(a,b)-3.20)for a,b in zip([origin,*goals],goals))
    pickup=min((max(0.,xy(origin,q)-1.60)for q in vehicles),default=math.inf)
    return dict(walk=length/WALK,scooter=TRANSITIONS+pickup/WALK+max(0.,length-pickup)/RIDE)

def choose(origin,goals,vehicles,walk,scooter):
    """Call the route solvers lazily. Never invent legs or drop a stop on failure."""
    if not goals:raise ValueError('At least one destination is required')
    cost=estimates(origin,goals,vehicles)
    log={}
    options=[]
    for mode in sorted(cost,key=cost.get):
        bound=cost[mode]
        if not math.isfinite(bound):
            log[mode]=dict(skipped='No vehicle in inventory')
            continue
        if options and options[0][0]<bound-.75:
            log[mode]=dict(skipped='Slower direct estimate',optimistic=scale(bound))
            continue
        try:
            if mode=='walk':
                line,marks,info=walk()
                seconds=line.total/WALK
                details=dict(metres=scale(line.total))
                candidate=(dict(start=list(origin),marks=marks),line,dict(mode=mode,footpath=info))
            else:
                candidate=scooter()
                path,line,meta=candidate
                seconds=TRANSITIONS+(meta['approach']+meta['departure'])/WALK+line.total/RIDE
                details=dict(ride=scale(line.total),foot=scale(meta['approach']+meta['departure']))
            if not math.isfinite(seconds)or seconds<=0:raise ValueError('Invalid trip length')
        except ValueError as ex:
            log[mode]=dict(unavailable=str(ex)[:220])
            continue
        log[mode]=dict(estimated=scale(seconds),**details)
        options.append((seconds,mode,candidate))
    if not options:
        raise ValueError('No verified route. '+' / '.join(k+' '+(q.get('unavailable') or q.get('skipped')) for k,q in log.items()))
    _,mode,candidate=min(options,key=lambda o:(o[0],o[1]!='walk'))
    return candidate,dict(chosen=mode,alternatives=log,speed=[WALK,RIDE],transition=TRANSITIONS)
