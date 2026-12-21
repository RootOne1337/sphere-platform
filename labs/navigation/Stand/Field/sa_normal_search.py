"""An optional per-sweep second opinion on steady, disputed camera poses."""
from Field.sa_compact import Compact,search as baseline
from Field.sa_normals import stable,verify
from Field import angle
import math,time
from contextvars import ContextVar

# The dynamic scope belongs to one search, never to the shared map.
active=ContextVar('normal-search',default=None)

class Extra(Compact):
    def locate(self,sw):return search(self,sw)

    def evidence(self,sw,out):
        super().evidence(sw,out)
        state=active.get()
        if state is None or out.get('accept') or out.get('collision')or out.get('twins'):return
        t=out['test']
        if not stable(t):return
        deadline,seen=state
        if time.perf_counter()+.85>deadline or len(seen)>=2:return
        if any(math.dist(x,t['eye'])<.14 and abs(angle(yaw-t['heading']))<.03 for x,yaw in seen):return
        seen.append((t['eye'],t['heading']))
        verify(self.scene,sw,out)

def search(bank,sw,budget=5.56):
    tok=active.set((time.perf_counter()+budget,[]))
    try:return baseline(bank,sw,budget)
    finally:active.reset(tok)
