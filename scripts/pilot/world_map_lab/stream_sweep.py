"""Discard isolated decoder blanks while preserving the camera anchor and final heading."""
import cv2
import numpy as np
from .visual_sweep import canonicalize as measure_sweep
from .visual_sweep import observed_views as measure_observed_views

def decoder_blank(image):
    if (not isinstance(image,np.ndarray) or image.dtype!=np.uint8 or image.ndim!=3
            or image.shape[2]!=3 or not image.shape[0] or image.shape[0]*16!=image.shape[1]*9):
        raise ValueError("invalid_survey_frame")
    small=cv2.resize(image,(80,45),interpolation=cv2.INTER_AREA)
    return bool(np.max(np.ptp(small,axis=(0,1)))<=3)

def _usable_frames(frames):
    blanks=[i for i,image in enumerate(frames) if decoder_blank(image)]
    if not blanks:
        return frames, {}
    if 0 in blanks or len(frames)-1 in blanks:
        raise ValueError("unusable_survey_endpoint")
    if len(blanks)>max(1,len(frames)//6) or any(b==a+1 for a,b in zip(blanks,blanks[1:])):
        raise ValueError("survey_interrupted")
    rejected=set(blanks)
    kept=[frame for i,frame in enumerate(frames) if i not in rejected]
    return kept,dict(discardedBlankFrames=blanks,sourceFrames=[i for i in range(len(frames)) if i not in rejected])

def canonicalize(frames,focal=201.0):
    kept, source = _usable_frames(frames)
    images, info = measure_sweep(kept, focal)
    return images, dict(info, **source)

def observed_views(frames,focal=201.0):
    kept, source = _usable_frames(frames)
    images, info, masks = measure_observed_views(kept, focal, reconnect=True)
    original = source.get("sourceFrames", list(range(len(kept))))
    if info["sourceIds"][0] != 0:
        raise ValueError("unusable_survey_anchor")
    info["sourceIds"] = [original[i] for i in info["sourceIds"]]
    if len(info["sourceIds"]) != len(frames):
        source["sourceFrames"] = info["sourceIds"]
    return images, dict(info, **source), masks
