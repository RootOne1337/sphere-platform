"""Compare native clear/fog day/night frames with vehicle headlights off and on."""

import argparse
import hashlib
import json
from pathlib import Path

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import conditions
from scripts.pilot.browser_route_lab.capture_world import DETAIL_STATE, enter_faggio, read_share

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
        image = cv.imread(str(directory / case['image']))
        if image is None:
            raise ValueError('Missing lighting diagnostic image')
        h, w = image.shape[:2]
        width, height = min(w, h * 16 / 9), min(h, w * 9 / 16)
        x, y = round((w - width) / 2), round((h - height) / 2)
        image = cv.resize(image[y:y + round(height), x:x + round(width)], (960, 540),
                          interpolation=cv.INTER_AREA)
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


def run(renderer, output):
    from playwright.sync_api import sync_playwright

    output.mkdir(parents=True, exist_ok=False)
    variants = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
            receipt = conditions.install(page, renderer, dict(hour=12, weatherId=0, headlights=False))
            page.goto(SOURCE, wait_until='domcontentloaded', timeout=45000)
            page.wait_for_function(f'() => ({DETAIL_STATE})().ready', timeout=90000)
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
    parser.add_argument('--renderer', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(LOCAL_PILOT):
        parser.error('Output must stay inside the isolated local pilot directory')
    run(args.renderer.resolve(), output)


if __name__ == '__main__':
    main()
