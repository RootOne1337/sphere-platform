"""Pin only lighting in an isolated browser renderer; never expose pose to navigation."""

import hashlib
import math
import re

CLIENT_NAME = '1159.addb215db3e90bbb.js'
CLIENT_SHA256 = 'a3a47661e4212c67efe03ae6d2a79bd96ffa29db20cd4370ce8a2e2afe871241'
READ_CONDITIONS = """() => {
  const state = window.__world.state(0);
  return {minute: window.sphereLabConditions.minute, weather: state.weather,
          headlights: state.car?.lights ?? null};
}"""


def validate_conditions(value):
    if (not isinstance(value, dict) or set(value) != {'hour', 'weatherId', 'headlights'}
            or type(value['hour']) not in (int, float) or not math.isfinite(value['hour'])
            or not 0 <= value['hour'] < 24 or value['weatherId'] not in (0, 9)
            or type(value['weatherId']) is not int or type(value['headlights']) is not bool):
        raise ValueError('Use an hour in [0,24), weatherId 0 or 9, and boolean headlights')
    return dict(minute=math.floor(value['hour'] * 60), weather=value['weatherId'])


def patch_client(source):
    # The renderer keeps its native timecycle, fog, materials, shadows and vehicle physics.
    # Only its two environment getters and a read-only light diagnostic are replaced.
    patterns = (
        (r'dayNow:\(\)=>null!==[\w$]+\?[\w$]+:\(null===[\w$]+\?Date\.now\(\):[\w$]+\(\)\)\+[\w$]+,',
         'dayNow:()=>globalThis.sphereLabConditions.minute*1000,'),
        (r'weatherSet:\(\)=>[\w$]+,ran\(', 'weatherSet:()=>globalThis.sphereLabConditions.weather,ran('),
        (r'car:([\w$]+)\?\{id:null!=\(([\w$]+)=([\w$]+)\.id\)', None),
    )
    lights = re.search(r'lights:\(\)=>[\w$]+&&([\w$]+)\.setLights\(!\1\.lights\)', source)
    if lights is None:
        raise ValueError('Renderer light control changed')
    for pattern, replacement in patterns:
        if len(re.findall(pattern, source)) != 1:
            raise ValueError('Renderer environment getters changed')
        if replacement is None:
            replacement = lambda m: f'car:{m[1]}?{{lights:{lights[1]}.lights,id:null!=({m[2]}={m[3]}.id)'
        source = re.sub(pattern, replacement, source)
    return source


def install(page, source_path, value):
    desired = validate_conditions(value)
    if source_path.stat().st_size > 4 * 1024**2:
        raise ValueError('Renderer source exceeds its size limit')
    raw = source_path.read_bytes()
    if len(raw) > 4 * 1024**2 or hashlib.sha256(raw).hexdigest() != CLIENT_SHA256:
        raise ValueError('Renderer source differs from the inspected version')
    text = raw.decode('utf-8')
    modified = patch_client(text).encode('utf-8')
    delivered = []

    def route(request):
        request.fulfill(status=200, content_type='application/javascript; charset=utf-8', body=modified)
        delivered.append(request.request.url)

    page.route(f'**/_next/static/chunks/{CLIENT_NAME}', route)
    import json
    page.add_init_script('globalThis.sphereLabConditions=Object.seal(' + json.dumps(desired) + ');')
    return dict(policy='isolated-renderer-native-timecycle-v1', requested=value,
                client=CLIENT_NAME, originalSha256=hashlib.sha256(raw).hexdigest(),
                patchedSha256=hashlib.sha256(modified).hexdigest(), delivered=delivered,
                modified='day/weather getters and read-only headlight diagnostic only',
                cameraGeometryModified=False, physicsModified=False)


def read(page):
    return page.evaluate(READ_CONDITIONS)


def verify(actual, desired, *, vehicle):
    normalized = validate_conditions(desired)
    weather = actual['weather']
    if (actual['minute'] != normalized['minute'] or weather['set'] != normalized['weather']
            or weather['to'] != normalized['weather'] or weather['shift'] != 1
            or vehicle and actual['headlights'] is not desired['headlights']):
        raise ValueError(f'Renderer conditions did not settle to the requested values: {actual}')


def settle(page, receipt, *, vehicle):
    if len(receipt['delivered']) != 1:
        raise ValueError('Pinned renderer was not delivered exactly once')
    # Native weather blends for four seconds and nightfall can enable lights.
    # Apply the manual light toggle after that transition, not before it.
    page.wait_for_timeout(4500)
    if vehicle:
        current = read(page)['headlights']
        if type(current) is not bool:
            raise ValueError('Headlight state is unavailable')
        if current != receipt['requested']['headlights']:
            page.keyboard.press('l')
    page.wait_for_timeout(500)
    actual = read(page)
    verify(actual, receipt['requested'], vehicle=vehicle)
    return actual
