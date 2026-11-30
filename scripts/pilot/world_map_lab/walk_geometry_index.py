"""Bounded local index for exact walking-height and solid queries on the immutable source mesh."""
from functools import lru_cache
import math

import numpy as np
try:
    from numba import njit
except ImportError:
    njit = None

from scripts.pilot.world_map_lab.world_navmesh import TILE
from scripts.pilot.world_map_lab.survey_clearance import measure


def scan_faces(faces, tags, a, b, fractions):
    levels = np.full((len(fractions), 5), np.nan)
    solid = False
    dx, dy, dz = b - a
    length = math.hypot(dx,dy)
    extension = .05 * abs(dz) / length if length >= .001 else 0.
    for i in range(len(faces)):
        tri = faces[i]
        k, lower, upper = tags[i]
        if upper < min(a[2], b[2]) - 4.5 or lower > max(a[2], b[2]) + 13.5:
            continue
        if (tri[:, 0].min() > max(a[0], b[0])+1.5 or tri[:, 0].max() < min(a[0], b[0])-1.5
                or tri[:, 1].min() > max(a[1], b[1])+1.5 or tri[:, 1].max() < min(a[1], b[1])-1.5):
            continue
        ax, ay, az = tri[0]
        bx, by, bz = tri[1] - tri[0]
        cx, cy, cz = tri[2] - tri[0]
        nx, ny, det = by*cz-bz*cy, bz*cx-bx*cz, bx*cy-by*cx
        normal = det / max(1e-8, math.sqrt(nx*nx+ny*ny+det*det))
        if k == 1 or (k == 0 and normal < .7):
            # The reference clipper handles all possible collisions and their diagnostics.
            if tri[:, 2].max() >= min(a[2], b[2])+.375-extension-1e-6 and tri[:, 2].min() <= max(a[2], b[2])+1.875+extension+1e-6:
                solid = True
        group = -1
        if k == 0 and normal > .7:
            group = 0
        elif k == 3:
            group = 1
        elif k == 4:
            group = 2
        elif k == 5:
            group = 3
        elif k == 2:
            group = 4
        if group < 0 or abs(det) <= 1e-7:
            continue
        for j, fraction in enumerate(fractions):
            x, y, z = a[0]+dx*fraction-ax, a[1]+dy*fraction-ay, a[2]+dz*fraction
            u, v = (x*cy-y*cx)/det, (bx*y-by*x)/det
            if u < -1e-7 or v < -1e-7 or u+v > 1.0000001:
                continue
            value = az + bz*u + cz*v
            old = levels[j,group]
            if math.isnan(old) or abs(value-z) < abs(old-z):
                levels[j,group] = value
    return levels, solid


if njit is not None:
    scan_faces = njit(cache=True, nogil=True)(scan_faces)


class WalkGeometryIndex:
    bin_size = 12

    def __init__(self, surface):
        self.data, self.index = surface.data, surface.index
        self.chunks, self.origin = surface.chunks, surface.origin
        self.bounds = lru_cache(maxsize=256)(self.chunk_bounds)
        self.nearby = lru_cache(maxsize=384)(self.local_faces)

    def chunk_bounds(self, i):
        offset, count, *_ = self.chunks[i]
        tri = np.ndarray((count,3,3), "<f4", self.data, offset)
        return tri, tri[:,:,:2].min(axis=1), tri[:,:,:2].max(axis=1)

    def local_faces(self, x0,y0,x1,y1,tx0,ty0,tx1,ty1):
        selected = set()
        for tx in range(tx0,tx1+1):
            for ty in range(ty0,ty1+1):
                selected.update(self.index.get((tx,ty), ()))
        lo = np.array([x0,y0])*self.bin_size
        hi = (np.array([x1,y1])+1)*self.bin_size
        faces, tags = [], []
        for i in sorted(selected):
            tri,mn,mx = self.bounds(i)
            keep = ((mn <= hi) & (mx >= lo)).all(axis=1)
            if np.any(keep):
                faces.append(tri[keep])
                tags.append(np.repeat([self.chunks[i][2:]], np.count_nonzero(keep), axis=0))
        if not faces:
            return np.empty((0,3,3)), np.empty((0,3))
        return np.concatenate(faces).astype(float), np.concatenate(tags).astype(float)

    def walk(self, a, b, samples):
        a,b = np.asarray(a,float),np.asarray(b,float)
        x0,y0 = np.minimum(a[:2],b[:2])-1.5
        x1,y1 = np.maximum(a[:2],b[:2])+1.5
        ox,oy = self.origin
        faces,tags = self.nearby(*(math.floor(v) for v in (x0/self.bin_size,y0/self.bin_size,
                x1/self.bin_size,y1/self.bin_size,(x0-ox)/TILE,(oy-y1)/TILE,(x1-ox)/TILE,(oy-y0)/TILE)))
        fractions = np.linspace(0,1,samples) if math.hypot(b[0]-a[0],b[1]-a[1]) >= .001 else np.zeros(1)
        levels,solid = scan_faces(faces,tags,a,b,fractions)
        if solid:
            keep = ((tags[:,2] >= min(a[2],b[2])-4.5) & (tags[:,1] <= max(a[2],b[2])+13.5)
                    & (faces[:,:,:2].min(1) <= [x1,y1]).all(1) & (faces[:,:,:2].max(1) >= [x0,y0]).all(1))
            return measure(dict(a=a,b=b,mode="walk",samples=samples),self.data,self.index,self.chunks,self.origin,
                           candidates=(faces[keep],tags[keep,0]))
        names = ("floor","road","paving","footpath","water")
        profile=[]
        for f,values in zip(fractions,levels):
            row={key: None if math.isnan(v) else round(float(v),3) for key,v in zip(names,values)}
            row["referenceZ"]=round(float(a[2]+(b[2]-a[2])*f),3)
            profile.append(row)
        return dict(profile=profile, bodyIntersections=0, blockingHeight=0., blockedFrom=None, blockedTo=None, firstIntersections=[])
