"""Query the paint survey by directed graph edges, never by demonstration path ID."""
from Field.paint_grid import *
from Field.strip import observe

class PaintMap:
    def __init__(self):
        info=read(INDEX)
        if not info['complete']or info['plan']['revision']!=REV or info['plan']['spec']!=VERSION:raise ValueError('Survey incomplete')
        if digest(STORE/'roads.npz')!=info['roads']:raise ValueError('Road order mismatch')
        with np.load(STORE/'roads.npz')as f:
            links=f['links'];self.offset=f['start']
        self.ids={tuple(k):j for j,k in enumerate(links)}
        n=info['plan']['rows']
        table=np.empty((n,5,WIDTH),'u1')
        seen=np.zeros(n,'i1')
        for i,b in enumerate(info['blocks']):
            name=packet(i)
            if digest(name)!=b['sha']:raise ValueError('Road tile mismatch')
            with np.load(name)as f:
                j=f['ix']
                if len(j)!=b['n']or np.min(j)<0 or np.max(j)>=n:raise ValueError('Out of bounds')
                table[j]=f['power'];np.add.at(seen,j,1)
        if not np.all(seen==1)or self.offset[-1]!=len(table):raise ValueError('Missing or duplicated samples')
        self.table=table
    def rows(self,a,b):
        forward=a<b
        key=(*a,*b) if forward else (*b,*a)
        i=self.ids[key];s,e=self.offset[i:i+2]
        return self.table[s:e]if forward else self.table[s:e][::-1,::-1,::-1]
    def trace(self,keys,v,mesh):
        ref=Arc([v[k]for k in keys])
        if len(ref.p)!=len(keys):raise ValueError('Degenerate path')
        power=[];u=[]
        for i,(a,b)in enumerate(zip(keys,keys[1:])):
            raw=self.rows(a,b);n=len(raw)
            power.append(raw)
            u.append(ref.s[i]+(ref.s[i+1]-ref.s[i])*(np.arange(n)+.5)/n)
        prior=np.concatenate(u)
        s=np.arange(.32,ref.total,.94)
        right=np.searchsorted(prior,s).clip(1,len(prior)-1)
        near=np.where(abs(s-prior[right-1])<abs(prior[right]-s),right-1,right)
        score=uniform_filter1d(np.concatenate(power)[near,2:,:].astype('f')*.5,13,axis=0,mode='nearest')
        offsets=SAMPLE[MARGIN:-MARGIN]
        def find(index,radius):
            part=abs(offsets)<radius;q=score[:,index,part]
            return index*5.1+offsets[part][q.argmax(1)],q.max(1)
        center,h0=find(0,1.05);mid,h1=find(1,1.05);edge,h2=find(2,1.12)
        vis=(h1>=3.3)&(h2>=3.3)&(abs(edge-mid-5.1)<.47)&(abs(2*mid-edge)<.62)
        full=vis&(h0>=3.)&(abs(mid-center-5.1)<.47)
        pos=np.asarray([ref.at(m)for m in s])
        h=np.asarray([ref.heading(m,1.2)for m in s])
        side=np.c_[np.sin(h),-np.cos(h),np.zeros_like(s)]
        def support(offset):
            return np.array([level(mesh,p)is not None for p in pos+side*offset])
        ground=support(7.)&support(8.35)
        survey=dict(s=s,axis=center,middle=mid,edge=edge,visible=vis,full=full,ground=ground,
                    middleKnown=h1>=3.3,outerKnown=h2>=3.3,centerKnown=h0>=3.,strength=h2)
        return ref,survey,characterize(ref,survey)
def validate():
    atlas=PaintMap();v,_,_=read_vehicle_paths();trials=read(CACHE/'lane-design.json')
    verified=0;rows=[]
    with road_nav()as mesh:
        for i in sorted(map(int,read(CACHE/'sections.json'))):
            keys=list(map(tuple,trials[i]['ref']))
            for a,b in zip(keys,keys[1:]):
                if not np.array_equal(atlas.rows(a,b),atlas.rows(b,a)[::-1,::-1,::-1]):raise ValueError('Orientation')
                verified+=1
            prev,ref,existing=observe(i,mesh)
            now,m,parts=atlas.trace(keys,v,mesh)
            if not np.allclose(now.p,prev.p)or not np.allclose(m['s'],ref['s']):raise ValueError('Unmatched stations')
            agree=m['visible']&ref['visible']
            changed=[j for j,(a,b)in enumerate(zip(existing,parts))if a['dual']!=b['dual']]
            diff=abs(m['edge'][agree]-ref['edge'][agree])
            row=dict(route=i,points=len(agree),joint=int(agree.sum()),source=int(ref['visible'].sum()),indexed=int(m['visible'].sum()),
                     segments=len(parts),changed=changed,errors=stats(diff)if len(diff)else None)
            rows.append(row)
            print(i,row['joint'],row['source'],row['indexed'],changed,flush=True)
    save('paint-grid-check',dict(revision=REV,digest=digest(INDEX),orientations=verified,tests=rows))
if __name__=='__main__':validate()
