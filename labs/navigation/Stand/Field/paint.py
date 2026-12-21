"""Independent paint measurements by vertical rays against today's active geometry."""
from Field.lanes import *
from map_view import sc
from scipy.ndimage import median_filter,gaussian_filter1d
from scipy.signal import find_peaks

def sample(origin,dx,dy,heading=math.pi/2):
    right=np.array([math.sin(heading),-math.cos(heading),0])
    forward=np.array([math.cos(heading),math.sin(heading),0])
    org=(np.array(origin,dtype=float)+dx[None,:,None]*right+dy[:,None,None]*forward).astype('f')
    flat=org.reshape(-1,3)
    rays=np.zeros_like(flat);rays[:,2]=-1
    xlo,ylo,_=flat.min(0);xhi,yhi,_=flat.max(0)
    scene=sc.Scene((xlo,xhi,ylo,yhi),REV,texture_limit=1024)
    colors=[];levels=[]
    for i in range(0,len(flat),32768):
        rgb,depth=scene.sample(flat[i:i+32768],rays[i:i+32768])
        colors.append(rgb);levels.append(depth)
    return np.concatenate(colors).reshape(org.shape),origin[2]-np.concatenate(levels).reshape(org.shape[:2])

def measure(data):
    dx,dy,origin,heading=(data[k]for k in ('dx','dy','origin','angle'))
    lum=data['rgb'].mean(-1)
    grains=lum-median_filter(lum,size=(1,21))
    score=gaussian_filter1d((grains-10).clip(0,100).mean(0),.7)
    peaks=find_peaks(score,distance=30,height=3)[0]
    if len(peaks)!=5:raise ValueError('Ambiguous carriageway')
    marks=[]
    for j in peaks:
        strip=abs(dx-dx[j])<.39
        x=dx[strip]
        w=(grains[:,strip]-12.).clip(0,90)
        mask=w.sum(1)>30
        if mask.mean()<.27:raise ValueError('Weak paint')
        col=(w[mask]@x)/w[mask].sum(1)
        slope,offset=np.polyfit(dy[mask],col,1)
        marks.append(dict(x=scale(offset),slope=round(float(slope),7),visible=scale(mask.mean()),
                          deviation=scale(np.quantile(abs(col-slope*dy[mask]-offset),.95))))
    return dict(origin=origin.tolist(),heading=float(heading),height=scale(np.median(data['z'][:,160:300])),
                marks=marks,limit=[float(dy.min()),float(dy.max())],revision=REV)

def report():
    if not (CACHE/'paint-survey.npz').exists():survey()
    result=measure(np.load(CACHE/'paint-survey.npz'))
    save('paint',result)
    return result

def survey():
    origin=[-2912.875,2505.75,9.85]
    heading=math.atan2(88.,3.75)
    dx=np.linspace(-11.5,11.5,461);dy=np.linspace(-47,51,981)
    color,height=sample(origin,dx,dy,heading)
    print('surface',stats(height[:,160:300].ravel()),flush=True)
    lum=color.mean(axis=2)
    grains=lum-median_filter(lum,size=(1,21))
    score=gaussian_filter1d((grains-10).clip(0,100).mean(0),.7)
    candidates=find_peaks(score,distance=30,height=3)[0]
    print('markings',[(round(dx[j],2),round(score[j],2),round(float((grains[:,j]>12).mean()),3))for j in candidates],flush=True)
    print('strong',[(round(dx[i],2),round(score[i],2))for i in np.argsort(-score)[:9]])
    np.savez_compressed(CACHE/'paint-survey.npz',rgb=color,z=height,dx=dx,dy=dy,origin=origin,angle=heading)
if __name__=='__main__':print(report())
