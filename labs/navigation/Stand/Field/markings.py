"""Transverse paint survey. A line must be supported by surface samples, not graph lane counts.
Cache one luminance and height profile per metre, never nadir screenshots.
"""
from Field.bike_line import *
from Field.paint import sc
from scipy.signal import find_peaks
from scipy.ndimage import gaussian_filter1d,median_filter
GAP=.05
AXIS=np.arange(-280,281)*GAP

def select_routes(v):
    plan=read(CACHE/'lane-design.json')
    keep=[0,1,3,4,5,6];starts=[v[tuple(plan[i]['src'])] for i in keep]
    for i,r in enumerate(plan):
        if i in keep or r['meters']<1100 or min(r['left'],r['right'])<1:continue
        p=v[tuple(r['src'])]
        if min(xy(p,x)for x in starts)<550:continue
        starts.append(p);keep.append(i)
    return keep

def profiles(arc,s,offsets=AXIS):
    pos=np.array([arc.at(k)for k in s])
    headings=np.array([arc.heading(k,1.4)for k in s])
    side=np.c_[np.sin(headings),-np.cos(headings),np.zeros(len(pos))]
    out=np.zeros((len(pos),len(offsets)),dtype='u1')
    z=np.zeros_like(out,dtype='i2')
    for start in range(0,len(s),560):
        part=slice(start,start+560)
        pts=pos[part,None,:]+side[part,None,:]*offsets[None,:,None]
        flat=(pts.reshape(-1,3)+[0.,0.,1.4]).astype('f')
        xmin,ymin,_=flat.min(0);xmax,ymax,_=flat.max(0)
        scene=sc.Scene((xmin-3.,xmax+3.,ymin-3.,ymax+3.),REV,texture_limit=1024)
        light=[];height=[]
        for i in range(0,len(flat),65536):
            orig=flat[i:i+65536];down=np.zeros_like(orig);down[:,2]=-1.
            rgb,dep=scene.sample(orig,down)
            light.append(np.rint(rgb.mean(1)).astype('u1'))
            height.append(np.rint((1.4-dep)*100).clip(-30000,30000).astype('i2'))
        del scene
        out[part]=np.concatenate(light).reshape(pts.shape[:2])
        z[part]=np.concatenate(height).reshape(pts.shape[:2])
    return out,z

def source(i):return CACHE/f'marking-{i}.npz'
def survey():
    v,_,_=read_vehicle_paths()
    approved=select_routes(v)
    print('selected',approved,flush=True)
    for i in approved:
        if source(i).exists():continue
        orig=time.perf_counter();arc=from_graph(v,i)
        s=np.arange(.32,arc.total,.94)
        light,dz=profiles(arc,s)
        np.savez_compressed(source(i),arc=np.array(arc.p),s=s,dx=AXIS,light=light,dz=dz,revision=REV)
        print(i,round(arc.total),np.round(arc.p[0]).astype(int),scale(time.perf_counter()-orig),flush=True)

def lines(sm,width=22):
    a=sm['light'].astype('f');dz=sm['dz'];arc=Arc(sm['arc'])
    expected=median_filter(a,(1,21))
    score=gaussian_filter1d((a-expected-10).clip(0,100),.9,axis=1)
    score[abs(dz-dz[:,280:281])>30]=0
    rows=[]
    for i in range(0,len(a),width):
        window=score[i:i+width]
        power=window.mean(0)
        peaks=find_peaks(power,distance=44,height=2.7)[0]
        peaks=[int(j)for j in peaks if (window[:,max(0,j-3):j+4].max(1)>11).mean()>=.17]
        rows.append((round(sm['s'][i],1),[(round(float(AXIS[j]),2),round(float(power[j]),1))for j in peaks]))
    return rows

if __name__=='__main__':
    if len(sys.argv)==1:survey()
    else:
        for i in sys.argv[1:]:
            a=np.load(source(int(i)))
            for d,p in lines(a):print(i,d,' '.join(f'{x:.2f}({y:.0f})'for x,y in p))
