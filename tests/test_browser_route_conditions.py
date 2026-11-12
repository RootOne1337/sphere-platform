import hashlib
from types import SimpleNamespace

import pytest

from scripts.pilot.browser_route_lab.conditions import patch_client, validate_conditions, verify

SOURCE = ('siteNow:()=>Date.now(),dayNow:()=>null!==tv?tv:(null===ti?Date.now():tj())+tg,'
          'weatherSet:()=>ty,ran(e){},lights:()=>ln&&se.setLights(!se.lights),'
          'car:la?{id:null!=(ej=s1.id)?ej:null,heading:xI(se.car.quaternion)}:null')


def test_native_environment_patch_does_not_modify_pose_or_clock():
    source = SOURCE
    patched = patch_client(source)
    assert 'siteNow:()=>Date.now()' in patched
    assert 'dayNow:()=>globalThis.sphereLabConditions.minute*1000' in patched
    assert 'weatherSet:()=>globalThis.sphereLabConditions.weather' in patched
    assert 'lights:()=>ln&&se.setLights(!se.lights)' in patched
    assert 'car:la?{lights:se.lights,id:' in patched
    assert 'heading:xI(se.car.quaternion)' in patched
    with pytest.raises(ValueError, match='changed'):
        patch_client(source.replace('weatherSet', 'weatherRead'))
    with pytest.raises(ValueError, match='changed'):
        patch_client(source + source)


@pytest.mark.parametrize(('draw', 'call', 'camera'), [
    ('ef.draw', 'Y.render(e$,tA)', 'tA'),
    ('ew.draw', 'Y.render(eX,tT)', 'tT'),
    ('eI.draw', 'Q.render(e9,tB)', 'tB'),
])
def test_camera_diagnostic_requires_one_render_and_only_reads_camera(draw, call, camera):
    render = f'{draw}&&{call}'
    source = SOURCE + ',' + render
    assert patch_client(source).endswith(render)
    patched = patch_client(source, camera_diagnostic=True)
    assert f'{draw}&&({call},globalThis.sphereLabRenderCamera=' in patched
    assert f'{camera}.position.toArray()' in patched
    assert f'{camera}.projectionMatrix.elements[i]' in patched
    assert f'sphereLabCaptureRender?.({call.split(".")[0]}.domElement,' in patched
    with pytest.raises(ValueError, match='camera diagnostic hook changed'):
        patch_client(SOURCE, camera_diagnostic=True)
    with pytest.raises(ValueError, match='camera diagnostic hook changed'):
        patch_client(source + ',' + render, camera_diagnostic=True)


def test_camera_diagnostic_rejects_two_inspected_signatures():
    with pytest.raises(ValueError, match='camera diagnostic hook changed'):
        patch_client(SOURCE + ',ef.draw&&Y.render(e$,tA),ew.draw&&Y.render(eX,tT)', camera_diagnostic=True)


def test_renderer_fallback_records_the_served_pin_and_rejects_multiple_deliveries(tmp_path, monkeypatch):
    from scripts.pilot.browser_route_lab import conditions

    primary, alternate = tmp_path / 'primary.js', tmp_path / 'alternate.js'
    primary.write_bytes(SOURCE.encode())
    alternate.write_bytes((SOURCE + '\n').encode())
    pins = {hashlib.sha256(path.read_bytes()).hexdigest(): path.name for path in (primary, alternate)}
    monkeypatch.setattr(conditions, 'INSPECTED_CLIENTS', pins)
    routes = {}
    delivered = []
    page = SimpleNamespace(route=routes.__setitem__, add_init_script=lambda _: None)
    desired = dict(hour=12, weatherId=0, headlights=False)
    receipt = conditions.install(page, primary, desired, fallback=(alternate,))
    for expected in (alternate, primary):
        url = f'https://samp.directory/_next/static/chunks/{expected.name}'
        routes[url](SimpleNamespace(request=SimpleNamespace(url=url), fulfill=lambda **kw: delivered.append(kw)))
        assert receipt['client'] == expected.name
        assert receipt['originalSha256'] == hashlib.sha256(expected.read_bytes()).hexdigest()
        assert receipt['patchedSha256'] == hashlib.sha256(delivered[-1]['body']).hexdigest()
    with pytest.raises(ValueError, match='observed 2'):
        conditions.settle(page, receipt, vehicle=True)
    alternate.write_bytes(b'changed')
    with pytest.raises(ValueError, match='differs from the inspected version'):
        conditions.install(page, primary, desired, fallback=(alternate,))


def test_environment_requires_verified_fog_and_headlight_state():
    desired = dict(hour=23, weatherId=9, headlights=False)
    actual = dict(minute=1380, weather=dict(set=9, to=9, shift=1), headlights=False)
    verify(actual, desired, vehicle=True)
    for changed in (dict(headlights=True), dict(minute=1381),
                    dict(weather=dict(set=9, to=9, shift=.5))):
        with pytest.raises(ValueError, match='did not settle'):
            verify(dict(actual, **changed), desired, vehicle=True)
    for changed in (dict(hour=float('nan')), dict(hour=24), dict(weatherId=True),
                    dict(weatherId=255), dict(headlights=0)):
        with pytest.raises(ValueError):
            validate_conditions(dict(desired, **changed))
    assert validate_conditions(dict(desired, hour=23.999))['minute'] == 1439


@pytest.mark.parametrize('weather', [0, 1, 3, 4, 8, 9, 16, 19])
def test_native_matrix_presets_and_fractional_time(weather):
    desired = dict(hour=20.5, weatherId=weather, headlights=False)
    assert validate_conditions(desired) == dict(minute=1230, weather=weather)
    verify(dict(minute=1230, weather=dict(set=weather, to=weather, shift=1), headlights=False),
           desired, vehicle=True)


def test_manual_headlight_selection_follows_native_nightfall_transition(monkeypatch):
    from scripts.pilot.browser_route_lab import conditions

    state = dict(minute=1380, weather=dict(set=0, to=0, shift=1), headlights=False)
    presses = []

    def wait(milliseconds):
        if milliseconds == 4500:
            state['headlights'] = True  # The native engine enables lights at nightfall.

    def press(key):
        presses.append(key)
        state['headlights'] = not state['headlights']

    monkeypatch.setattr(conditions, 'read', lambda _: state.copy())
    page = SimpleNamespace(wait_for_timeout=wait, keyboard=SimpleNamespace(press=press))
    receipt = dict(delivered=['inspected-renderer'], requested=dict(hour=23, weatherId=0, headlights=False))
    assert conditions.settle(page, receipt, vehicle=True)['headlights'] is False
    assert presses == ['l']


@pytest.mark.parametrize('vehicle', [None, dict(heading=1.5707963267948966, kmh=0)])
def test_reference_teacher_rejects_unmounted_or_reversed_body_before_throttle(tmp_path, vehicle):
    from scripts.pilot.browser_route_lab.teach_faggio import teacher

    events = []
    page = SimpleNamespace(
        url='https://samp.directory/tools/world?at=2826,-1617,12&to=2826,-1677,11',
        evaluate=lambda expression: vehicle if expression == 'window.__world.state(0).car' else 0,
        keyboard=SimpleNamespace(down=lambda key: events.append(key), up=lambda key: None),
    )
    with pytest.raises(ValueError, match='mounted vehicle|body heading'):
        teacher(tmp_path)(page, dict(stages=[dict(seconds=10)] * 3), 0)
    assert not events


def test_teacher_releases_remaining_keys_without_hiding_vehicle_loss(tmp_path):
    from scripts.pilot.browser_route_lab.teach_faggio import teacher

    times = iter([0, 2000, 4000])
    vehicles = iter([dict(heading=-1.5707963267948966, kmh=10), None])
    events = []

    def up(key):
        events.append(('up', key))
        if key == 'd':
            raise RuntimeError('one key release failed')

    page = SimpleNamespace(
        url='https://samp.directory/tools/world?at=2828,-1617,12&to=2828,-1677,11',
        evaluate=lambda expression: next(vehicles) if expression == 'window.__world.state(0).car'
        else next(times),
        wait_for_timeout=lambda _: None,
        keyboard=SimpleNamespace(down=lambda key: events.append(('down', key)), up=up),
    )
    with pytest.raises(ValueError, match='lost its mounted vehicle'):
        teacher(tmp_path)(page, dict(stages=[dict(seconds=10)] * 3), 0)
    assert events == [('down', 'd'), ('down', 'w'), ('up', 'd'), ('up', 'w')]
