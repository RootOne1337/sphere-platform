"""Compare native clear/fog day/night frames with vehicle headlights off and on."""

import argparse
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import conditions
from scripts.pilot.browser_route_lab.capture_world import (
    DETAIL_STATE, enter_faggio, install_virtual_pointer_lock, read_share, require_virtual_pointer_lock,
)

LOCAL_PILOT = Path(__file__).resolve().parents[3] / '.local-pilot'
CASES = (
    ('day-clear-off', 12, 0, False), ('night-clear-off', 23, 0, False),
    ('day-fog-off', 12, 9, False), ('night-fog-off', 23, 9, False),
    ('day-clear-on', 12, 0, True), ('night-clear-on', 23, 0, True),
    ('day-fog-on', 12, 9, True), ('night-fog-on', 23, 9, True),
)
SOURCE = ('https://samp.directory/ru/tools/world?at=2829,-1616,12.5'
          '&to=2829,-1636,12.5&m=f&car=462.52.39.0.&probe=1')


def match_frames(directory, variants):
    import cv2 as cv
    import numpy as np
    from motor_worker.route_localization import extract_gray_features

    features = {}
    for case in variants:
        image = read_frame(directory, case)
        cv.imwrite(str(directory / ('crop-' + case['image'])), image)
        mask = np.full((540, 960), 255, np.uint8)
        mask[470:] = 0  # One identical, small rider exclusion in every condition.
        features[case['name']] = extract_gray_features(cv.cvtColor(image, cv.COLOR_BGR2GRAY), mask)
    pairs = [('day-clear-off', row['name']) for row in variants if row['name'] != 'day-clear-off']
    pairs += [(name[:-2] + 'off', name) for name in features if name.endswith('-on')]
    pairs = list(dict.fromkeys(pairs))
    results = []
    for first, second in pairs:
        points1, desc1 = features[first]
        points2, desc2 = features[second]
        neighbors = cv.BFMatcher(cv.NORM_L2).knnMatch(desc1, desc2, k=2) if len(desc2) >= 2 else []
        matches = [row[0] for row in neighbors if len(row) == 2 and row[0].distance < .75 * row[1].distance]
        homography, inliers = None, None
        if len(matches) >= 8:
            cv.setRNGSeed(17)
            homography, inliers = cv.findHomography(np.float32([points1[m.queryIdx] for m in matches]),
                np.float32([points2[m.trainIdx] for m in matches]), cv.RANSAC, 3)
        results.append(dict(reference=first, query=second, referenceFeatures=len(points1),
                            queryFeatures=len(points2), ratioPairs=len(matches),
                            homographyInliers=int(inliers.sum()) if homography is not None else 0))
    return results


def read_frame(directory, case):
    import cv2 as cv
    import numpy as np

    name = case['name']
    if name not in {row[0] for row in CASES} or case['image'] != f'{name}.png':
        raise ValueError('Invalid lighting frame identity')
    path = directory / case['image']
    if not 0 < path.stat().st_size <= 8 * 1024**2:
        raise ValueError('Lighting frame exceeds its size limit')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != case['imageSha256']:
        raise ValueError('Lighting frame differs from its receipt')
    image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
    if image is None or not (400 <= image.shape[0] <= 1080 and 900 <= image.shape[1] <= 1920):
        raise ValueError('Lighting frame dimensions are outside the lab viewport limits')
    h, w = image.shape[:2]
    width, height = min(w, h * 16 / 9), min(h, w * 9 / 16)
    x, y = round((w - width) / 2), round((h - height) / 2)
    return cv.resize(image[y:y + round(height), x:x + round(width)], (960, 540),
                     interpolation=cv.INTER_AREA)


def check_map(frames, navigation, output):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime

    initialize_route_cpu_runtime()
    import cv2 as cv
    from motor_worker.policy import PolicyFrame
    from motor_worker.route_localization import SparseRoute
    from motor_worker.route_tracking import AnchoredRouteLocalizer

    receipt = json.loads((navigation / 'receipt.json').read_bytes())
    route = SparseRoute.load(navigation / 'route.json', sha256=receipt['sha256'])
    variants = json.loads((frames / 'variants.json').read_bytes())['variants']
    if len(variants) != len(CASES) or {row['name'] for row in variants} != {row[0] for row in CASES}:
        raise ValueError('An eight-case lighting matrix is required')
    observations = []
    for variant in variants:
        desired = variant['requested']
        conditions.verify(variant['actual'], desired, vehicle=True)
        if (variant['name'], desired['hour'], desired['weatherId'], desired['headlights']) not in CASES:
            raise ValueError('Lighting receipt does not match its case')
        frame = read_frame(frames, variant)
        epoch, episode, goal = (str(uuid4()) for _ in range(3))
        tracker = AnchoredRouteLocalizer(route, capture_epoch=epoch, episode_id=episode,
                                        goal_revision=goal, clock=time.monotonic)
        rgb = cv.cvtColor(frame, cv.COLOR_BGR2RGB).tobytes()
        started = time.monotonic()
        pose = tracker.observe(PolicyFrame(epoch, 1, started, 960, 540, rgb),
                               episode_id=episode, goal_revision=goal, scene='active')
        observations.append(dict(case=variant['name'], state=pose.state, reason=pose.reason,
                                 inliers=pose.inliers, segment=pose.segment,
                                 wallMs=(time.monotonic() - started) * 1000, diagnostic=tracker.last_diagnostic))
    write_json(output, dict(schema='sphere-lighting-map-probe-v1', mapSha256=receipt['sha256'],
                           scope='single-frame-cold-start-candidates', physicalActions=0,
                           observations=observations))


def run(renderer, output):
    from playwright.sync_api import sync_playwright

    output.mkdir(parents=True, exist_ok=False)
    variants = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
            install_virtual_pointer_lock(page)
            receipt = conditions.install(page, renderer, dict(hour=12, weatherId=0, headlights=False))
            page.goto(SOURCE, wait_until='domcontentloaded', timeout=45000)
            page.wait_for_function(f'() => ({DETAIL_STATE})().ready', timeout=90000)
            require_virtual_pointer_lock(page)
            resume = page.get_by_role('button', name='Продолжить', exact=True)
            if resume.is_visible():
                resume.click()
            enter_faggio(page, page.locator('canvas').first, resume)
            page.keyboard.down('Space')
            for name, hour, weather, lights in CASES:
                desired = dict(hour=hour, weatherId=weather, headlights=lights)
                page.evaluate('(v)=>Object.assign(window.sphereLabConditions,v)',
                              conditions.validate_conditions(desired))
                case_receipt = dict(receipt, requested=desired)
                actual = conditions.settle(page, case_receipt, vehicle=True)
                image = output / f'{name}.png'
                page.locator('canvas').first.screenshot(path=str(image))
                variants.append(dict(name=name, requested=desired, actual=actual, image=image.name,
                    imageSha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                    evaluationCamera=read_share(page.url)))
                write_json(output / 'variants.json', dict(renderer=receipt, variants=variants,
                           detail=page.evaluate(DETAIL_STATE), coordinatesUsedByMatcher=False))
                print(name, actual, flush=True)
            page.keyboard.up('Space')
        finally:
            browser.close()
    results = match_frames(output, variants)
    write_json(output / 'matching.json', dict(
        scope='same-pose-2d-diagnostic-not-PnP-or-navigation', cases=results,
        method='canonical RootSIFT, exact L2 ratio 0.75, homography RANSAC 3px, seed 17',
        navigationQualified=False, coordinatesUsedByMatcher=False))
    print(json.dumps(results), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--renderer', type=Path)
    source.add_argument('--frames', type=Path, help='existing eight-case capture directory')
    parser.add_argument('--navigation', type=Path, help='sealed map directory for a saved-frame pose probe')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(LOCAL_PILOT) or output.exists():
        parser.error('Use a new output path inside the isolated local pilot directory')
    if args.frames:
        if args.navigation is None or not all(path.resolve().is_relative_to(LOCAL_PILOT)
                                              for path in (args.frames, args.navigation)):
            parser.error('Saved frames and navigation map must both be inside the local pilot directory')
        check_map(args.frames.resolve(), args.navigation.resolve(), output)
    elif args.navigation is not None:
        parser.error('--navigation requires --frames')
    else:
        run(args.renderer.resolve(), output)


if __name__ == '__main__':
    main()
