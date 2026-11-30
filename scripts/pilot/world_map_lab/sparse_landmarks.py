"""Measure stationary scene detail above the ground where a regular grid has little support."""
import cv2
import numpy as np


def patch_votes(reference, observed, depth, height):
    """Select reference-only corners in separate cells, then score those fixed pixels."""
    stable = ((depth > 1.2) & (depth < 155.) & (height > -.45)
              & ((cv2.dilate(depth, None) - cv2.erode(depth, None)) < np.maximum(.4, depth * .08)))
    # A thin pole still needs a contiguous patch belonging to its source object.
    inside = cv2.boxFilter(stable.astype(np.float32), -1, (7, 7)) >= .86
    strength = cv2.cornerMinEigenVal(reference, 5)
    strength[~inside] = 0
    h, w = depth.shape
    votes = []
    for y in range(12, h-12, 36):
        for x in range(12, w-12, 40):
            region = strength[y:min(y+36,h-8), x:min(x+40,w-8)]
            _, peak, _, (dx, dy) = cv2.minMaxLoc(region)
            if peak < .00012:
                continue
            u,v=x+dx,y+dy
            patch=np.s_[v-4:v+5,u-4:u+5]
            a=reference[patch].astype(np.float32)
            if a.std()<10:
                continue
            # Rectified RGB and the rasterised mesh can sample opposite sides
            # of a subpixel edge. Limit registration to one analysis pixel.
            b=observed[v-5:v+6,u-5:u+6]
            corr=float(cv2.matchTemplate(b,a.astype(np.uint8),cv2.TM_CCOEFF_NORMED).max()) if b.std()>2 else 0.
            votes.append((u,v,round(corr,4)))
    return votes


def supported(views):
    hits=[[v for v in votes if v[2]>=.70] for votes in views]
    return (sum(map(len,hits))>=7 and sum(bool(group) for group in hits)>=3
            and sum(len(group)>=2 for group in hits)>=2
            and any(len(group)>=3 and max(np.ptp(np.array(group)[:,:2],axis=0))>=64 for group in hits))
