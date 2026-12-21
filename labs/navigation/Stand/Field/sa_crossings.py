"""Join the two previous directional road surveys with verified bridge links."""
from Field.sa_span_survey import STAMP,LINKS,DIR,INFO,digest,read,WIDTHS,WIDTH,REV,np
from Field.sa_connectors import Expanded
from Field.sa_span import Surface
from Field.sa_roads import Streets

class Paint(Expanded):
    def __init__(self,metadata):
        super().__init__(metadata)
        manifest=read(STAMP)
        spec=manifest['plan']
        if (not manifest['complete']or spec['map']!=REV or digest(INFO)!=spec['bridge']
            or spec['previous']!=self.identity or digest(LINKS)!=manifest['source']):
            raise ValueError('Different bridge or paint survey')
        with np.load(LINKS,allow_pickle=False)as f:
            links=f['links'];starts=f['start']
            dirs=f['directed'];features=f['options']
        extra={((int(a),int(b)),(int(c),int(d))):[w for ok,w in zip(opt,WIDTHS)if ok]
            for (a,b,c,d),opt in zip(dirs,features)}
        if self.additional.keys()&extra.keys()or len(extra)!=spec['extra']:raise ValueError('Repeated directed measurement')
        if any(tuple(entry)in self.ids for entry in links):raise ValueError('Repeated paint measurement')
        last=len(self.ids)
        self.additional.update(extra)
        self.ids.update({tuple(entry):last+i for i,entry in enumerate(links)})
        n=spec['rows']
        table=np.empty((n,5,WIDTH),'u1')
        seen=np.zeros(n,'i4')
        for i,b in enumerate(manifest['blocks']):
            name=DIR/f'block-{i:04d}.npz'
            if digest(name)!=b['sha']:raise ValueError('Different survey tile')
            with np.load(name,allow_pickle=False)as f:
                j=f['ix']
                if len(j)!=b['n']or np.min(j)<0 or np.max(j)>=n:raise ValueError('Invalid tile')
                table[j]=f['power'];np.add.at(seen,j,1)
        if not np.all(seen==1)or starts[-1]!=n or np.any(np.diff(starts)<=0):
            raise ValueError('Missing bridge measurements')
        self.offset=np.r_[self.offset,self.offset[-1]+starts[1:]]
        self.table=np.concatenate([self.table,table])
        self.identity=digest(STAMP)
        self.bridges=frozenset(extra)

class Crossings(Streets):
    def __init__(self,mesh):
        super().__init__(Surface(mesh),survey=Paint)
    def road(self,bike,goals):
        line,axis=super().road(bike,goals)
        keys=[tuple(k)for k in axis['nodes']]
        axis['bridgeSurvey']=sum((a,b)in self.paint.bridges for a,b in zip(keys,keys[1:]))
        return line,axis
