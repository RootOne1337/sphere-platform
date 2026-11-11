"""Compose the actual continuous Faggio recording with source-bound route evidence."""

import argparse
import hashlib
import json
import os
from collections import deque
from fractions import Fraction
from pathlib import Path

import av
import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.follow_world import file_sha
from scripts.pilot.browser_route_lab.road_graph import ROAD_GRAPH_SHA256, RoadGraph

WIDTH, HEIGHT = 1440, 810
VIEW = (28, 112)
TEAL, GREEN, ORANGE = (233, 207, 60), (142, 232, 86), (119, 184, 255)
WHITE, MUTED, GRID = (246, 240, 230), (185, 169, 147), (61, 48, 36)
FLOW_GREEN = (123, 166, 99)
ROAD = (104, 81, 60)
CLOCK = Fraction(1, 90000)


def read(path):
    return json.loads(path.read_bytes())


def labels(canvas, entries):
    image = Image.fromarray(cv.cvtColor(canvas, cv.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(image)
    fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for x, y, value, size, color in entries:
        font = ImageFont.truetype(str(fonts / 'segoeuib.ttf'), size)
        draw.text((x, y), value, fill=color[::-1], font=font)
    return cv.cvtColor(np.asarray(image), cv.COLOR_RGB2BGR)


def numeric(canvas, value, point, color=WHITE, size=.67):
    cv.putText(canvas, value, point, cv.FONT_HERSHEY_SIMPLEX, size, color, 1, cv.LINE_AA)


def line(canvas, xy, color, width):
    if len(xy) >= 2:
        cv.polylines(canvas, [np.rint(xy).astype(np.int32)], False, color, width, cv.LINE_AA)


def control_bar(canvas, x, y, value, color):
    value = float(np.clip(value or 0., -1., 1.))
    cv.rectangle(canvas, (x, y), (x + 134, y + 5), GRID, -1)
    center, end = x + 67, x + 67 + round(66 * value)
    if end != center:
        cv.rectangle(canvas, (min(center, end), y), (max(center, end), y + 5), color, -1)
    cv.line(canvas, (center, y - 2), (center, y + 7), MUTED, 1)


def nearest(times, query):
    index = np.clip(np.searchsorted(times, query), 1, len(times) - 1)
    return np.where(np.abs(times[index - 1] - query) <= np.abs(times[index] - query), index - 1, index)


def track_overlay(reference, current, pixels, path):
    if reference is current:
        return pixels, path
    tracked, status, _ = cv.calcOpticalFlowPyrLK(reference, current, pixels[:, None], None,
                                                winSize=(17, 17), maxLevel=2)
    if tracked is None or status is None:
        return [], []
    good = status.ravel().astype(bool)
    if np.count_nonzero(good) < 8:
        return [], []
    p, q = pixels[good], tracked[good, 0]
    valid = np.isfinite(q).all(axis=1) & (np.linalg.norm(q - p, axis=1) <= 32)
    if np.count_nonzero(valid) < 8:
        return [], []
    p, q = p[valid], q[valid]
    warp, mask = cv.estimateAffinePartial2D(p, q, ransacReprojThreshold=2.5, maxIters=80)
    if warp is None or np.count_nonzero(mask) < 8:
        return [], []
    path = cv.transform(path[None], warp)[0] if len(path) else path
    return q[mask.ravel().astype(bool)], path


def map_layout(route, poses):
    trace = np.array(route['camera_trace'])
    origin = trace.mean(axis=0)
    _, _, axes = np.linalg.svd(trace - origin, full_matrices=False)
    horizontal = axes[:2].T
    outline = (trace - origin) @ horizontal
    low, high = outline.min(axis=0), outline.max(axis=0)
    scale = min(318 / max(high[0] - low[0], .01), 228 / max(high[1] - low[1], .01))

    def place(xyz):
        return (((np.asarray(xyz) - origin) @ horizontal) - (low + high) / 2) * [scale, -scale] + [1208, 325]

    return place(trace), place(route['points']), [None if pose is None else place(pose) for pose in poses]


def road_map_layout(drive, rows, graph, teacher):
    receipt = teacher / 'capture.json'
    if file_sha(receipt) != file_sha(Path(drive['reference']) / 'capture.json'):
        raise ValueError('The road report must use the recording bound to this drive')
    steps = teacher / 'teacher-progress.json'
    trace = np.asarray([row['at'][:2] for row in read(steps)['steps']], float)
    if len(trace) < 2 or not np.isfinite(trace).all():
        raise ValueError('The road report requires a finite reference trace')
    low, high = trace.min(axis=0), trace.max(axis=0)
    scale = min(310 / max(high[0] - low[0], 1.), 222 / max(high[1] - low[1], 1.))

    def place(xy):
        return (np.asarray(xy) - (low + high) / 2) * [scale, -scale] + [1211, 326]

    start = np.repeat(np.arange(len(graph.xyz)), np.diff(graph.first))
    links = np.unique(np.sort(np.column_stack((start, graph.to)), axis=1), axis=0)
    projected = np.rint(place(graph.xyz[:, :2])).astype(int)
    edges = projected[links]
    return place(trace), edges, [None if row['at'] is None else place(row['at']) for row in rows]


def source_map(job, hashes):
    key = next(name for name in hashes if name.endswith('/route.json'))
    path = Path(job) / key
    if file_sha(path) != hashes[key]:
        raise ValueError('The source map changed after the recorded drive')
    return read(path)


def drive_map(drive, rows):
    overlaps = drive.get('mapOverlaps') or []
    if not overlaps:
        return source_map(drive['job'], drive['sourceHashes']), [row['pose']['center'] for row in rows]
    maps = drive['windowMaps']
    if len(maps) != len(overlaps) + 1 or not all(link['passed'] for link in overlaps):
        raise ValueError('Missing verified window alignment')
    splits = [(link['firstSharedSeconds'] + link['lastSharedSeconds']) / 2 for link in overlaps]
    for handoff in drive['handoffs']:
        splits[handoff['window'] - 1] = handoff['previousSourceSeconds']
    bounds = [-np.inf, *splits, np.inf]
    transforms, traces, clouds = [], [], []
    linear, translation = np.eye(3), np.zeros(3)
    for index, item in enumerate(maps):
        route = source_map(item['job'], item['sourceHashes'])
        if index:
            link = overlaps[index - 1]['nextToPrevious']
            translation = linear @ link['translation'] + translation
            linear = linear @ (np.asarray(link['rotation']) * link['scale'])
        transforms.append((linear, translation))
        manifest_path = Path(item['job']) / 'input/manifest.json'
        if file_sha(manifest_path) != item['sourceHashes']['input/manifest.json']:
            raise ValueError('The window manifest changed after the recorded drive')
        manifest = read(manifest_path)
        times = np.asarray(route['source_seconds']) + manifest['diagnosticSource']['captureSlice']['firstTimestampUs'] / 1e6
        visible = (times >= bounds[index]) & (times < bounds[index + 1])
        traces.append(np.asarray(route['camera_trace'])[visible] @ linear.T + translation)
        clouds.append(np.asarray(route['points']) @ linear.T + translation)

    poses = []
    for row in rows:
        linear, translation = transforms[row['window']]
        center = row['pose']['center']
        poses.append(None if center is None else linear @ center + translation)
    return dict(camera_trace=np.concatenate(traces), points=np.concatenate(clouds)), poses


def decision_status(observation, frame_ms):
    if (observation is None or observation.get('rejectedLate') or observation.get('vehicleLost')
            or not 0 <= frame_ms - observation['sourceBrowserMs'] < 250):
        return 'wait'
    if observation['pose']['state'] != 'localized':
        return 'wait'
    plan = observation['plan']
    return 'following' if plan['phase'] == 'following' and plan['speedAccepted'] else 'pose'


def render(folder, output, *, roads=None, teacher=None, clip=None):
    cv.setNumThreads(2)
    drive = read(folder / 'progress.json')
    capture = read(folder / 'live-drive-capture.json')
    video = folder / 'live-drive.h264'
    if (drive['phase'] in ('setup', 'running') or capture['video'] != video.name
            or file_sha(video) != capture['videoSha256']):
        raise ValueError('Expected a finalized recording with a matching video hash')
    frames = capture['frames']
    times = np.array([row['timestampUs'] / 1000 for row in frames])
    capture_times = capture['browserStartMs'] + np.array([row['observedMs'] for row in frames])
    rows = drive['observations']
    source_times = np.array([row['sourceBrowserMs'] for row in rows])
    decisions = np.array([row['decisionBrowserMs'] for row in rows])
    if (min(len(frames), len(rows)) < 2 or np.min(np.diff(times)) <= 0
            or np.min(np.diff(source_times)) <= 0 or np.min(np.diff(decisions)) <= 0):
        raise ValueError('Drive clocks are incomplete or out of order')
    clip_first, clip_end = 0, len(frames)
    if clip is not None:
        start_seconds, end_seconds = clip
        if not 0 <= start_seconds < end_seconds <= times[-1] / 1000:
            raise ValueError('Clip must lie within the elapsed capture time')
        clip_first, clip_end = np.searchsorted(times, (start_seconds * 1000, end_seconds * 1000))
        if clip_end - clip_first < 2:
            raise ValueError('Clip must contain at least two captured frames')
    anchors = nearest(capture_times, source_times)
    assigned = nearest(source_times, capture_times)
    sampled_frames = {int(anchor): row for anchor, row in zip(anchors, rows) if row['frame']}
    alignment_errors = []
    finish = drive['phase'] == 'vehicle_camera_trace_end_confirmed'
    visual_only = drive.get('controlInputs', {}).get('videoOnly', False)
    full_throttle = drive.get('pedalPolicy') == 'keyboard_visual_full_throttle_stress'
    feedback = 'положение и темп из видео' if visual_only else 'положение из видео · скорость из симулятора'
    if (roads is None) != (teacher is None):
        raise ValueError('Supply both report roads and the matching reference folder')
    route, poses = drive_map(drive, rows)
    road_edges = None
    if roads is not None:
        route_xy, road_edges, positions = road_map_layout(drive, rows, RoadGraph(roads), teacher)
    else:
        route_xy, cloud_xy, positions = map_layout(route, poses)
    base = np.full((HEIGHT, WIDTH, 3), (31, 19, 12), np.uint8)
    cv.rectangle(base, (1012, 111), (1410, 652), (43, 29, 20), -1)
    cv.rectangle(base, (1030, 190), (1392, 461), (37, 24, 16), -1)
    for x in range(1041, 1392, 28):
        cv.line(base, (x, 190), (x, 460), GRID, 1)
    for y in range(201, 461, 28):
        cv.line(base, (1031, y), (1391, y), GRID, 1)
    if road_edges is None:
        for x, y in cloud_xy[::2].astype(int):
            if 1034 <= x <= 1388 and 194 <= y <= 456:
                cv.circle(base, (x, y), 1, (95, 71, 56), -1)
    else:
        for first, last in road_edges:
            visible, first, last = cv.clipLine((1031, 191, 361, 270), tuple(first), tuple(last))
            if visible:
                cv.line(base, first, last, ROAD, 1, cv.LINE_AA)
    line(base, route_xy, TEAL, 3)
    cv.circle(base, tuple(route_xy[0].astype(int)), 5, WHITE, 1, cv.LINE_AA)
    cv.drawMarker(base, tuple(route_xy[-1].astype(int)), WHITE, cv.MARKER_TILTED_CROSS, 12, 2, cv.LINE_AA)
    window = drive.get('referenceEndSeconds')
    span = f'ПЕРВОЕ ОКНО · 0–{window:.0f} С' if window is not None else 'ПОЛНОЕ ОКНО ЗАПИСИ'
    if duration := drive.get('referenceDurationSeconds'):
        span = f'ВЕСЬ МАРШРУТ · {duration:.0f} С'
    if visual_only:
        span = 'УПРАВЛЕНИЕ ПО ВИДЕО'
    if full_throttle:
        span = 'ПОЛНЫЙ ГАЗ · ПО ВИДЕО'
    road_legend = [] if road_edges is None else [(1320, 476, 'Дороги', 17, MUTED)]
    speed_legend = [(1034, 676, 'Замер симулятора', 15, MUTED)] if visual_only and not full_throttle else []
    base = labels(base, [
        (28, 17, 'SPHERE LAB     /     GTA SAN ANDREAS · EAST BEACH', 17, TEAL),
        (28, 42, 'Faggio · живой автономный заезд', 37, WHITE),
        (1100, 51, span, 19, MUTED),
        (1033, 129, 'Маршрут и положение', 25, WHITE),
        (1034, 163, 'Дорожный граф GTA SA · данные отчёта' if roads is not None
         else 'Проекция 3D-карты · условные единицы', 15, MUTED),
        (1034, 476, 'Эталон', 17, TEAL), (1175, 476, 'Ход бота', 17, GREEN),
        (1034, 514, 'Темп / цель · отн. ед.' if visual_only and not full_throttle
         else 'Скорость симулятора', 15, MUTED),
        (1230, 514, 'Опоры · тек. / след.' if clip else 'Опоры в кадре', 15, MUTED),
        (1034, 563, 'Руль', 14, MUTED), (1230, 563, 'Тормоз / газ', 14, MUTED),
        (28, 677, 'Измеренные опоры', 17, GREEN), (248, 677, 'Опоры между замерами', 17, FLOW_GREEN),
        (517, 677, 'Проекция пути вперёд', 17, TEAL),
        (28, 775, f'Запись игрового экрана · 1× · {feedback}', 15, MUTED),
    ] + road_legend + speed_legend + ([(506, 706, 'Последняя поза · время эталона', 15, MUTED)] if clip else []))
    last_reference_time = []
    known_time = None
    if clip:
        for row in rows:
            if row['referenceSeconds'] is not None:
                known_time = row['referenceSeconds']
            last_reference_time.append(known_time)
    statuses = {}
    for name, caption, color in [('following', 'СЛЕДУЕТ МАРШРУТУ', GREEN),
                                 ('pose', 'ПОЗА ЕСТЬ · ВВОД НА ПАУЗЕ', TEAL), ('wait', 'ПОЗА ОЖИДАЕТСЯ', ORANGE),
                                 ('done', 'ФИНИШ ПОДТВЕРЖДЁН', GREEN), ('stop', 'ПРОГОН ОСТАНОВЛЕН', ORANGE)]:
        statuses[name] = labels(np.full((29, 350, 3), (43, 29, 20), np.uint8), [(0, 1, caption, 16, color)])

    anchor_set = set(anchors.tolist())
    gray_cache, queue, evidence = {}, deque(), []
    stats = dict(overlaid=0, tracked=0, gap=0)
    temporary = output.with_suffix('.part.mp4')
    with av.open(str(video), format='h264') as source, av.open(str(temporary), 'w', options={'movflags': '+faststart'}) as target:
        stream = target.add_stream('libx264', rate=24)
        stream.width, stream.height, stream.pix_fmt = WIDTH, HEIGHT, 'yuv420p'
        stream.codec_context.time_base = CLOCK
        stream.options = {'preset': 'veryfast', 'crf': '20', 'threads': '4'}

        def emit(index, frame, gray):
            if not clip_first <= index < clip_end:
                return
            sampled = int(assigned[index])
            row = rows[sampled]
            anchor = int(anchors[sampled])
            state = row['pose']['state']
            pixels, path = [], []
            exact = abs(capture_times[anchor] - source_times[sampled]) <= 50
            if (state == 'localized' and row['sourceAgeMs'] < 250 and exact and anchor in gray_cache
                    and abs(capture_times[index] - source_times[sampled]) <= 145
                    and row['currentInlierPixels']):
                points = np.array(row['currentInlierPixels'], dtype=np.float32)
                if len(points) != row['pose']['inliers']:
                    raise ValueError('Point count does not match the source observation')
                pixels, path = track_overlay(gray_cache[anchor], gray, points,
                                             np.array(row['pose']['polyline_px'], dtype=np.float32).reshape(-1, 2))
                stats['overlaid'] += bool(len(pixels))
                stats['tracked'] += bool(len(pixels)) and index != anchor
            stats['gap'] += not len(pixels)
            for x, y in np.rint(pixels).astype(int):
                if 2 <= x < 958 and 2 <= y < 538:
                    cv.circle(frame, (x, y), 4, (30, 26, 15), -1, cv.LINE_AA)
                    cv.circle(frame, (x, y), 2, GREEN if index == anchor else FLOW_GREEN, -1, cv.LINE_AA)
            if len(path) >= 2:
                line(frame, path, (43, 34, 13), 8)
                line(frame, path, TEAL, 4)
                cv.arrowedLine(frame, tuple(path[-2].astype(int)), tuple(path[-1].astype(int)), TEAL, 3,
                               cv.LINE_AA, tipLength=.36)
            if len(path):
                target_point = tuple(np.rint(path[-1]).astype(int))
                cv.circle(frame, target_point, 8, (43, 34, 13), 4, cv.LINE_AA)
                cv.circle(frame, target_point, 7, TEAL, 2, cv.LINE_AA)
            canvas = base.copy()
            x, y = VIEW
            canvas[y:y+540, x:x+960] = frame
            upto = int(np.searchsorted(decisions, capture_times[index], side='right')) - 1
            if upto >= 0:
                actual = rows[upto]
                show_position = positions[upto] is not None and (roads is not None
                                                               or actual['pose']['state'] == 'localized')
                if show_position:
                    point = tuple(positions[upto].astype(int))
                    if 1034 <= point[0] <= 1388 and 194 <= point[1] <= 456:
                        if not evidence or np.linalg.norm(np.subtract(point, evidence[-1])) >= 2:
                            evidence.append(point)
                        cv.circle(canvas, point, 7, GREEN, -1, cv.LINE_AA)
                line(canvas, evidence, GREEN, 3)
                progress = actual.get('referenceProgressFraction', actual['plan']['progressFraction']) or 0.
                if visual_only and not full_throttle:
                    plan = actual['plan']
                    observed_pace = plan.get('observedVisualPace') if plan.get('speedAccepted') else None
                    values = observed_pace, plan.get('targetVisualPace')
                    metric = ' / '.join('-' if value is None else f'{value:.1f}' for value in values)
                    if actual.get('kmh') is not None:
                        numeric(canvas, f'{actual["kmh"]:02} km/h', (1200, 692))
                else:
                    metric = '-' if actual['kmh'] is None else f'{actual["kmh"]:02} km/h'
                numeric(canvas, metric, (1034, 550), size=.72)
                if clip:
                    incoming = actual.get('incomingWindow')
                    incoming_count = '-' if incoming is None else incoming['inliers']
                    numeric(canvas, f'{actual["pose"]["inliers"]} / {incoming_count}', (1230, 550), GREEN, .72)
                    if (reference_time := last_reference_time[upto]) is not None:
                        numeric(canvas, f'{reference_time:.2f} s', (792, 726), WHITE, .72)
                else:
                    numeric(canvas, str(len(pixels)) if len(pixels) else '-', (1230, 550), GREEN, .72)
                control_bar(canvas, 1034, 591, actual.get('requestedAnalogSteering'), TEAL)
                pedal = actual.get('appliedAnalogPedal')
                if pedal is None:
                    pedal = 1. if 'KeyW' in actual['keys'] else -1. if {'KeyS', 'Space'}.intersection(actual['keys']) else 0.
                control_bar(canvas, 1230, 591, pedal, ORANGE if (pedal or 0.) < 0 else GREEN)
            else:
                progress = 0.
            closed = capture_times[index] >= decisions[-1] or index == len(frames) - 1
            tag = (('done' if finish else 'stop') if closed else
                   decision_status(rows[upto] if upto >= 0 else None, capture_times[index]))
            canvas[607:636, 1034:1384] = statuses[tag]
            elapsed = times[index] / 1000
            numeric(canvas, f'{int(elapsed)//60:02}:{elapsed % 60:04.1f} / {times[-1]/1000:.1f}s', (28, 728))
            numeric(canvas, f'{progress*100:05.2f}%', (1315, 728), GREEN, .73)
            cv.rectangle(canvas, (28, 745), (1410, 753), GRID, -1)
            cv.rectangle(canvas, (28, 745), (28 + int(1382 * progress), 753), GREEN, -1)
            encoded = av.VideoFrame.from_ndarray(canvas, format='bgr24')
            origin = times[clip_first] if clip else 0
            encoded.pts, encoded.time_base = round((times[index] - origin) * 90), CLOCK
            for packet in stream.encode(encoded):
                target.mux(packet)

        count = 0
        for index, decoded in enumerate(source.decode(video=0)):
            count = index + 1
            if index >= len(frames) or (decoded.width, decoded.height) != (960, 540):
                raise ValueError('Decoded video differs from its capture index')
            if index < clip_first - 7 or index >= clip_end + 6:
                continue
            frame = decoded.to_ndarray(format='bgr24')
            gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
            if sample := sampled_frames.get(index):
                jpeg = folder / f'frames/{sample["sequence"]:06}.jpg'
                rgb = cv.cvtColor(cv.imread(str(jpeg)), cv.COLOR_BGR2RGB)
                if hashlib.sha256(rgb.tobytes()).hexdigest() != sample['pose']['source_rgb_sha256']:
                    raise ValueError('Archived localization frame differs from the drive receipt')
                check = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
                alignment_errors.append(float(cv.absdiff(check, gray).mean()))
            if index in anchor_set:
                gray_cache[index] = gray
            queue.append((index, frame, gray))
            if len(queue) > 6:
                oldest = queue.popleft()
                emit(*oldest)
                gray_cache.pop(oldest[0] - 7, None)
        if count != len(frames):
            raise ValueError('Decoded frame count differs from the capture index')
        for item in queue:
            emit(*item)
        for packet in stream.encode():
            target.mux(packet)
    temporary.replace(output)
    write_json(output.with_suffix('.json'), dict(phase=drive['phase'], captureFrames=count,
               durationSeconds=float(times[-1] / 1000), sourceVideoSha256=capture['videoSha256'],
               clipCaptureSeconds=None if clip is None else list(clip), renderedFrames=int(clip_end - clip_first),
               annotatedVideoSha256=file_sha(output), maxCaptureGapMs=float(np.diff(times).max()),
               roadGraphSha256=ROAD_GRAPH_SHA256 if roads is not None else None,
               roadReferenceSha256=file_sha(teacher / 'teacher-progress.json') if teacher is not None else None,
               synchronizedJpegChecks=len(alignment_errors),
               alignmentMeanAbsoluteLumaP95=float(np.percentile(alignment_errors, 95)) if alignment_errors else None,
               **stats))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--report-roads', type=Path)
    parser.add_argument('--report-teacher', type=Path)
    parser.add_argument('--clip', type=float, nargs=2, metavar=('START', 'END'), help='elapsed capture interval in seconds')
    args = parser.parse_args()
    render(args.run, args.output, roads=args.report_roads, teacher=args.report_teacher, clip=args.clip)


if __name__ == '__main__':
    main()
