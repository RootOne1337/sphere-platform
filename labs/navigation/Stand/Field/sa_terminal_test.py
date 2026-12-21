"""Visual confirmation at the last waypoint does not authorize another departure."""
import math
import numpy as np
from Field.sa_recover import end_stop,restart
from Field.arc import Arc
from Field.sa_session import NATIVE
from Field import read


def test():
    line=Arc([[0.,0.,0.],[8.,0.,0.],[18.,0.,0.]])
    pos=np.array([18.70,.03,1.56])
    assert not restart(line,pos,0.,18.)['safe']
    assert end_stop(line,pos,0.,14.,18.,.21,.04)
    assert not end_stop(line,pos,math.pi,14.,18.,.21,.04)
    assert not end_stop(line,pos,0.,14.,18.,.21,.08)
    assert not end_stop(line,pos,0.,4.,18.,.21,.04)
    assert not end_stop(line,pos,0.,14.,15.,.21,.04)
    assert not end_stop(line,pos,0.,14.,18.,.08,.005)
    assert not end_stop(line,pos+[0.,1.4,0.],0.,14.,18.,.21,.04)
    doc=read(NATIVE/'descent-c.json')
    line=Arc(doc['path'])
    row=doc['rows'][-1]
    obs=row['inspection'][-1]
    assert obs['state']=='unsafe restart'and not obs['runout']['safe']
    p=np.asarray(obs['eye']);h=obs['heading']
    check=obs['check']
    for follow in obs['coast']:
        p+=check['shift'][:3]
        h+=check['shift'][3]
        check=follow['check']
    step=np.linalg.norm(check['shift'][:3])
    assert end_stop(line,p,h,row['recoveryAt']['metres'],line.total,follow['interval'],step)
    print('terminal guard and retained stop passed')


if __name__=='__main__':test()
