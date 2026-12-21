"""Supervised counterexamples after a sealed run. Do not mix with blind results."""
from contextlib import closing
import math
import sys
import time
import re
import cv2
import numpy as np
import psutil
from Field import RESULTS,CACHE,SOURCE,save,read,write,digest,scale,xy
from Field.sa_census import verify,inspect,supported
from Field.sa_campaign import packet,raw_sweep,NATIVE
from Field.sa_split_mesh import SplitRays
from Field.sa_twins import challenge,twins
from Field.sa_separation import volumes


def samples(pose):
    for step in (.65,2.4,4.65,8.63,16.):
        for turn in (0.,math.pi/2,math.pi,3*math.pi/2):
            h=pose['heading']+turn
            eye=np.array(pose['eye'])+step*np.array([math.cos(h),math.sin(h),0.])
            yield step,scale(turn),dict(pose,eye=eye)
    for turn in (.12,-.12,math.pi/2,math.pi):
        yield 0.,scale(turn),dict(pose,heading=pose['heading']+turn)


def probe(tag,version):
    data=[]
    src=RESULTS/f'summary-sa-post-{version}.json'
    if (RESULTS/f'summary-sa-census-{tag}.json').exists():raise FileExistsError(tag)
    doc=read(src)
    if doc['observed']!=digest(RESULTS/f'summary-sa-global-{version}.json'):
        raise ValueError('Different source report')
    with closing(SplitRays(threads=3))as scene:
        twins();volumes()
        for case in doc['cases']:
            if 'decision'not in case:continue
            key=case['id']
            sw,_=raw_sweep(*packet(key),1)
            q=case['decision']
            pose=q['test']
            st=time.perf_counter()
            ref=inspect(scene,sw,pose)
            delay=scale(time.perf_counter()-st)
            was=q.get('accept',False)
            if not was:
                verify(scene,sw,q)
                if q.get('accept'):challenge(scene,sw,q)
            controls=[]
            for distance,turn,trial in samples(pose):
                v=inspect(scene,sw,trial)
                controls.append(dict(distance=distance,turn=turn,passed=supported(v),
                                 margin=(v.get('all')or{}).get('margin'),close=(v.get('close')or{}).get('margin')))
            bad=sum(x['passed']for x in controls)
            saved=bool(q['accept']and xy(case['pose'],q['test']['eye'])<.50)
            data.append(dict(id=key,was=was,approved=saved,standalone=supported(ref),ordering=ref,
                elapsed=delay,rejectedAlternative=bool(q.get('twins')and not q['accept']),controls=controls))
            print(key,supported(ref),saved,delay,bad,flush=True)
    total=sum(len(row['controls'])for row in data)
    false=sum(q['passed']for row in data for q in row['controls'])
    result=dict(source=digest(src),method=digest(SOURCE/'sa_census.py'),cases=data,
        inputs=len(data),controls=total,false=false,narrow=sum(d['standalone']for d in data),
        approved=sum(d['approved']for d in data),previous=sum(d['was']for d in data),
        scope='Diagnostic on supervised poses only. Controls exercise the contrast order gate alone. Further pose and repeated district checks remain mandatory.')
    save('sa-census-'+tag,result)
    print(total,false,result['approved'],flush=True)
    if false:raise AssertionError('Check false acceptances before using this gate')


if __name__=='__main__':
    cv2.setNumThreads(1)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    if len(sys.argv)!=3 or not all(re.fullmatch('[a-z0-9-]+',s)for s in sys.argv[1:]):raise ValueError('IDs')
    probe(*sys.argv[1:])
