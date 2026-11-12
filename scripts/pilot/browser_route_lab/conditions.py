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
    '0922c4c26d77b0c8076b2dfb0ec7ca46b56fdab8c1e33ebb5d87877af0387a41': '3370.ab1c6b1dbe2802ae.js',
    '625f9654a78c78c0cee66e1fac2e1f53bc6702dac7cb3bbae195109748cef31a': '3317.e2814b5ce71361e9.js',
    '7fa5c3c8615e894662e21e6f55a64616e070931bd4ed2556f0a0af39deb75be0': '2989.6de03664fa990c16.js',
    'a3042cf3179de3637d69ed9e0a2e6710deb89a60ac8768831fd6bd6d05bb66bc': '2518.11d0ce2be7ccfdd2.js',
    '14af71d7dedd8ea375449272ead752cd23be361efd4c29d0550b404d0b4e39c3': '2995.22112f6572bd655e.js',
    'fa1611e725c8a96e70593147969fef240b343621e5a84f02d37c51fd6f3e73e7': '7923.2a341bebe3a72601.js',
}
CAMERA_RENDER_CALLS = (
    ('ef.draw', 'Y.render(e$,tA)', 'tA'),
    ('ew.draw', 'Y.render(eX,tT)', 'tT'),
    ('eI.draw', 'Q.render(e9,tB)', 'tB'),
)
WEATHER_PRESETS = frozenset((0, 1, 3, 4, 8, 9, 16, 19))
READ_CONDITIONS = """() => {
  const state = window.__world.state(0);
  return {minute: window.sphereLabConditions.minute, weather: state.weather,
          headlights: state.car?.lights ?? null};
}"""


def validate_conditions(value):
    if (not isinstance(value, dict) or set(value) != {'hour', 'weatherId', 'headlights'}
            or type(value['hour']) not in (int, float) or not math.isfinite(value['hour'])
            or not 0 <= value['hour'] < 24 or type(value['weatherId']) is not int
            or value['weatherId'] not in WEATHER_PRESETS or type(value['headlights']) is not bool):
        allowed = ', '.join(map(str, sorted(WEATHER_PRESETS)))
        raise ValueError(f'Use an hour in [0,24), weatherId from {allowed}, and boolean headlights')
    return dict(minute=math.floor(value['hour'] * 60), weather=value['weatherId'])


def patch_client(source, *, camera_diagnostic=False):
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
    if camera_diagnostic:
        hooks = [(gate, call, camera) for gate, call, camera in CAMERA_RENDER_CALLS
                 for _ in range(source.count(f'{gate}&&{call}'))]
        if len(hooks) != 1:
            raise ValueError('Renderer camera diagnostic hook changed')
        gate, call, camera = hooks[0]
        renderer = call.split('.', 1)[0]
        source = source.replace(f'{gate}&&{call}', f"""{gate}&&({call},globalThis.sphereLabRenderCamera={{
          renderAtMs:performance.now(), position:{camera}.position.toArray(),
          quaternion:{camera}.quaternion.toArray(), fov:{camera}.fov, aspect:{camera}.aspect,
          projection:[0,5,8,9].map(i=>{camera}.projectionMatrix.elements[i])}},
          globalThis.sphereLabCaptureRender?.({renderer}.domElement,globalThis.sphereLabRenderCamera))""")
    return source


def inspected_client(source_path, *, camera_diagnostic=False):
    if source_path.stat().st_size > 4 * 1024**2:
        raise ValueError('Renderer source exceeds its size limit')
    raw = source_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    client = INSPECTED_CLIENTS.get(digest)
    if len(raw) > 4 * 1024**2 or client is None:
        raise ValueError('Renderer source differs from the inspected version')
    modified = patch_client(raw.decode('utf-8'), camera_diagnostic=camera_diagnostic).encode('utf-8')
    return (dict(client=client, originalSha256=digest,
                 patchedSha256=hashlib.sha256(modified).hexdigest()), modified)


def install(page, source_path, value, *, fallback=(), camera_diagnostic=False):
    import json

    desired = validate_conditions(value)
    clients = {}
    for path in (source_path, *fallback):
        identity, modified = inspected_client(path, camera_diagnostic=camera_diagnostic)
        url = f'https://samp.directory/_next/static/chunks/{identity["client"]}'
        if url in clients:
            raise ValueError('Duplicate inspected renderer')
        clients[url] = (identity, modified)
    diagnostic = 'headlight and render camera diagnostics' if camera_diagnostic else 'headlight diagnostic only'
    receipt = dict(policy='isolated-renderer-native-timecycle-v1', requested=value,
                   delivered=[], registeredClients=[identity['client'] for identity, _ in clients.values()],
                   modified=f'day/weather getters and read-only {diagnostic}',
                   cameraGeometryModified=False, physicsModified=False)
    if camera_diagnostic:
        receipt['renderCameraBinding'] = 'same-render-canvas-snapshot'
    receipt.update(next(iter(clients.values()))[0])

    def route(request):
        identity, modified = clients[request.request.url]
        request.fulfill(status=200, content_type='application/javascript; charset=utf-8', body=modified)
        receipt.update(identity)
        receipt['delivered'].append(request.request.url)

    for url in clients:
        page.route(url, route)
    page.add_init_script('globalThis.sphereLabConditions=Object.seal(' + json.dumps(desired) + ');')
    return receipt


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
