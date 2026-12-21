"""Only excise the lifetime counter. Keep local restart limits, even on a long route."""
import json
import numpy as np
from Field.sa_ride import recovery_permitted as can,recovery_note
assert can([],0.)
assert can([0.],12.)
assert not can([0.],11.999)
assert not can([0.,53.,129.],250.)
assert can([0.,53.,129.],250.01)
assert not can([0.,100.,200.,300.],324.)
assert can([141.,637.,739.],816.)
assert not can([1624.],1630.)
assert not can([],float('nan'))
assert not can([],-1.)
for i in range(5):
    path=np.arange(i,dtype=np.float64)*100.
    report=recovery_note(list(path),np.float64(100.*i))
    assert json.loads(json.dumps(report))==dict(previous=i,metres=100.*i,recent=min(i,2))
print('distance checks and recovery log passed')
