"""Integrate the measured key intervals between camera timestamps."""
from Field.sa_bike import predicted
from Field.sa_strip_ncc import coast


def segments(events,end,dt,held):
    """Walk backwards from the last pressed keys. Clip both sides to the image interval."""
    start=end-dt
    state=set(held)
    result=[]
    cursor=end
    for stamp,key,down in reversed(events):
        if stamp<=start:break
        if key not in ('w','s','Space'):continue
        if stamp<cursor:
            result.append((cursor-stamp,state.copy()))
            cursor=stamp
        if down:state.discard(key)
        else:state.add(key)
    if cursor>start:result.append((cursor-start,state))
    return reversed(result)


def integrate(before,tick,held,slope,events,stamp,lag=0.):
    speed=before
    delta=0.
    for interval,keys in segments(events,stamp-lag,tick,held):
        next_speed=coast(predicted(speed,interval,keys),interval,keys,slope,speed)
        delta+=(speed+next_speed)*.5*interval
        speed=next_speed
    return speed,delta
