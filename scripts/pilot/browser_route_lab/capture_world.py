"""Record a continuous public solo-map passage with browser inputs and frame timestamps."""

import argparse
import base64
import hashlib
import json
import math
import random
import re
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from scripts.pilot.browser_route_lab import conditions
from scripts.pilot.browser_route_lab.limits import (
    CAPTURE_FPS,
    MAX_CAPTURE_FRAMES,
    MAX_LAB_SECONDS,
    MAX_VIDEO_BYTES,
)

ROOT = Path(__file__).resolve().parent
WORLD = 'https://samp.directory/ru/tools/world'
FAGGIO_VIEW = 'faggio-first-person'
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
VIRTUAL_POINTER_LOCK = r"""(() => {
  // The renderer needs the lock state and relative DOM events. It never needs the host cursor.
  let target = null;
  const change = (element) => {
    if (target === element) return;
    target = element;
    queueMicrotask(() => document.dispatchEvent(new Event('pointerlockchange', {bubbles:true})));
  };
  Object.defineProperties(Element.prototype, {
    requestPointerLock: {writable:false, configurable:false, value: async function() {
      if (!(this instanceof HTMLCanvasElement) || this.ownerDocument !== document || !this.isConnected) {
        queueMicrotask(() => document.dispatchEvent(new Event('pointerlockerror', {bubbles:true})));
        throw new DOMException('Only the attached lab canvas can own the virtual lock', 'NotSupportedError');
      }
      change(this);
    }},
  });
  Object.defineProperties(Document.prototype, {
    exitPointerLock: {writable:false, configurable:false, value: function() {
      if (this === document) change(null);
    }},
    pointerLockElement: {configurable:false, get: function() {
      return this === document && target?.isConnected ? target : null;
    }},
  });
  Object.defineProperty(globalThis, 'sphereLabPointerMode', {value:'virtual'});
})();"""


def install_virtual_pointer_lock(page):
    page.add_init_script(VIRTUAL_POINTER_LOCK)


def require_virtual_pointer_lock(page):
    if not page.evaluate("globalThis.sphereLabPointerMode === 'virtual'"):
        raise RuntimeError('Browser lab input is unavailable without virtual pointer lock')


def read_share(url):
    fields = parse_qs(urlsplit(url).query)
    if 'at' not in fields or 'to' not in fields:
        return None
    return {field: [float(value) for value in fields[field][0].split(',')] for field in ('at', 'to')}


def validate_scenario(scenario):
    if 'conditions' in scenario:
        conditions.validate_conditions(scenario['conditions'])
    view = scenario.get('view', 'flight')
    if view not in ('flight', FAGGIO_VIEW):
        raise ValueError('Unknown browser camera mode')
    if view == FAGGIO_VIEW and (scenario.get('wheelSteps', 0) or any(
            stage.get('mouseX', 0) or set(stage.get('keys', [])) - {'KeyW', 'KeyA', 'KeyS', 'KeyD', 'Space'}
            for stage in scenario['stages'])):
        raise ValueError('Faggio uses driving keys and a fixed first-person camera')
    if not 3 <= len(scenario['stages']) <= 96:
        raise ValueError('Use 3–96 bounded stages')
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
    if not 5 <= total <= MAX_LAB_SECONDS:
        raise ValueError(f'Stage durations must sum to 5–{MAX_LAB_SECONDS} seconds')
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


def enter_faggio(page, canvas, resume):
    require_virtual_pointer_lock(page)
    # Release captured mouse input before interacting with controls outside the canvas.
    page.evaluate('document.exitPointerLock()')
    page.wait_for_function('!document.pointerLockElement')
    transport = page.get_by_role('button', name='Мой транспорт', exact=True)
    if not transport.is_visible():
        page.get_by_role('button', name=re.compile('^Меню')).click(timeout=8000)
    transport.click(timeout=8000)
    page.get_by_role('button', name='Поехать', exact=True).filter(visible=True).first.click(timeout=8000)
    page.wait_for_function("new URL(location.href).searchParams.get('m') === 'w'")
    page.wait_for_timeout(3000)
    if resume.is_visible():
        resume.click()
    if not page.evaluate('!!document.pointerLockElement'):
        canvas.click()
    page.keyboard.down('d')
    try:
        page.wait_for_timeout(570)
    finally:
        page.keyboard.up('d')
    page.wait_for_timeout(350)
    page.keyboard.press('f')
    page.wait_for_function("""() => {
      const state = window.__world?.state(0);
      return state?.mode === 'drive' && state.car != null;
    }""", timeout=8000)
    for _ in range(2):
        page.keyboard.press('v')
        page.wait_for_timeout(500)
    # K hides viewer hints and F7 cycles its HUD overlays.
    page.keyboard.press('k')
    for _ in range(3):
        page.keyboard.press('F7')


def record(scenario, output, *, renderer=None, full_canvas=False, fit_canvas=False, renderer_fallback=()):
    from playwright.sync_api import sync_playwright

    total = validate_scenario(scenario)
    if full_canvas and fit_canvas:
        raise ValueError('Choose native or fitted full-frame capture')
    params = {field: ','.join(str(value) for value in scenario[field]) for field in ('at', 'to')}
    params['m'] = 'f'
    faggio = scenario.get('view') == FAGGIO_VIEW
    if faggio:
        params['car'] = '462.52.39.0.'
    if 'conditions' in scenario:
        if renderer is None:
            raise ValueError('Fixed lighting requires the inspected local renderer source')
        params['probe'] = '1'
    source_url = f'{WORLD}?{urlencode(params, safe=",")}'
    output.mkdir(parents=True, exist_ok=False)
    partial_video = output / 'video.h264.part'
    video_sha = hashlib.sha256()
    (output / 'scenario.json').write_text(json.dumps(scenario, indent=2), encoding='utf-8')
    world_errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
        install_virtual_pointer_lock(page)
        scene_receipt = (conditions.install(page, renderer, scenario['conditions'], fallback=renderer_fallback)
                         if 'conditions' in scenario else None)
        page.on('response', lambda response: world_errors.append([response.url, response.status])
                if '/game/world/' in response.url and response.status >= 400 else None)
        page.on('requestfailed', lambda request: world_errors.append([request.url, request.failure])
                if '/game/world/' in request.url else None)
        page.goto(source_url, wait_until='domcontentloaded', timeout=45000)
        page.wait_for_function(f'() => ({DETAIL_STATE})().ready', timeout=90000)
        require_virtual_pointer_lock(page)
        initial_detail = page.evaluate(DETAIL_STATE)
        resume = page.get_by_role('button', name='Продолжить', exact=True)
        if resume.is_visible():
            resume.click()
        canvas = page.locator('canvas').first
        if faggio:
            try:
                enter_faggio(page, canvas, resume)
            except Exception:
                page.screenshot(path=str(output / 'mount-error.png'), timeout=5000)
                raise
        else:
            if not page.evaluate('!!document.pointerLockElement'):
                canvas.click()
            for _ in range(3):
                page.keyboard.press('F7')
            wheel_steps = scenario.get('wheelSteps', 0)
            if type(wheel_steps) is not int or not 0 <= wheel_steps <= 12:
                raise ValueError('wheelSteps must be between 0 and 12')
            for _ in range(wheel_steps):
                page.mouse.wheel(0, 300)
                page.wait_for_timeout(60)
        page.wait_for_timeout(3000)
        if scene_receipt is not None:
            scene_receipt['actualStart'] = conditions.settle(page, scene_receipt, vehicle=faggio)
        if not page.evaluate('!!document.pointerLockElement'):
            raise RuntimeError('World camera lost pointer lock before recording')
        start_url = page.url
        grace = min(15, 3 + len(scenario['stages']) / 4)
        page.evaluate(CAPTURE_JS, dict(selector='canvas', seconds=total+grace, fps=CAPTURE_FPS,
                                       width=960, height=540, maxBytes=MAX_VIDEO_BYTES, fullCanvas=full_canvas,
                                       fitCanvas=fit_canvas))
        for _ in range(60):
            if page.evaluate('sphereWorldCapture.ready'):
                break
            if faggio:
                page.wait_for_timeout(96)
            else:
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
        with partial_video.open('xb') as video:
            def drain_video():
                batch = base64.b64decode(page.evaluate('sphereWorldCapture.takeVideo()'), validate=True)
                if video.tell() + len(batch) > MAX_VIDEO_BYTES:
                    raise ValueError('World capture exceeded its video budget')
                video.write(batch)
                video_sha.update(batch)

            def save_stages(stages):
                drain_video()
                (output / 'stage-progress.json').write_text(json.dumps(stages, indent=2), encoding='utf-8')

            try:
                stages = play_scenario(page, scenario, capture_started, on_stage=save_stages)
                result = page.evaluate('async () => {sphereWorldCapture.stop(); return await sphereWorldCapture.promise;}')
                drain_video()
            except Exception as error:
                failure = dict(schema='sphere-public-browser-world-interrupted-v1',
                               error=type(error).__name__, message=str(error), complete=False,
                               sourceUrl=source_url, conditions=scene_receipt)
                try:
                    failure['capture'] = page.evaluate(
                        'async () => {sphereWorldCapture.stop(); return await sphereWorldCapture.promise;}')
                except Exception as stop_error:
                    failure['stopError'] = str(stop_error)
                try:
                    drain_video()
                    video.flush()
                except Exception as flush_error:
                    failure['flushError'] = str(flush_error)
                failure.update(videoBytes=video.tell(), videoSha256=video_sha.hexdigest(),
                               partialVideo=partial_video.name)
                try:
                    page.screenshot(path=str(output / 'capture-interrupted.png'), timeout=5000)
                except Exception as screenshot_error:
                    failure['screenshotError'] = str(screenshot_error)
                try:
                    (output / 'capture-interrupted.json').write_text(
                        json.dumps(failure, indent=2), encoding='utf-8')
                except OSError as report_error:
                    error.add_note(f'Interrupted-capture report could not be saved: {report_error}')
                raise
        final_detail = page.evaluate(DETAIL_STATE)
        if scene_receipt is not None:
            scene_receipt['actualEnd'] = conditions.read(page)
            conditions.verify(scene_receipt['actualEnd'], scenario['conditions'], vehicle=faggio)
        last_url = page.url
        if faggio:
            page.screenshot(path=str(output / 'finish-browser.png'))
        browser.close()
    if (len(result['frames']) > MAX_CAPTURE_FRAMES
            or sum(frame['bytes'] for frame in result['frames']) != partial_video.stat().st_size):
        raise ValueError('Video packet lengths do not match')
    if result['frames'][-1]['observedMs'] < stages[-1]['endMs'] - 250:
        raise ValueError('World recording ended before the last stage')
    partial_video.rename(output / 'video.h264')
    result.update(schema='sphere-public-browser-world-capture-v1', scope='samp-directory-solo-world',
                  initialDetail=initial_detail, finalDetail=final_detail, sourceUrl=source_url,
                  view=FAGGIO_VIEW if faggio else 'flight', vehicleModel=462 if faggio else None,
                  conditions=scene_receipt,
                  startUrl=start_url, lastUrl=last_url, stages=stages, scenario=scenario,
                  worldErrors=world_errors, videoSha256=video_sha.hexdigest(),
                  positionEvidence='Viewer share coordinates, rounded; not exact camera ground truth')
    (output / 'capture.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(dict(frames=len(result['frames']), duration=result['frames'][-1]['timestampUs']/1e6,
                          start=start_url, end=last_url, stages=stages, worldErrors=world_errors)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--seed', type=int, help='randomize start within ±2 map units and ±6° of yaw')
    parser.add_argument('--renderer', type=Path, help='inspected local renderer JS for fixed lighting scenarios')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT.parents[2] / '.local-pilot'):
        parser.error('Output must stay inside the local pilot directory')
    scenario = json.loads(args.scenario.read_bytes())
    validate_scenario(scenario)
    if args.seed is not None:
        scenario = shifted_scenario(scenario, args.seed)
    try:
        record(scenario, output, renderer=args.renderer)
    except Exception as error:
        if output.is_dir() and not (output / 'capture.json').exists():
            (output / 'capture-error.json').write_text(json.dumps(
                {'error': type(error).__name__, 'message': str(error), 'traceback': traceback.format_exc()},
                indent=2), encoding='utf-8')
        raise
