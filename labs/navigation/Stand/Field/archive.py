"""Read all preserved client videos with timestamps. Never infer time from WebM nominal 1000 Hz."""
from Field import *
from scripts.pilot.world_map_lab.visual_sweep import pair
import cv2
import hashlib
cv2.setNumThreads(2)
CLIPS=RUN/'live-preflight/3019-search-replay'

def captures():
    return sorted(CLIPS.rglob('*.webm'))

def sample(path,step=.27,limit=2400):
    cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
    if not cap.isOpened():raise ValueError('video_unreadable')
    try:
        index=0;t=0.;sent=0
        while sent<limit:
            if not cap.grab():break
            stamp=cap.get(cv2.CAP_PROP_POS_MSEC)/1000
            if stamp>=t:
                ok,im=cap.retrieve()
                if not ok:break
                if stamp<0 or (index>0 and stamp<=0):raise ValueError('missing media timestamps')
                yield index,stamp,cv2.resize(im,(640,360),interpolation=cv2.INTER_AREA)
                t=stamp+step
                sent+=1
            index+=1
    finally:cap.release()

def scan(path,idx):
    # Scan for rotation with the actual focal calibration. Any failed link breaks the sequence.
    alg=cv2.ORB_create(750,scaleFactor=1.21,nlevels=7,edgeThreshold=19,fastThreshold=9)
    matcher=cv2.BFMatcher(cv2.NORM_HAMMING)
    frames=[];chain=0;heading=0.;previous=None;prev_t=None
    for i,stamp,img in sample(path):
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        k,d=alg.detectAndCompute(gray,None)
        current=(np.array([pt.pt for pt in k]),d)
        flow=pair(previous,current,matcher,201.)if previous is not None and stamp-prev_t<1 else None
        rotation=None;count=0
        if flow is None:
            chain+=1;heading=0.
        else:
            rot,count=flow;axis=cv2.Rodrigues(rot)[0].ravel()
            rotation=np.degrees(axis).tolist();heading-=rotation[1]
        previous=current;prev_t=stamp
        frames.append(dict(i=i,t=scale(stamp),chain=chain,yaw=scale(heading),matches=count,
                pitchDelta=scale(rotation[0]) if rotation else None))
    groups={}
    for i,v in enumerate(frames):groups.setdefault(v['chain'],[]).append(v)
    def span(block,period=None):
        angles=np.array([v['yaw']for v in block])
        if not period:return float(np.ptp(angles))
        seconds=np.array([v['t']for v in block]);j=np.searchsorted(seconds,seconds+period,'right')
        return max(float(np.ptp(angles[k:h]))for k,h in enumerate(j))
    big=sorted(groups.values(),key=span,reverse=True)
    windows=[dict(start=block[0]['t'],end=block[-1]['t'],span=scale(span(block)),within10=scale(span(block,10)),frames=len(block))for block in big[:8]]
    return dict(id=f'R{idx:02d}',sha256=digest(path),duration=frames[-1]['t'] if frames else 0.,
            sampled=len(frames),segments=chain,windows=windows,selectedFrames=frames)

def run():
    report=[]
    for idx,path in enumerate(captures()):
        out=RUNS/f'archive-{idx:02d}.json'
        row=scan(path,idx)
        write(out,row);row.pop('selectedFrames')
        print(idx,row['duration'],row['sampled'],row['segments'],str(row['windows'][0])[:95]if row['windows']else '-',flush=True)
        report.append(row);write(RUNS/'archive.json',report)
if __name__=='__main__':run()
