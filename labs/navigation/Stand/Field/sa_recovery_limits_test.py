"""Only excise the lifetime counter. Keep local restart limits, even on a long route."""
from Field.sa_ride import recovery_permitted as can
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
print('distance checks passed')
