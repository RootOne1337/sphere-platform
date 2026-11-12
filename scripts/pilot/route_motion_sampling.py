"""Select real source frames by measured image motion, keeping turns in view."""
from __future__ import annotations

import time
from bisect import bisect_right

from scripts.pilot.route_geometry_selection import MAX_OBSERVED_GAP_SECONDS
from scripts.pilot.route_masks import capture_exclusions
from scripts.pilot.video_observations import track_source_points


def _fill_observation_gaps(frames, selected):
    ticks = [row['relative_ticks_90k'] for row in frames]
    gap_limit = round(MAX_OBSERVED_GAP_SECONDS * 90000)
    covered = [selected[0]]
    for target in selected[1:]:
        end = target['relative_ticks_90k']
        while end - covered[-1]['relative_ticks_90k'] > gap_limit:
            previous = covered[-1]['relative_ticks_90k']
            after_previous = bisect_right(ticks, previous)
            index = max(after_previous, bisect_right(ticks, previous + gap_limit) - 1)
            if ticks[index] >= end:
                break
            covered.append(frames[index])
        covered.append(target)
    return covered


def select_motion_rows(frames, motion, *, max_images=240, vehicle=False):
    """Deterministic bounded selection; scores are pixels, never metres or poses."""
    if len(frames)<2 or not 2<=max_images<=240:
        raise ValueError('motion_sampling_budget')
    duration=frames[-1]['relative_ticks_90k']/90000
    threshold,minimum,maximum=20.,.12,max(.2 if vehicle else .5,duration/200)
    fallback = None
    for _ in range(20):
        selected,travel=[frames[0]],0.
        for row in frames[1:]:
            value=motion.get(row['index'],0.)
            if not isinstance(value,(int,float)) or not 0<=value<=1000:
                raise ValueError('motion_sampling_score')
            travel+=value
            elapsed=(row['relative_ticks_90k']-selected[-1]['relative_ticks_90k'])/90000
            if elapsed>=maximum or elapsed>=minimum and travel>=threshold:
                selected.append(row);travel=0.
        last=frames[-1]
        if selected[-1]['index']!=last['index']:
            if len(selected)>1 and last['relative_ticks_90k']-selected[-1]['relative_ticks_90k']<minimum*45000:
                selected[-1]=last
            else:selected.append(last)
        if len(selected)<=max_images:
            report = dict(method='source-optical-motion-v1', motionThresholdPixels=threshold,
                          minSeconds=minimum, maxSeconds=maximum, metricScaleKnown=False,
                          posesUsed=False, sourceFrames=len(frames), vehicleOverlap=vehicle)
            covered = _fill_observation_gaps(frames, selected)
            if len(covered) <= max_images:
                return _sampling_result(covered, report, len(covered) - len(selected))
            if fallback is None:
                fallback = selected, report
        threshold*=1.25;minimum*=1.1;maximum*=1.1
    if fallback is not None:
        return _sampling_result(*fallback, 0)
    raise ValueError('motion_sampling_budget')


def _sampling_result(rows, report, added):
    gap = max(b['relative_ticks_90k'] - a['relative_ticks_90k'] for a, b in zip(rows, rows[1:]))
    return frozenset(row['index'] for row in rows), dict(report, views=len(rows),
        temporalCoverageViewsAdded=added, maxSelectedGapSeconds=gap / 90000)


def sample_video(capture, mask_mode, check, progress=None):
    import cv2
    import numpy as np
    from motor_worker.browser_teach import decoded_browser

    width,height=capture.geometry;scale=min(1.,480/max(width,height));size=(round(width*scale),round(height*scale))
    from scripts.pilot.route_mask_raster import raster_provenance, reconstruction_mask
    mask=reconstruction_mask(capture_exclusions(mask_mode,capture.manifest),size)
    previous=None;motion={};decoded=0;began=checked=time.monotonic();cv2.setNumThreads(2)
    for row,frame in decoded_browser(capture):
        now=time.monotonic()
        if now-began>180:raise RuntimeError('motion_sampling_timeout')
        if now-checked>3:
            check();checked=now
            if progress:progress(decoded,len(capture.frames))
        gray=cv2.resize(frame.to_ndarray(format='gray'),size,interpolation=cv2.INTER_AREA)
        if previous is not None:
            points=cv2.goodFeaturesToTrack(previous,180,.015,10,mask=mask)
            if points is not None and len(points)>=15:
                moved,good=track_source_points(previous,gray,points,tolerance=1.)
                origins, destinations = points[good, 0], moved[good]
                inside = ((destinations >= 0) & (destinations < size)).all(axis=1)
                origins, destinations = origins[inside], destinations[inside]
                pixels = np.minimum(np.rint(destinations).astype(int), np.asarray(size) - 1)
                allowed = mask[pixels[:, 1], pixels[:, 0]] != 0
                if allowed.sum() >= 15:
                    motion[row['index']] = float(np.median(np.linalg.norm(
                        destinations[allowed] - origins[allowed], axis=1)))
        previous=gray;decoded+=1
    if decoded!=len(capture.frames):raise ValueError('motion_sampling_decode')
    vehicle=(capture.manifest.get('config',{}).get('profile') or {}).get('mode')=='vehicle_buttons'
    indices,report=select_motion_rows(capture.frames,motion,vehicle=vehicle)
    report.update(decodedFrames=decoded,seconds=time.monotonic()-began,trackingResolution=list(size),
                  scoresMeasured=len(motion),sourceModified=False,maskRasterization=raster_provenance())
    return indices,report
