"""Verify causality, mirror symmetry and exact equivalence with the offline model."""
from Field.sa_damped import *
from Field.sa_response import load,HELD,report
from Field.sa_session import NATIVE
def test():
    mode=Damp()
    for signed in (-1,1):
        turn='a'if signed==1 else'd'
        row={}
        q=mode.steer(2.,.052,5.,0.,.07*signed,.09*signed,.065*signed,.06,[],row)
        assert q==signed
        q=mode.steer(2.08,.052,5.,0.,.07*signed,.09*signed,.065*signed,.06,[[2.052,turn,1]],row)
        assert q==0
        mode.flush()
        assert mode.steer(2.,.17,5.,0.,.65*signed,0.,0.,.06,[],{})is None
        mode.flush()
    total=[]
    for name in HELD:
        q=load(name)
        rows=read(NATIVE/f'delivery-{name}.json')
        t=q['t'];keys=rows['keys']
        z=features(q['speed'],q['rate'],q['cut'])@mode.b
        stream=[];k=0
        for i in np.flatnonzero(q['active']):
            while k<len(keys)and keys[k][0]<=t[i]+q['lag'][i]:
                stream.append(keys[k]);k+=1
            r,p=mode.predict(t[i],q['lag'][i],q['speed'][i],q['rate'][i],stream,.082)
            total.append(abs(r-z[i]))
        row=report(q,mode.b)
        assert row['free']['p95']<.5*row['previous']['p95']
    assert max(total)<1.e-9
    print('PASS',len(total),max(total))
if __name__=='__main__':
    test()
