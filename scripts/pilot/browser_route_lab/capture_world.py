"""Record a continuous public solo-map passage with browser inputs and frame timestamps."""

import argparse
import base64
import hashlib
import json
import math
import random
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
WORLD = 'https://samp.directory/ru/tools/world'
CAPTURE_JS = (ROOT / 'capture_canvas.js').read_text(encoding='utf-8')
DETAIL_STATE = r"""() => {
  const canvas = document.querySelector('canvas');
  const box = canvas?.getBoundingClientRect();
  const loaded = performance.getEntriesByType('resource')
    .map(entry => ({path: new URL(entry.name).pathname, bytes: entry.decodedBodySize, end: entry.responseEnd}))
    .filter(entry => /^\/game\/world\/[ct]\d+\.bin$/.test(entry.path) && entry.bytes > 0);
  const geometry = loaded.filter(entry => /\/c\d+\.bin$/.test(entry.path));
  const textures = loaded.filter(entry => /\/t\d+\.bin$/.test(entry.path));
  const loading = /загрузка (карты|деталей)|loading (map|details)/i.test(document.body.innerText);
  const quietMs = loaded.length ? performance.now() - Math.max(...loaded.map(entry => entry.end)) : 0;
  return {
    ready: box?.width >= 900 && box.height >= 400 && !loading && geometry.length > 0 &&
      textures.length > 0 && quietMs >= 1200,
    width: box?.width, height: box?.height, loading, quietMs, geometry, textures,
  };
}"""
MOVE_POINTER = '(delta) => document.dispatchEvent(new MouseEvent("mousemove", {movementX:delta,bubbles:true}))'


def read_share(url):
    fields = parse_qs(urlsplit(url).query)
    if 'at' not in fields or 'to' not in fields:
        return None
    return {field: [float(value) for value in fields[field][0].split(',')] for field in ('at', 'to')}


def validate_scenario(scenario):
    if not 3 <= len(scenario['stages']) <= 20:
        raise ValueError('Use 3–20 bounded stages')
    for field in ('at', 'to'):
        if len(scenario[field]) != 3 or not all(math.isfinite(value) for value in scenario[field]):
            raise ValueError(f'Invalid camera {field}')
    total = 0
    for stage in scenario['stages']:
        if (not .05 <= stage['seconds'] <= 15 or
                not -1000 <= stage.get('mouseX', 0) <= 1000 or
                not 1 <= stage.get('steps', 1) <= 24 or
                any(key not in ('KeyW', 'KeyA', 'KeyS', 'KeyD', 'Space', 'KeyQ', 'Shift') for key in stage.get('keys', []))):
            raise ValueError(f'Invalid stage {stage}')
        total += stage['seconds']
    if not 5 <= total <= 120:
        raise ValueError('Stage durations must sum to 5–120 seconds')
    return total


def shifted_scenario(scenario, seed):
    rng = random.Random(seed)
    at, to = scenario['at'], scenario['to']
    dx, dy, dz = [target - origin for origin, target in zip(at, to, strict=True)]
    distance = math.hypot(dx, dy)
    if distance < .01:
        raise ValueError('A random start needs a horizontal view direction')
    lateral = rng.uniform(-2., 2.)
    yaw = math.radians(rng.uniform(-6., 6.))
    start = [at[0] - dy / distance * lateral, at[1] + dx / distance * lateral, at[2]]
    target = [start[0] + dx * math.cos(yaw) - dy * math.sin(yaw),
              start[1] + dx * math.sin(yaw) + dy * math.cos(yaw), start[2] + dz]
    return {**scenario, 'at': start, 'to': target,
            'startJitter': {'seed': seed, 'lateralUnits': lateral, 'yawDegrees': math.degrees(yaw)}}


def play_stage(page, stage):
    turns = stage.get('steps', 1)
    mouse = stage.get('mouseX', 0)
    duration = stage['seconds']
    for index in range(turns):
        if mouse:
            # Route ordinary pointer movement through the viewer's public controls.
            delta = round(mouse * (index+1) / turns) - round(mouse * index / turns)
            page.evaluate(MOVE_POINTER, delta)
        page.wait_for_timeout(round(duration * 1000 / turns))


def play_scenario(page, scenario, capture_started, on_stage=None):
    stages = []
    held = set()
    try:
        for stage in scenario['stages']:
            begin = page.evaluate('performance.now()') - capture_started
            before = read_share(page.url)
            keys = set(stage.get('keys', []))
            for key in sorted(held - keys):
                page.keyboard.up(key)
                held.remove(key)
            for key in sorted(keys - held):
                page.keyboard.down(key)
                held.add(key)
            play_stage(page, stage)
            end = page.evaluate('performance.now()') - capture_started
            stages.append(dict(stage=stage, beginMs=begin, endMs=end, before=before, after=read_share(page.url)))
            if on_stage is not None:
                on_stage(stages)
    finally:
        if not page.is_closed():
            for key in sorted(held):
                page.keyboard.up(key)
    return stages


def record(scenario, output):
    from playwright.sync_api import sync_playwright

    total = validate_scenario(scenario)
    params = {field: ','.join(str(value) for value in scenario[field]) for field in ('at', 'to')}
    params['m'] = 'f'
    source_url = f'{WORLD}?{urlencode(params, safe=",")}'
    output.mkdir(parents=True, exist_ok=False)
    (output / 'scenario.json').write_text(json.dumps(scenario, indent=2), encoding='utf-8')
    world_errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
        page.on('response', lambda response: world_errors.append([response.url, response.status])
                if '/game/world/' in response.url and response.status >= 400 else None)
        page.on('requestfailed', lambda request: world_errors.append([request.url, request.failure])
                if '/game/world/' in request.url else None)
        page.goto(source_url, wait_until='domcontentloaded', timeout=45000)
        page.wait_for_function(f'() => ({DETAIL_STATE})().ready', timeout=90000)
        initial_detail = page.evaluate(DETAIL_STATE)
        resume = page.get_by_role('button', name='Продолжить', exact=True)
        if resume.is_visible():
            resume.click()
        canvas = page.locator('canvas').first
        if not page.evaluate('!!document.pointerLockElement'):
            canvas.click()
        if not page.evaluate('!!document.pointerLockElement'):
            raise RuntimeError('Flight camera did not acquire pointer lock')
        # In active flight F7 cycles through HUD variants. The pixels and camera
        # both come from the normal viewer; the share coordinates are rounded.
        for _ in range(3):
            page.keyboard.press('F7')
        wheel_steps = scenario.get('wheelSteps', 0)
        if type(wheel_steps) is not int or not 0 <= wheel_steps <= 12:
            raise ValueError('wheelSteps must be between 0 and 12')
        for _ in range(wheel_steps):
            page.mouse.wheel(0, 300)
            page.wait_for_timeout(60)
        page.wait_for_timeout(3000)
        if not page.evaluate('!!document.pointerLockElement'):
            raise RuntimeError('Flight camera lost pointer lock before recording')
        start_url = page.url
        page.evaluate(CAPTURE_JS, dict(selector='canvas', seconds=total+3, fps=24, width=960, height=540))
        for _ in range(60):
            if page.evaluate('sphereWorldCapture.ready'):
                break
            for delta in (1, -1):
                page.evaluate(MOVE_POINTER, delta)
                page.wait_for_timeout(48)
        else:
            status = page.evaluate('sphereWorldCapture.status()')
            (output / 'startup-error.json').write_text(json.dumps(status, indent=2), encoding='utf-8')
            raise RuntimeError('World capture did not reach steady frame delivery')
        page.evaluate('sphereWorldCapture.start()')
        page.wait_for_function('sphereWorldCapture.startedAt !== undefined', timeout=6000)
        capture_started = page.evaluate('sphereWorldCapture.startedAt')
        def save_stages(stages):
            (output / 'stage-progress.json').write_text(json.dumps(stages, indent=2), encoding='utf-8')

        stages = play_scenario(page, scenario, capture_started, on_stage=save_stages)
        result = page.evaluate('async () => {sphereWorldCapture.stop(); return await sphereWorldCapture.promise;}')
        video = base64.b64decode(result.pop('video'), validate=True)
        final_detail = page.evaluate(DETAIL_STATE)
        last_url = page.url
        browser.close()
    if sum(frame['bytes'] for frame in result['frames']) != len(video):
        raise ValueError('Video packet lengths do not match')
    (output / 'video.h264').write_bytes(video)
    result.update(schema='sphere-public-browser-world-capture-v1', scope='samp-directory-solo-world',
                  initialDetail=initial_detail, finalDetail=final_detail, sourceUrl=source_url,
                  startUrl=start_url, lastUrl=last_url, stages=stages, scenario=scenario,
                  worldErrors=world_errors, videoSha256=hashlib.sha256(video).hexdigest(),
                  positionEvidence='Viewer share coordinates, rounded; not exact camera ground truth')
    (output / 'capture.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(dict(frames=len(result['frames']), duration=result['frames'][-1]['timestampUs']/1e6,
                          start=start_url, end=last_url, stages=stages, worldErrors=world_errors)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--seed', type=int, help='randomize start within ±2 map units and ±6° of yaw')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT.parents[2] / '.local-pilot'):
        parser.error('Output must stay inside the local pilot directory')
    scenario = json.loads(args.scenario.read_bytes())
    validate_scenario(scenario)
    if args.seed is not None:
        scenario = shifted_scenario(scenario, args.seed)
    try:
        record(scenario, output)
    except Exception as error:
        if output.is_dir() and not (output / 'capture.json').exists():
            (output / 'capture-error.json').write_text(json.dumps(
                {'error': type(error).__name__, 'message': str(error), 'traceback': traceback.format_exc()},
                indent=2), encoding='utf-8')
        raise
