"""Paired scooter replay and deliberately displaced poses, using locally supplied recordings."""
from Field.sa_shuttle import *
from Field import sa_strip_ncc
import psutil

class Texture(Rider):
    def __init__(self,*args):
        super().__init__(*args)
        self.strips=sa_strip_ncc

def inspect_tape(tag,name):
    sa_strip_ncc.preload()
    cv2.setNumThreads(1)
    data,images=snapshots(tag);line=Arc(data['path'])
    with closing(local(line,threads=3))as scene:
        runs={}
        # Replay reads pixels, parking point, time and keys. No intermediate truth is available.
        for cls in (Rider,Texture):
            runs[cls.__name__]=drive(cls,line,scene,data['ticks'],images)
        result={label:assess(tag,rows)for label,rows in runs.items()}
        for label,out in result.items():
            out.update(strips=sum('strip'in row for row in runs[label]))
            print(label,out,flush=True)
        s=np.asarray(read(NATIVE/f'{tag}-score.json')['skeleton'])
        # Separate stress test. Seed from a known wrong pose after scoring both replays.
        offsets=[(0.,0.,0.),(1.65,0.,0.),(-1.65,0.,0.),(4.5,0.,0.),(-8.,0.,0.),(0.,.85,0.),(0.,-.85,0.),(0.,0.,.145)]
        checks=[]
        for i in range(2,len(images),5):
            t=data['ticks'][i][0];r=s[np.argmin(abs(s[:,0]-t))]
            p=r[13:16];h=math.atan2(r[17],r[16])
            for j,(a,b,c) in enumerate(offsets):
                v=sa_strip_ncc.estimate(scene,images[i],p+a*bearing(h)+b*bearing(h-math.pi/2),h+c,OPTICS[1][0])
                if v:checks.append(dict(frame=i,offset=j,error=scale(xy(v[0],p)),delta=scale(angle(v[1]-h)),**v[-1]['strip']))
        k=len(range(2,len(images),5))
        summary=dict(input=tag,hash=digest(NATIVE/f'{tag}.npz'),replays=result,offsets=offsets,
                     positives=k,confirmed=sum(x['offset']==0 for x in checks),negatives=k*(len(offsets)-1),
                     false=sum(x['offset']!=0 for x in checks),accepted=checks,
                     scope='Same timed tape. Separate displaced controls use the nearest observer pose after scoring. Decision times depend on system load.')
        save('sa-strip-'+name,summary)
        print('controls',summary['confirmed'],k,summary['false'],summary['negatives'],flush=True)
        return summary
if __name__=='__main__':
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    inspect_tape(sys.argv[1],sys.argv[2])
