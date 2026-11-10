"""Pin only lighting in an isolated browser renderer; never expose pose to navigation."""

import hashlib
import math
import re

INSPECTED_CLIENTS = {
    'a3a47661e4212c67efe03ae6d2a79bd96ffa29db20cd4370ce8a2e2afe871241': '1159.addb215db3e90bbb.js',
    '90f59148876653f2b4a58d81def940fc5d26f203092088135a589598bf6837d2': '7812.aad4caa9bf7d272d.js',
    'ea70e976fec6429914ee3f2442cec3e2a2cf7ebe1cbcd5eaa7a87d6f4e70d7ae': '1286.1196a301f33654d8.js',
    '8c01f2423ffc96fb9ef1c94d3883d277b335bd68b53cad3f2533f31124d9d7d9': '4275.b433a1c50dc08118.js',
    'ab77632364d369a7c8d73e5de2c0e6a3602bb7039d31bd0443cd09bdfe1bd37a': '4880.04aae2e3abae391f.js',
    'e895186a966c528a0c6ee2d62e8e8906267f1a09cdfa50bd68249c8af94eb159': '8621.4c4746d6cd23d538.js',
    'afae06183d9fe8fd66e3698b15c2b2b48e785f39a3d62e1c8c021c8180be54b4': '4858.86faa776867e1362.js',
    '5a8a7fa71560badc0d9353e88deaa164323544d47a5d4c20e6a92d04c1c78c36': '9737.c81ad6ccfd85b371.js',
}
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

    def expose_lights(match):
        return f'car:{match[1]}?{{lights:{lights[1]}.lights,id:null!=({match[2]}={match[3]}.id)'

    for pattern, replacement in patterns:
        if len(re.findall(pattern, source)) != 1:
            raise ValueError('Renderer environment getters changed')
        source = re.sub(pattern, expose_lights if replacement is None else replacement, source)
    return source


def install(page, source_path, value):
    desired = validate_conditions(value)
    if source_path.stat().st_size > 4 * 1024**2:
        raise ValueError('Renderer source exceeds its size limit')
    raw = source_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    client = INSPECTED_CLIENTS.get(digest)
    if len(raw) > 4 * 1024**2 or client is None:
        raise ValueError('Renderer source differs from the inspected version')
    text = raw.decode('utf-8')
    modified = patch_client(text).encode('utf-8')
    delivered = []

    def route(request):
        request.fulfill(status=200, content_type='application/javascript; charset=utf-8', body=modified)
        delivered.append(request.request.url)

    page.route(f'https://samp.directory/_next/static/chunks/{client}', route)
    import json
    page.add_init_script('globalThis.sphereLabConditions=Object.seal(' + json.dumps(desired) + ');')
    return dict(policy='isolated-renderer-native-timecycle-v1', requested=value,
                client=client, originalSha256=digest,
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
        raise ValueError(f'Expected one delivery of the pinned renderer, observed {len(receipt["delivered"])}')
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
