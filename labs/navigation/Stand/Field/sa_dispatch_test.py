"""Small integration suite on the supplied survey and pavement. No game process required."""
from Field.sa_delivery import STANDS,TASKS,SETUPS,pickup
from Field.sa_dispatch import dispatch,road_index
from Field.walknet import walking_mesh,pavement
from Field import *
def verify():
    spots=[pickup(k)['vehicle']for k in SETUPS]
    graph=road_index()
    checked=declined=0
    with walking_mesh()as nav,pavement(nav)as surface:
        for i,k in enumerate(SETUPS):
            task=TASKS[k]
            points=[*task['via'],task['goal']]
            def solve(route,inventory=spots):
                return dispatch(nav,surface,graph,STANDS[i],inventory,route)
            for args in ((points,spots),(points,list(reversed(spots))),(points[-1:],spots)):
                path,ride,meta=solve(*args)
                assert path['vehicle']==spots[i]and path['end'][:2]==points[-1][:2]
                assert meta['road']==SETUPS[k][0]and len(meta['drivingMarks'])==len(args[0])-1
                assert len(path['legs'])==3 and 165.<ride.total<212.
                assert all(xy(a['path'][-1],b['path'][0])<.001 for a,b in zip(path['legs'],path['legs'][1:]))
                assert all(ride.project(p,ahead=ride.total)[0]<1.8 for p in args[0][:-1])
                checked+=1
            invalid=[([],spots),(points,[]),(points,[spots[1-i]]),(points[::-1],spots),
                     ([points[2],points[0],points[-1]],spots),([[math.inf]*3],spots),
                     ([[*points[0][:2],points[0][2]+5],points[-1]],spots),
                     ([points[-1][:2]],spots),([STANDS[1-i]],spots)]
            for args in invalid:
                try:solve(*args)
                except ValueError:declined+=1
                else:raise AssertionError((k,args))
    print('dispatch: valid',checked,'rejected',declined)
if __name__=='__main__':verify()
