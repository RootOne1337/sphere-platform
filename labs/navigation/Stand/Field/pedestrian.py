"""Walking integration with velocity limits, steering and contact against the native walk surface."""
from Field.arc import *
from Field.walknet import walking_mesh,pavement,movement_step,landmarks
from scripts.pilot.world_map_lab.pedestrian_clearance import continuous_floor
from scripts.pilot.world_map_lab.pedestrian_crossing import surface_kind
from collections import Counter
import argparse

DT=1/30
PACE=1.58
MODES={'south':(1595,10),'steppe':(10822,4),'lake':(9623,10),'west':(10786,4),'river':(13925,10),'bridge':(8413,4)}

def initial(nav,label):
    key,stops=MODES[label]
    city=next(q for q in read(CACHE/'walk-candidates.json') if q['cluster']==key)
    start=time.perf_counter()
    r=nav.route(city['a'],city['b'],pavement=True)
    if r['status']!='complete':raise RuntimeError('No pavement path')
    arc=Arc(r['path'])
    return arc,target_stations(arc,stops,20261220+key),time.perf_counter()-start

def apply(nav,p,speed,rate,dt=DT,*,slide=False):
    # Acceleration and yaw dynamics are distinct from the rate at which visual commands arrive.
    v=move(p.speed,speed,(2.25 if speed<p.speed else 1.75)*dt)
    w=move(p.rot,rate,math.radians(500)*dt)
    ds=(v+p.speed)*.5*dt
    dyaw=(w+p.rot)*.5*dt
    heading=p.yaw+.5*dyaw
    nudged=0.;distance=0.;position=p.xyz
    if ds>.0003:
        target=[p.xyz[0]+ds*math.cos(heading),p.xyz[1]+ds*math.sin(heading)]
        step=movement_step(nav,p.xyz,target,'walk')
        # A tiny ray on the seam can be rejected even when a wider sweep is free.
        # Try other directions of this exact displacement. No jump or position snap.
        if slide and (not step['moved'] or xy(step['position'],target)>ds*.48):
            options=[]
            for da in (.055,.15,.29,.45,.65,.90,1.20,1.48):
                for sign in (-1,1):
                    yaw=heading+sign*da
                    c,s=math.cos(yaw),math.sin(yaw)
                    offset=[p.xyz[0]+ds*c,p.xyz[1]+ds*s]
                    test=movement_step(nav,p.xyz,offset,'walk')
                    if not test['moved'] or xy(test['position'],offset)>max(.0003,ds*.12):continue
                    ahead=[p.xyz[0]+.24*c,p.xyz[1]+.24*s]
                    sweep=movement_step(nav,p.xyz,ahead,'walk')['position']
                    options.append((da+6*xy(ahead,sweep),test))
                if options and min(x[0] for x in options)<da+.04:break
            if options:step=min(options,key=lambda pair:pair[0])[1]
        position=step['position']
        distance=xy(position,p.xyz)
        nudged=xy(position,target)
        if distance>ds+.015 or abs(position[2]-p.xyz[2])>.38:raise ValueError(('Invalid step',p.xyz,position,ds))
        if not step['moved']:v=0.
    return Pose(position,angle(p.yaw+dyaw),v,w),distance,nudged

class Walker:
    def __init__(self,arc,goals):
        self.arc=arc;self.goals=goals;self.s=0.;self.index=1
        self.state='moving';self.pause=0.
    def command(self,p,dt):
        arc=self.arc
        floor=self.goals[self.index-1]
        self.s=max(self.s,floor)
        err,at,lat=arc.project(p.xyz,self.s,min(1.3,self.s-floor),min(1.6,max(0.,self.goals[self.index]-self.s)))
        self.s=at
        target=self.goals[self.index]
        rem=target-at;dist=xy(p.xyz,arc.at(target))
        if dist<.14 and abs(rem)<.55 and p.speed<.18:
            if self.pause==0.:self.state='stop'
            self.pause+=dt
            if self.pause>.55:
                if self.index==len(self.goals)-1:
                    self.state='arrived';return 0.,0.
                self.index+=1;self.pause=0.;self.state='restart'
            return 0.,0.
        self.state='moving'
        advance=.46+.30*p.speed
        lead=arc.at(min(at+advance,target))
        dy=angle(longitude(p.xyz,lead)-p.yaw)
        bend=angle(arc.heading(min(at+1.4,target),1.0)-p.yaw)
        rate=limit(dy*4.8,-2.20,2.20)
        approach=math.sqrt(max(.018,2*1.50*(dist-.065))) if rem<2.0 else PACE
        speed=min(PACE,approach)
        speed*=max(0.,math.cos(dy))**1.5
        speed*=max(.34,1.-.56*abs(bend))
        if err>.35:speed=min(.67,speed)
        if dist<.14 and abs(rem)<.55:speed=0.
        return speed,rate

def audit(foot,points,stride=5):
    counters=Counter();examples=[];marks=[];zfalls=[]
    for i in range(0,len(points)-1,stride):
        a,b=points[i],points[min(i+stride,len(points)-1)]
        if xy(a,b)<.003:continue
        row=foot._measure(a,b,samples=4)
        counts=[surface_kind(r) for r in row['profile']]
        if row['bodyIntersections']:flag='obstacle'
        elif not continuous_floor(row):flag='missing'
        elif 'road' in counts:flag='road'
        elif None in counts:flag='untyped'
        else:flag='pavement'
        for f in row['profile']:
            if f['floor'] is not None:zfalls.append(abs(f['floor']-f['referenceZ']))
        counters[flag]+=xy(a,b)
        if flag in ('obstacle','missing','road') and len(examples)<10:
            examples.append(dict(index=i,point=a,reason=flag))
        if not marks or marks[-1]!=flag:marks.append(flag)
    return dict(meters={k:round(v,2) for k,v in counters.items()},groups=dict(Counter(marks)),floorDelta=stats(zfalls),examples=examples)

def run(nav,arc,goals,controller=Walker):
    agent=controller(arc,goals)
    p=Pose(arc.at(0),arc.heading(0,.3))
    total=0.;last_change=0.;peak=0.;stuck=0;reason='budget'
    trace=[];visits=[(0,0.,0.)]
    for i in range(int(arc.total*2.7/DT)):
        now=DT*i
        v,w=agent.command(p,DT)
        if agent.state=='stop' and len(visits)==agent.index:
            visits.append((agent.index,round(now,3),scale(xy(p.xyz,arc.at(goals[agent.index])))))
        trace.append((now,*p.xyz,p.yaw,p.speed,p.rot,total,agent.s,agent.index))
        if agent.state=='arrived':
            reason='arrived';break
        p,ds,off=apply(nav,p,v,w,slide=getattr(agent,'slide',False))
        if off>.003:stuck+=1
        if agent.s>peak+.12:last_change=now;peak=agent.s
        total+=ds
        if now-last_change>8:
            reason='no_progress';break
    return trace,dict(result=reason,time=round(now,2),distance=scale(total),visits=visits,stations=goals,
        stationsXYZ=[arc.at(v) for v in goals],plan=scale(arc.total),progress=round(agent.s,2),deflections=stuck,
        turns=arc.turns(),truthInput=True,frequency=30)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('labels',nargs='*')
    args=parser.parse_args()
    buildings=landmarks()
    with walking_mesh()as nav,pavement(nav)as surface:
        for label in args.labels or MODES:
            arc,goals,plan=initial(nav,label)
            t=time.perf_counter()
            trace,r=run(nav,arc,goals)
            r['calculation']=scale(time.perf_counter()-t);r['planning']=scale(plan)
            r['tallObjects65m']=stats(buildings.query_ball_point(np.array(arc.samples(5))[:,:2],65.,return_length=True))
            r['surfaces']=audit(surface,[row[1:4] for row in trace])
            print(label,r['result'],r['distance'],r['progress'],r['plan'],len(r['visits']),r['deflections'],r['surfaces']['meters'],r['calculation'],flush=True)
            if r['result']!='arrived':print('last',trace[-1],arc.at(r['progress']+.4))
            save_run('walk-'+label,r,trace,arc.p)
if __name__=='__main__':main()
