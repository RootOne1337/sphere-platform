"""Shared validation and bounded working directories for Sphere field trials."""
from paths_mobile import HOME, NET, TEMP, REF, RUN, BASE, MOBILE, STAND, read, write, digest
from pathlib import Path
import math
import os
import sys
import time
import json
import shutil
import statistics
import numpy as np

WORLD = Path("D:/SphereRouteLabArtifacts/2026-11-27-world-metre-atlas")
REV = read(NET / "journey/route.json")["revision"]
if REV != read(WORLD / "stations.json")["mapRevision"]:
    raise RuntimeError("Survey map is stale")
RESULTS = HOME / "results"
RUNS = RESULTS / "field"
CACHE = TEMP / "field"
SOURCE = BASE / "Field"
for _p in (RUNS, CACHE):
    if _p.resolve() != _p.absolute() or not _p.is_relative_to(HOME):
        raise ValueError("Invalid working folder")
    _p.mkdir(exist_ok=True)
if shutil.disk_usage(HOME).free < 15 * 2**30:
    raise RuntimeError("Space guard, lab is low on space")
def angle(value):
    return math.remainder(value, math.tau)
def limit(value, low, high):
    return max(low, min(high, value))
def xy(a, b):
    return math.hypot(a[0]-b[0], a[1]-b[1])
def longitude(a,b):
    return math.atan2(b[1]-a[1],b[0]-a[0])
def plain(path):
    return [[float(x) for x in p] for p in path]
def length(path):
    return sum(math.dist(x,y) for x,y in zip(path,path[1:]))
def scale(value):
    return round(float(value), 4)
def stats(a):
    if not len(a):return None
    return dict(zip(('min','p50','p90','p95','p99','max'),map(scale,np.percentile(a,[0,50,90,95,99,100]))))
def save(name, value):
    if not name.replace('-','').replace('_','').isalnum():raise ValueError(name)
    write(RESULTS / ('summary-'+name+'.json'),value)
