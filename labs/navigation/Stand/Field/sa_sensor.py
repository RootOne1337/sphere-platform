"""Motion interval guards. All timeouts and input safety use the host monotonic clock."""
from math import isfinite


def interval(stamp,last,pts,prev,maximum):
    if last is None:return 0.
    host=max(0.,stamp-last)
    if (pts is not None and prev is not None and host>0. and isfinite(pts)and isfinite(prev)
            and .008<=pts-prev<=maximum and abs((pts-prev)-host)<.086):
        return pts-prev
    return min(maximum,host)
