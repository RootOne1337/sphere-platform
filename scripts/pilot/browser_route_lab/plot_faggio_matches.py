"""Recheck archived live frames and draw actual 2D-to-3D correspondences."""

import argparse
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from scripts.pilot.browser_route_lab.faggio_report_style import COLORS, apply, heading


def recheck(tracker, image):
    from motor_worker.route_localization import extract_features

    pixels, descriptors = extract_features(image, tracker.mask)
    solution = tracker._solve(pixels, descriptors)
    return pixels, solution


def make_report(drive_path, output, requested, regions=None):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime

    initialize_route_cpu_runtime()
    import cv2 as cv
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np

    from motor_worker.policy import PolicyFrame
    from motor_worker.route_localization import RouteLocalizer, SparseRoute
    from scripts.pilot.atomic_json import write_json
    from scripts.pilot.browser_route_lab.follow_world import hashes_unchanged

    class ReviewLocalizer(RouteLocalizer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.candidates = []

        def _verify_correspondences(self, world, image):
            verified = super()._verify_correspondences(world, image)
            if verified is not None:
                self.candidates.append((verified[0], image))
            return verified

    drive = json.loads(drive_path.read_bytes())
    job = Path(drive['job'])
    if drive['phase'] in {'running', 'setup'} or not hashes_unchanged(job, drive['sourceHashes']):
        raise ValueError('Drive must be final and its source map must match the receipt')
    map_id = json.loads((job / 'navigation/active.json').read_bytes())['id']
    map_name = f'navigation/{map_id}/route.json'
    route = SparseRoute.load(job / map_name, sha256=drive['sourceHashes'][map_name])
    archived = [row for row in drive['observations'] if row['frame']]
    chosen = [min(archived, key=lambda row: abs(row['seconds'] - seconds)) for _, seconds in requested]
    if len({row['sequence'] for row in chosen}) != len(chosen):
        raise ValueError('Requested observations point to the same archived frame')

    apply(plt)
    fig = plt.figure(figsize=(18, 4.1 * ((len(chosen) + 1) // 2) + 2.3), facecolor=COLORS['background'])
    heading(fig, '02', 'Какие ориентиры видит Sphere',
            'Кадры живого заезда · соответствия 2D↔3D в карте записи · координаты GTA не использовались')
    grid = fig.add_gridspec((len(chosen) + 1) // 2, 2, left=.055, right=.945, bottom=.14, top=.817,
                            wspace=.08, hspace=.36)
    report = []
    region_views = []
    for index, ((label, _), row) in enumerate(zip(requested, chosen)):
        expected_name = f'frames/{row["sequence"]:06}.jpg'
        if row['frame'] != expected_name:
            raise ValueError('Archived frame path does not match its sequence')
        raw = (drive_path.parent / expected_name).read_bytes()
        image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
        if image is None or image.shape != (540, 960, 3):
            raise ValueError('Unexpected archived frame geometry')
        rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB)
        rgb_bytes = rgb.tobytes()
        rgb_sha = hashlib.sha256(rgb_bytes).hexdigest()
        if rgb_sha != row['pose']['source_rgb_sha256']:
            raise ValueError('Archived image differs from the original localization input')
        original = row['pose']
        pixels = row.get('currentInlierPixels')
        distance = None
        evidence = 'live'
        region_specs = (regions or {}).get(str(row['sequence']), [])
        if pixels is None or region_specs:
            epoch, episode, goal = (str(uuid4()) for _ in range(3))
            tracker = ReviewLocalizer(route, capture_epoch=epoch, episode_id=episode, goal_revision=goal,
                                      candidate_limit=8)
            frame = PolicyFrame(epoch, 1, time.monotonic(), 960, 540, rgb_bytes)
            detected, solved = recheck(tracker, frame)
            if pixels is None:
                pixels = [] if solved is None else solved[5]
                if solved is not None and original['center'] is not None:
                    distance = float(np.linalg.norm(solved[0] - original['center']))
                evidence = 'rechecked'
        if evidence == 'live' and (len(pixels) != original['inliers']
                                   or original['state'] not in {'localized', 'confirming'}):
            raise ValueError('Stored matches do not agree with the original localization result')
        pixels = np.asarray(pixels, dtype=float).reshape(-1, 2)
        if (len(pixels) > 4096 or not np.isfinite(pixels).all()
                or (pixels < 0).any() or (pixels >= (960, 540)).any()):
            raise ValueError('Landmark pixels exceed the observation geometry')
        ax = fig.add_subplot(grid[index // 2, index % 2])
        ax.imshow(rgb)
        if len(pixels):
            ax.scatter(*np.asarray(pixels).T, c=COLORS['actual'], s=15, edgecolors=COLORS['background'], lw=.55)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f'{index + 1:02}   {label}   ·   {row["seconds"]:.1f} с', loc='left', fontsize=14, pad=8)
        state = {'localized': 'поза подтверждена', 'confirming': 'поза проверяется',
                 'unknown': 'поза отклонена'}[original['state']]
        late = row['sourceAgeMs'] >= 250
        ax.text(0, -.065, f'Живой заезд · {state} · {original["inliers"]} опор', transform=ax.transAxes,
                color=COLORS['stop'] if late else COLORS['ink'], fontsize=10, va='top')
        caption = ('Точки из заезда' if evidence == 'live'
                   else f'Повторная сверка · порог {ReviewLocalizer.DESCRIPTOR_MATCH_RATIO:.2f}')
        ax.text(1, -.136, f'{caption}  {len(pixels)}', transform=ax.transAxes,
                color=COLORS['actual'], fontsize=10, ha='right', va='top')
        ax.text(0, -.136, f'Возраст к решению · {row["sourceAgeMs"]:.0f} мс', transform=ax.transAxes,
                color=COLORS['muted'], fontsize=9, va='top')
        report.append(dict(label=label, sequence=row['sequence'], seconds=row['seconds'], frame=expected_name,
                           rgbSha256=rgb_sha, liveState=original['state'], liveInliers=original['inliers'],
                           sourceAgeMs=row['sourceAgeMs'], evidence=evidence, shownInliers=len(pixels),
                           independentCenterDeltaRouteUnits=distance, currentPixels=pixels.tolist()))
        if region_specs:
            if solved is None:
                raise ValueError('The selected region frame has no geometrically verified candidate')
            pairs = next(points for center, points in tracker.candidates if center is solved[0])
            report[-1]['regions'] = region_counts(cv, np, region_specs, detected, pairs, solved[5])
            region_views.append((rgb, report[-1]))
    fig.text(.055, .041, 'Зелёные точки — совпадения после геометрической проверки. '
             'Повторная сверка оценивает кадр отдельно; живой заезд учитывает свежесть и последовательность кадров.',
             color=COLORS['muted'], fontsize=10)
    fig.savefig(output, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    write_json(output.with_suffix('.json'), dict(schema='sphere-lab-frame-correspondence-report-v1',
               sourceMapSha256=drive['sourceHashes'][map_name],
               liveDescriptorRatio=drive.get('descriptorMatchRatio'),
               reviewDescriptorRatio=ReviewLocalizer.DESCRIPTOR_MATCH_RATIO, observations=report))
    if region_views:
        draw_regions(plt, np, region_views, output.with_stem(output.stem + '-regions'))


def region_counts(cv, np, specs, detected, candidates, inliers):
    layers = dict(detected=detected, candidatePairs=candidates, verified=inliers)
    result = []
    for spec in specs:
        polygon = np.asarray(spec['polygon'], np.float32)
        if (polygon.ndim != 2 or polygon.shape[1] != 2 or not 3 <= len(polygon) <= 16
                or not np.isfinite(polygon).all() or (polygon < 0).any() or (polygon >= (960, 540)).any()
                or cv.contourArea(polygon) <= 0):
            raise ValueError('Region exceeds the observation geometry')
        result.append(dict(label=spec['label'], polygon=spec['polygon'], **{
            name: [list(point) for point in points if cv.pointPolygonTest(polygon, tuple(point), False) >= 0]
            for name, points in layers.items()
        }))
    return result


def draw_regions(plt, np, views, output):
    from matplotlib.patches import Polygon

    fig = plt.figure(figsize=(17, 3.4 * len(views) + 2.5), facecolor=COLORS['background'])
    heading(fig, '03', 'Где теряются опоры', 'От признака на кадре до геометрически подтверждённой привязки к 3D-карте')
    grid = fig.add_gridspec(len(views), 2, left=.055, right=.94, bottom=.087, top=.80,
                            width_ratios=(1.65, 1), wspace=.16, hspace=.28)
    stages = [('detected', 'Найдено на кадре', COLORS['teacher']),
              ('candidatePairs', 'Есть пара в 3D-карте', COLORS['stop']),
              ('verified', 'Принято после PnP', COLORS['actual'])]
    for index, (image, row) in enumerate(views):
        ax = fig.add_subplot(grid[index, 0])
        ax.imshow(image)
        ax.set_axis_off()
        ax.set_title(f'{row["label"]}   ·   {row["seconds"]:.1f} с', loc='left', fontsize=13, weight='bold')
        table = fig.add_subplot(grid[index, 1], facecolor=COLORS['panel'])
        table.set_axis_off()
        for column, (_, _, color) in enumerate(stages):
            table.text(.59 + column * .18, .90, str(column + 1), ha='center', color=color, weight='bold')
        for n, region in enumerate(row['regions'], 1):
            polygon = np.asarray(region['polygon'])
            ax.add_patch(Polygon(polygon, fill=False, ec=COLORS['ink'], lw=1, alpha=.9))
            ax.text(*polygon[0], str(n), fontsize=9, weight='bold', color=COLORS['background'],
                    bbox=dict(boxstyle='circle,pad=.22', facecolor=COLORS['ink'], edgecolor=COLORS['background']))
            y = .90 - n * .18
            table.text(.01, y, f'{n:02}   {region["label"]}', fontsize=11)
            for col, (layer, _, color) in enumerate(stages):
                points = np.asarray(region[layer]).reshape(-1, 2)
                table.text(.59 + col * .18, y, str(len(points)), ha='center', color=color, fontsize=13, weight='bold')
                if len(points):
                    ax.scatter(*points.T, c=color, s=6 + col * 9, ec=COLORS['background'], lw=.32)
    for col, (_, label, color) in enumerate(stages):
        fig.text(.055 + col * .29, .044, f'{col + 1}   {label}', color=color, fontsize=11, weight='bold')
    fig.savefig(output, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--frame', action='append', required=True, metavar='LABEL=SECONDS')
    parser.add_argument('--regions', type=Path, help='JSON polygons keyed by archived sequence number')
    args = parser.parse_args()
    if not 2 <= len(args.frame) <= 8:
        parser.error('Select two to eight archived frames')
    requested = [(label, float(seconds)) for label, seconds in (item.rsplit('=', 1) for item in args.frame)]
    regions = json.loads(args.regions.read_bytes()) if args.regions else None
    make_report(args.drive.resolve(), args.output.resolve(), requested, regions)


if __name__ == '__main__':
    main()
