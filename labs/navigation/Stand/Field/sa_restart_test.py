"""Regression test. No physical input here. Replay poses measured before a restart."""
from Field import *
from Field.arc import Arc
from Field.sa_session import NATIVE
from Field.sa_recover import restart

def check():
    line=Arc([[0.,0.,0.],[28.,0.,0.]])
    assert restart(line,np.array([4.,0.,1.5]),0.,4.)['safe']
    for side in (-1.,1.):
        eye=np.array([4.,side*1.29,1.5])
        assert not restart(line,eye,side*.48,4.)['safe']
        assert restart(line,eye,-side*.29,4.)['safe']
    results={}
    for name in ('delivery-k','delivery-l','delivery-v'):
        data=read(NATIVE/(name+'.json'))
        arc=Arc(data['path'])
        records=[]
        for row in data['rows']:
            if not row.get('recovered'):continue
            observation=row['inspection'][-1]
            report=restart(arc,np.array(observation['eye']),observation['heading'],row['recovered']['along'])
            records.append(dict(t=observation['t'],**report))
        results[name]=records
    assert [r['safe'] for r in results['delivery-v']]==[True,False]
    assert len(results['delivery-l'])==3 and all(r['safe']for r in results['delivery-l'])
    save('sa-restart',dict(replay=results,scope='Prior visual poses, no game input. Excursion check only, no lane certificate.'))
    print(results['delivery-v'])

if __name__=='__main__':check()
