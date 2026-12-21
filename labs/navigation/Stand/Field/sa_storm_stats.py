"""Audit brightness transients near failures without changing the observation stream."""
from Field import *
import cv2,psutil
p=psutil.Process()
p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
p.cpu_affinity(p.cpu_affinity()[-3:])
from Field.sa_session import NATIVE
cv2.setNumThreads(1)
def study(name):
 d=read(NATIVE/f'{name}.json')
 q=read(RESULTS/f'summary-sa-{name}.json')
 offset=q['duration']-q['video']['duration']
 cap=cv2.VideoCapture(str(NATIVE/f'{name}.webm'),cv2.CAP_FFMPEG,[cv2.CAP_PROP_N_THREADS,2])
 seq=[]
 while cap.grab():
    t=cap.get(cv2.CAP_PROP_POS_MSEC)/1000.+offset
    if t<d['rows'][0]['t']-.2:continue
    if t>60:break
    ok,im=cap.retrieve()
    if not ok:break
    img=cv2.resize(im,(144,81),interpolation=cv2.INTER_AREA)
    road=img[49:,:];sky=img[:29,:]
    seq.append([t,float(img.mean()),float(road.mean()),float(sky.mean())])
 cap.release()
 a=np.array(seq)
 k=a[:,1]>53
 hit=a[k]
 spikes=[]
 if len(hit):
    for one in np.split(hit,np.where(np.diff(hit[:,0])>.15)[0]+1):spikes.append([round(one[0,0],3),round(one[-1,0],3),round(one[:,1].max(),2)])
 print(name,np.around(np.percentile(a[:,1],[5,50,95,100]),1),spikes,flush=True)
 evidence=[]
 for q in d['rows']:
    if (q['fail']==1 or q['fail']==5) and q['t']<60:
        j=np.argmin(abs(a[:,0]-q['t']))
        if q['fail']==5 or (j>0 and (a[max(j-4,0):j+2,1]).max()>50):
            evidence.append(dict(at=q["t"],consecutive=q["fail"],brightness=list(map(scale,a[max(0,j-3):j+2,1]))) )
 return dict(name=name,offset=scale(offset),source=digest(NATIVE/f'{name}.webm'),spikes=spikes,evidence=evidence)
rows=[study('delivery-'+x)for x in ('nightway','nightpath','midnight')]
save('sa-night-flashes',dict(rows=rows,limits='Initial 60 s or shorter. Mean of downsampled RGB. Bright periods above 53 grouped over 150 ms. Association only.'))
