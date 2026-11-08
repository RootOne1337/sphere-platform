"""Entire saved video -> bounded production HTTP pose/planner, latest-only.

Held-out source frames, receiver wall clock, binary JPEG, no Android input.
The video does NOT respond to commands: this is not closed-loop navigation.
Only a minimal isolated fixture is created, then discarded with its receipt.
Optional half-open media intervals suppress input while keeping its clock.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.request import Request,urlopen


from scripts.pilot.browser_route_lab.limits import MAX_CAPTURE_SECONDS

MAX_REPLAY_SECONDS = MAX_CAPTURE_SECONDS
# Do not feed a queued 100 ms-old frame after an expensive query. At the lab's
# 24 fps this budget is approximately one frame; source timestamps stay intact.
MAX_PRESENTATION_LAG_SECONDS = .05


def file_sha(path):
    with Path(path).open('rb') as file:return hashlib.file_digest(file,'sha256').hexdigest()


def observation_timing(presented_at, sent_at, answered_at, *, scheduled_at=None):
    if (not all(math.isfinite(t) for t in (presented_at,sent_at,answered_at))
            or not presented_at<=sent_at<=answered_at):
        raise ValueError('replay_observation_clock_invalid')
    age=(answered_at-presented_at)*1000
    timing = dict(encodeMs=(sent_at-presented_at)*1000, replyMs=(answered_at-sent_at)*1000,
                  queryAgeMs=age, queryExpired=age>=250)
    if scheduled_at is not None:
        if not math.isfinite(scheduled_at) or scheduled_at > presented_at:
            raise ValueError('replay_observation_clock_invalid')
        source_age = (answered_at-scheduled_at)*1000
        timing.update(presentationLagMs=(presented_at-scheduled_at)*1000,
                      sourceAgeMs=source_age, sourceExpired=source_age>=250)
    return timing


def validate_drop_windows(windows, max_seconds):
    """Return sorted half-open intervals without moving any source timestamps."""
    ordered = []
    for window in windows:
        if (not isinstance(window, (tuple, list)) or len(window) != 2
                or any(type(value) not in (int, float) or not 0 <= value <= max_seconds
                       for value in window)
                or window[0] >= window[1]):
            raise ValueError('full_replay_drop_window_range')
        ordered.append(tuple(window))
    ordered.sort()
    if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
        raise ValueError('full_replay_drop_window_overlap')
    return ordered


def parse_drop_window(value):
    try:
        start, end = map(float, value.split(':'))
    except ValueError as error:
        raise argparse.ArgumentTypeError('expected START:END in source media seconds') from error
    return start, end


def query_provenance(reference, query, reference_indices):
    """Different file names/IDs do not make a copied video an independent run."""
    if reference.geometry[0]*query.geometry[1] != query.geometry[0]*reference.geometry[1]:
        raise ValueError('replay_query_aspect_mismatch')
    source_hash=file_sha(reference.root/'video.h264');query_hash=file_sha(query.root/'video.h264')
    same_pixels=source_hash==query_hash
    same_id=reference.manifest['id']==query.manifest['id']
    if same_id and not same_pixels:
        raise ValueError('replay_query_capture_id_reused')
    return dict(referenceCaptureId=reference.manifest['id'],queryCaptureId=query.manifest['id'],
        referenceVideoSha256=source_hash,queryVideoSha256=query_hash,
        queryManifestSha256=file_sha(query.root/'manifest.json'),
        distinctCaptureFiles=not same_pixels,
        relation='same_video_heldout' if same_pixels else 'different_video_unlabelled',
        sameRouteVerified=False,independentGameplayConfirmed=False,
        fovCompatibility='same_aspect_fov_unverified'),set(reference_indices) if same_pixels else set()


def run(source, output, *, query=None, max_seconds=55, drop_windows=()):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime
    initialize_route_cpu_runtime()
    import cv2 as cv
    import numpy as np
    from motor_worker.browser_teach import validate_browser,decoded_browser
    from motor_worker.route_localization import SparseRoute
    from scripts.pilot.reconstruction_service import Jobs,BoundedServer,handler
    from scripts.pilot.route_replay_snapshot import snapshot,discard_snapshot
    from scripts.pilot.resource_guard import windows_memory
    from scripts.pilot.check_route_localization_cost import private_bytes

    root=Path.cwd().resolve();source=Path(source).resolve();output=Path(output).resolve()
    query=Path(query).resolve() if query is not None else source/'input'
    if (not source.is_relative_to(root/'.local-pilot/reconstruction-jobs') or not output.is_relative_to(root/'.local-pilot')
            or not query.is_relative_to(root/'.local-pilot') or output.exists()
            or any(output.is_relative_to(p) or p.is_relative_to(output) for p in (source,query))
            or type(max_seconds) not in (int,float) or not 5<=max_seconds<=MAX_REPLAY_SECONDS
            or windows_memory()['availableRamBytes']<4.75*1024**3):
        raise ValueError('full_replay_scope_or_resources')
    outages = [dict(startSeconds=start, endSeconds=end, droppedSourceFrames=0)
               for start, end in validate_drop_windows(drop_windows, max_seconds)]
    nav=json.loads((source/'navigation/active.json').read_bytes())['id']
    receipt=json.loads((source/'navigation'/nav/'receipt.json').read_bytes())
    route=SparseRoute.load(source/'navigation'/nav/'route.json',sha256=receipt['sha256'])
    files=[source/'geometry.json',source/'input/manifest.json',source/'navigation'/nav/'route.json']
    hashes={str(p.relative_to(root)):file_sha(p) for p in files}
    recipe={p:file_sha(root/p) for p in ('motor_worker/route_localization.py','motor_worker/route_tracking.py',
        'motor_worker/walk_route.py','motor_worker/route_reference_view.py','scripts/pilot/route_workspace.py',
        'scripts/pilot/check_route_full_replay.py')}
    reference=validate_browser(source/'input');capture=validate_browser(query)
    provenance,excluded=query_provenance(reference,capture,route.source_frame_indices)
    hashes[str(query.relative_to(root)/'manifest.json')]=provenance['queryManifestSha256']
    hashes[str(query.relative_to(root)/'video.h264')]=provenance['queryVideoSha256']
    cv.setNumThreads(4)
    output.mkdir();key=secrets.token_hex(32);identity=secrets.token_hex(16);target=output/'jobs'/identity
    snapshot(source,target,key)
    jobs=Jobs(output/'jobs',root/'.local-pilot/motor-amd-venv/Scripts/python.exe')
    server=BoundedServer(('127.0.0.1',0),BaseHTTPRequestHandler);server.RequestHandlerClass=handler(jobs,'http://127.0.0.1:3015',server.server_address[1])
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    sid,epoch=secrets.token_hex(16),secrets.token_hex(16)

    def request(action, body=None, raw=None, sequence=None):
        headers={'Origin':'http://127.0.0.1:3015','X-Sphere-Reconstruction':'1','X-Job-Key':key}
        if raw is not None:
            headers.update({'Content-Type':'image/jpeg','X-Route-Session':sid,'X-Capture-Epoch':epoch,
                            'X-Frame-Sequence':str(sequence),'X-Walk-Motion':'0'})
        else:raw=json.dumps(body).encode()
        with urlopen(Request(f'http://127.0.0.1:{server.server_address[1]}/jobs/{identity}/navigation/{action}',data=raw,headers=headers),timeout=10) as response:
            return json.load(response)

    rows=[];skipped=0;last_media=-1.;sequence=0;opened=False;cpu=time.process_time();wall=time.perf_counter();peak_private=private_bytes()
    outage_index = 0
    try:
        request('walk-start',dict(id=sid,captureEpoch=epoch,width=capture.geometry[0],height=capture.geometry[1],sceneConfirmed=True,
            footCameraAssumptionConfirmed=True,startMode='recognized_route',cameraTracking=True,
            cameraControl='continuous_drag_v1',clientVersion='walk_live_v8'))
        opened=True;wall=time.perf_counter();first_media=None
        last_dropped_due = None
        for row,image in decoded_browser(capture):
            seconds=row['relative_ticks_90k']/90000
            if seconds>max_seconds:break
            if first_media is None:first_media=seconds
            due = wall + seconds - first_media
            while outage_index < len(outages) and seconds >= outages[outage_index]['endSeconds']:
                outage_index += 1
            if outage_index < len(outages) and seconds >= outages[outage_index]['startSeconds']:
                outages[outage_index]['droppedSourceFrames'] += 1
                last_dropped_due = due
                continue
            if row['index'] in excluded or seconds-last_media<.095:continue
            lag=time.perf_counter()-due
            if lag>MAX_PRESENTATION_LAG_SECONDS:skipped+=1;continue
            while lag < 0:
                time.sleep(-lag)
                lag = time.perf_counter() - due
            last_media=seconds;sequence+=1
            presented_at=time.perf_counter()
            rgb=cv.resize(image.to_ndarray(format='rgb24'),(960,540),interpolation=cv.INTER_AREA)
            encoded,jpeg=cv.imencode('.jpg',cv.cvtColor(rgb,cv.COLOR_RGB2BGR),[cv.IMWRITE_JPEG_QUALITY,92])
            if not encoded:raise RuntimeError('jpeg')
            raw=jpeg.tobytes();began=time.perf_counter()
            result=request('observe-jpeg',raw=raw,sequence=sequence)
            timing=observation_timing(presented_at,began,time.perf_counter(),scheduled_at=due)
            if result['jpegSha256']!=hashlib.sha256(raw).hexdigest() or result['physicalActions']!=0:raise RuntimeError('query_scope_or_hash')
            pose,plan=result['pose'],result['walk']
            rows.append(dict(index=row['index'],seconds=seconds,pose=pose['state'],poseReason=pose['reason'],inliers=pose['inliers'],
                segment=pose['segment'],center=pose['center'],rotation=pose['rotation'],poseProgress=pose['progress_units'],
                crossTrackUnits=pose['cross_track_units'],medianErrorPx=pose['median_error_px'],phase=plan['phase'],reason=plan['reason'],stick=plan['stick'],
                effectiveStick=plan['stick'] if not timing['queryExpired'] else [0,0],progress=plan['progressFraction'],targetViewCamera=plan.get('targetViewCamera'),
                computeMs=result['computeMs'],method=result['method'],
                localizationDiagnostic=result.get('localizationDiagnostic'),**timing))
            if 'recoveryGate' in plan:
                rows[-1]['recoveryGate'] = plan['recoveryGate']
            peak_private=max(peak_private,private_bytes())
            if sequence%100==0:print(json.dumps(dict(observations=sequence,sourceSeconds=seconds,phase=plan['phase'],pose=pose['state'])),flush=True)
        if last_dropped_due is not None:
            # With a trailing outage there may be no later query to pace the gap.
            remaining = last_dropped_due - time.perf_counter()
            if remaining > 0:
                time.sleep(remaining)
    finally:
        try:
            if opened:request('stop',dict(id=sid))
        finally:
            server.shutdown();server.server_close();thread.join(3)
            if not thread.is_alive():discard_snapshot(target,output/'fixture-receipt.json')
    from collections import Counter
    if not rows:raise ValueError('full_replay_no_query_frames')
    result=dict(schema='sphere-route-entire-video-http-check-v1',physicalActions=0,independentGameplay=False,closedLoop=False,
        syntheticSourceClock=False,latestOnly=True,presentationLagLimitMs=MAX_PRESENTATION_LAG_SECONDS*1000,
        referenceFramesExcluded=bool(excluded),query=provenance,maxSeconds=max_seconds,
        runtimeSources=recipe,runtimeUnchanged=all(file_sha(root/p)==sha for p,sha in recipe.items()),sourceHashes=hashes,
        sourceUnchanged=all(file_sha(root/p)==sha for p,sha in hashes.items()),
        observations=len(rows),skippedLate=skipped,firstSeconds=rows[0]['seconds'],lastSeconds=rows[-1]['seconds'],
        dropWindows=outages,droppedSourceFrames=sum(window['droppedSourceFrames'] for window in outages),
        counts=dict(Counter(r['pose'] for r in rows)),planReasons=dict(Counter(r['reason'] for r in rows)),
        cpuCoreSeconds=time.process_time()-cpu,wallSeconds=time.perf_counter()-wall,peakSampledPrivateBytes=peak_private,
        replyMs=dict(p50=float(np.median([r['replyMs'] for r in rows])),p95=float(np.percentile([r['replyMs'] for r in rows],95)),maximum=max(r['replyMs'] for r in rows)),
        queryAgeMs=dict(p50=float(np.median([r['queryAgeMs'] for r in rows])),p95=float(np.percentile([r['queryAgeMs'] for r in rows],95)),maximum=max(r['queryAgeMs'] for r in rows)),
        sourceAgeMs=dict(p50=float(np.median([r['sourceAgeMs'] for r in rows])),p95=float(np.percentile([r['sourceAgeMs'] for r in rows],95)),maximum=max(r['sourceAgeMs'] for r in rows)),
        ageBasis='decoded_query_presentation_before_jpeg; excludes Android/browser delivery',
        sourceAgeBasis='scheduled_media_presentation; excludes Android/browser delivery',
        expiredReplies=sum(r['replyMs']>=250 for r in rows),expiredQueries=sum(r['queryExpired'] for r in rows),
        expiredSourceFrames=sum(r['sourceExpired'] for r in rows),samples=rows)
    (output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--job',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--query',type=Path);parser.add_argument('--max-seconds',type=float,default=55)
    parser.add_argument('--drop-window', action='append', type=parse_drop_window, default=[],
                        metavar='START:END', help='skip source frames in [START, END) seconds; repeatable')
    args=parser.parse_args();r=run(args.job,args.output,query=args.query,max_seconds=args.max_seconds,drop_windows=args.drop_window);print(json.dumps({k:v for k,v in r.items() if k not in {'samples','sourceHashes'}}))
