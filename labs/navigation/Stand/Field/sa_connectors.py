"""Additional measured links, and directed lane offsets on either side of a junction."""
from Field.sa_road_extra import *
from Field.outer import trend,timed_sections,align,Axis,adapt,offset_fillet,path as original_path
from Field.arc import Arc
from scipy.ndimage import gaussian_filter1d

class Expanded(PaintMap):
    def __init__(self,metadata):
        super().__init__()
        manifest=read(INDEX2)
        plan=manifest['plan']
        if not manifest['complete']or plan['graph']!=digest(INDEX)or plan['map']!=REV or digest(EXTRA)!=manifest['source']:
            raise ValueError('Missing supplementary survey')
        if {str(k):v for k,v in metadata['files'].items()}!=plan['sources']:raise ValueError('Different vehicle network')
        with np.load(EXTRA)as f:
            links=f['links'];starts=f['start']
            directions=f['directed'];options=f['options']
        self.additional={((int(a),int(b)),(int(c),int(d))):[w for ok,w in zip(opt,WIDTHS)if ok]
                        for (a,b,c,d),opt in zip(directions,options)}
        last=len(self.ids)
        if any(tuple(entry)in self.ids for entry in links):raise ValueError('Overlapping supplemental geometry')
        self.ids.update({tuple(entry):last+i for i,entry in enumerate(links)})
        n=plan['rows']
        table=np.empty((n,5,WIDTH),'u1')
        seen=np.zeros(n,'i1')
        for i,b in enumerate(manifest['blocks']):
            name=STORE2/f'block-{i:04d}.npz'
            if digest(name)!=b['sha']:raise ValueError('Additional road tile mismatch')
            with np.load(name)as f:
                j=f['ix']
                if len(j)!=b['n']or np.min(j)<0 or np.max(j)>=n:raise ValueError('Unverified row')
                table[j]=f['power'];np.add.at(seen,j,1)
        if not np.all(seen==1)or starts[-1]!=n:raise ValueError('Missing additional samples')
        self.offset=np.r_[self.offset,self.offset[-1]+starts[1:]]
        self.table=np.concatenate([self.table,table])
        self.identity=digest(INDEX2)

def lanes(segments,finish):
    parts=[]
    for r in segments:
        if not r['dual']:continue
        lo,hi=r['start'],min(r['end'],finish)
        enter=r['entry']>0;leave=r['exit']>0
        # A right turn uses the outside lane through the connector. A left turn uses
        # the inside lane. A short through-link between left turns need not weave out.
        n=int(enter)+int(leave)
        if n==2 and hi-lo<110.:continue
        if n:
            width=min(43.,(hi-lo-8.)/n-14.)
            if width<18.:raise ValueError('Insufficient mixing length between opposite turns')
        else:width=0.
        begin=lo+14. if enter else lo
        full=begin+width if enter else lo
        end=hi-14. if leave else hi
        last=end-width if leave else hi
        if full>last:raise ValueError('No continuous lane')
        parts.append(dict(lo=lo,begin=begin,full=full,last=last,end=end,hi=hi,offset=r['offset']))
    return parts

def line_offset(s,parts):
    amount,target,_=trend(np.asarray(s,'d'),parts)
    return 2.48+(target-2.48)*amount

def turn_lane(mesh,ref,parts,*,min_straight=1.5):
    # A variable perpendicular offset may jump or run backwards at sharp intersections.
    # Join the tangent lanes at their miter and replace that corner with a smooth arc.
    p=np.asarray(ref.p);s=np.asarray(ref.s)
    step=np.diff(p[:,:2],axis=0);unit=step/np.linalg.norm(step,axis=1)[:,None]
    right=unit[:,::-1]*[1,-1]
    turns=np.diff(np.unwrap(np.arctan2(unit[:,1],unit[:,0])))
    if np.max(abs(turns),initial=0.)>2.10:raise ValueError('Unsupported junction turn')
    anchors=[0]+(np.flatnonzero(abs(turns)>=math.radians(29.))+1).tolist()+[len(p)-1]
    temp=[];cuts=[]
    for i in anchors[1:-1]:
        low,high=line_offset([s[i]-.10,s[i]+.10],parts)
        a=p[i,:2]+right[i-1]*low
        b=p[i,:2]+right[i]*high
        da,db=np.linalg.solve(np.stack([unit[i-1],-unit[i]],1),b-a)
        if max(abs(da),abs(db))>17:raise ValueError('Invalid junction extent')
        pivot=a+da*unit[i-1]
        cuts.append((da,db,pivot))
    for j,(a,b)in enumerate(zip(anchors,anchors[1:])):
        start,finish=s[a],s[b]
        if a:start=max(start,start+cuts[j-1][1]+.3)
        if b<len(p)-1:finish=min(finish,finish+cuts[j][0]-.3)
        if finish<start+min_straight:raise ValueError('No space for a lane connector')
        if a:
            pivot=cuts[j-1][2]
            temp.append([*pivot,p[a,2]])
        w=np.r_[start,s[(s>start+.12)&(s<finish-.12)],finish]
        z=line_offset(w,parts)
        for k,r in enumerate(w):
            if k==0 and a and cuts[j-1][1]>=0:continue
            if k==len(w)-1 and b<len(p)-1 and cuts[j][0]<=0:continue
            q=np.array(ref.at(r))
            if k==0:normal=right[a]
            elif k==len(w)-1:normal=right[b-1]
            else:
                h=np.searchsorted(s,r)
                normal=(right[h-1]+right[h])/(1+unit[h-1]@unit[h])
            q[:2]+=normal*z[k]
            temp.append(q.tolist())
    base=Arc(temp)
    if base.total<45.:raise ValueError('Connector is too short')
    pp=np.asarray(base.p)
    ds=np.diff(pp[:,:2],axis=0)
    if np.max(abs(np.diff(np.unwrap(np.arctan2(ds[:,1],ds[:,0])))),initial=0.)>2.17:
        raise ValueError('Overlapping lane geometry')
    # The polyline is already on the desired lane and only needs the turning radius.
    line=offset_fillet(base,width=0.,left_r=5.1,right_r=4.9)
    return adapt(mesh,line)

def construct(mesh,ref,segments):
    try:
        sections=timed_sections(segments,ref.total)
        return original_path(mesh,ref,sections),sections,'through'
    except ValueError:
        sections=lanes(segments,ref.total)
        return turn_lane(mesh,ref,sections),sections,'connector'
