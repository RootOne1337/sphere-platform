"""Drive an offline or streamed pan by observed camera rotation. Caller owns the frame clock."""
import math
import time
import cv2
import numpy as np
from .stream_sweep import canonicalize,decoder_blank
from .visual_sweep import pair

def collect(read_frame,look,*,budget_s=30,max_reads=60,focal=201.):
    detector=cv2.SIFT_create(nfeatures=1000,contrastThreshold=.012)
    matcher=cv2.BFMatcher()
    frames=[];last=None;events=[];turns=0;misses=0;rotation=np.eye(3);angles=[0.]
    tick=time.monotonic()
    def push(amount):
        nonlocal turns
        look(amount);turns+=1
    status='scan_budget_exhausted'
    for i in range(max_reads):
        if time.monotonic()-tick>=budget_s:break
        frame=read_frame()
        if frame is None or decoder_blank(frame):
            events.append('waiting_for_image')
            continue
        small=cv2.resize(frame,(640,360),interpolation=cv2.INTER_AREA)
        gray=cv2.cvtColor(small,cv2.COLOR_RGB2GRAY)
        keys,desc=detector.detectAndCompute(gray,None)
        feat=(np.asarray([k.pt for k in keys],np.float32).reshape(-1,2),desc)
        if last is None:
            if desc is None or len(keys)<12:
                events.append('weak_initial_image')
                if i%3==2:push(.12)
                continue
        else:
            # Render timestamps alone do not prove a camera command took effect.
            update=pair(last,feat,matcher,focal)
            if update is None:
                misses+=1;events.append('unmatched_view')
                if misses==3:push(-.12)
                if misses>=7:status='lost_overlap';break
                continue
            vec=cv2.Rodrigues(update[0])[0].ravel()
            if np.linalg.norm(vec)<math.radians(4):
                misses+=1;events.append('unchanged_view')
                if misses%3==0:push(.18)
                if misses>=9:status='camera_unresponsive';break
                continue
            rotation=rotation@update[0]
            angles.append(math.atan2(rotation[0,2],rotation[2,2]))
        frames.append(frame);last=feat;misses=0
        ordered=np.sort(np.mod(angles,math.tau))
        gap=math.degrees(float(np.max(np.diff(np.r_[ordered,ordered[0]+math.tau]))))
        if len(frames)>=12 and gap<40 and abs(angles[-1])<math.radians(28):
            try:
                _,s=canonicalize(frames,focal)
                if s['closureErrorDeg'] is not None:
                    events.append('completed');status='complete';break
            except ValueError as exc:events.append(str(exc))
        # The relative angle is confirmed before scheduling the next camera pulse.
        push(.34)
    return frames,dict(status=status,events=events,commands=turns,confirmedViews=len(frames),
                       measuredSpanDeg=360-gap if frames else 0.,seconds=time.monotonic()-tick)
