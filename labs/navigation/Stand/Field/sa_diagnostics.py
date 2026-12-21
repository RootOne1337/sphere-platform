"""Reproduce the difference between the original campaign and a pedestrian test course."""
from Field.sa_long import cases,getroute,scenario,NATIVE,preset
from Field.sa_trial import protocol
from Field import *

def compare():
    entries=[]
    for i,name in enumerate(('rural-cause','rural-cause-course')):
        p=NATIVE/f'{name}.json'
        if not p.exists():
            c,h,w=cases['rural']
            o,_=preset()
            o.update(scenario('sweep',getroute(c),h,w,traffic_test=bool(i))[0])
            alt=['AltLeft','w']
            protocol(name,[([],11800),(alt+['a'],615),(alt,51600 if i else 13600),([],600)],video=False,overlay=o,bone=True)
        data=read(p)
        changes=data['injuries'];a=np.asarray([q for q in data['body']if q[0]>=0])
        if not len(a)or not a[:,5].all():raise ValueError('Missing physical character')
        x=a[a[:,0]<=25.8]
        entries.append(dict(name=name,duration=data['elapsed'],trace=digest(p),healthAtCommonTime=scale(x[-1,6]),
                      start=scale(a[0,6]),end=scale(a[-1,6]),travel=scale(np.linalg.norm(np.diff(a[:,2:4],axis=0),axis=1).sum()),
                      healthChanges=len(changes),examples=changes[:2],startToEnd=scale(xy(a[0,2:4],a[-1,2:4]))))
    if entries[0]['healthChanges']==0 or entries[1]['start']!=entries[1]['end']:raise ValueError('Did not reproduce')
    save('sa-health',dict(controls=entries,notes='Same initial course and key sequence through 25.8 seconds. Deliberately longer follow-up in the second arm. Local mission excludes wanted levels. No changes to player HP or collision response.'))
    print([(a['healthAtCommonTime'],a['end'])for a in entries])

if __name__=='__main__':compare()
