"""Mask placement precedes feature extraction and keeps original pixels intact."""
import hashlib
import json
import sys
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize('route_only', [True, False])
def test_isolated_decoder_is_available_to_hud_before_image_indexing_or_sfm(
        tmp_path, monkeypatch, route_only):
    """The GPU venv need not install av: setup owns it in the native tools path."""
    from scripts.pilot import image_route_workspace, reconstruct_route, route_hud_profile

    tools = tmp_path/'tools'
    isolated = tools/'pycolmap-4.2.1'
    isolated.mkdir(parents=True)
    decoder = isolated/'av.py'
    decoder.write_text("ISOLATED_DECODER_FIXTURE = True\n", encoding='utf-8')
    calls = []
    monkeypatch.setattr(sys, 'path', list(sys.path))
    monkeypatch.delitem(sys.modules, 'av', raising=False)
    monkeypatch.setattr(reconstruct_route, 'TOOLS', tools)
    monkeypatch.setattr(reconstruct_route, 'checkpoint', lambda _: None)
    monkeypatch.setattr(reconstruct_route, 'make_observation_checkpoint', lambda _: lambda: calls.append('hud_checkpoint'))
    monkeypatch.setattr(reconstruct_route, 'state', lambda *a, **k: None)
    monkeypatch.setattr(reconstruct_route, 'validate_browser', lambda _: SimpleNamespace(
        frames=[{'relative_ticks_90k': 10*90000}]))
    monkeypatch.setattr(route_hud_profile, '_eligible', lambda _: True)

    def hud(_job, *, checkpoint):
        import av
        assert av.ISOLATED_DECODER_FIXTURE
        assert av.__file__ == str(decoder)
        checkpoint()
        calls.append('hud_decoder')

    monkeypatch.setattr(route_hud_profile, 'prepare_speed_reference', hud)
    monkeypatch.setattr(image_route_workspace, 'run_optional', lambda *a, **k: calls.append('image_index'))
    monkeypatch.setattr(reconstruct_route, '_reconstruct', lambda *a, **k: calls.append('sfm'))
    try:
        reconstruct_route._reconstruct_with_telemetry(tmp_path, 'game', 30000, route_only=route_only)
        assert calls == (['hud_checkpoint', 'hud_decoder', 'sfm'] if route_only
                         else ['hud_checkpoint', 'hud_decoder', 'image_index', 'sfm'])
        reconstruct_route.initialize_reconstruction_tools()
        assert sys.path.count(str(isolated)) == 1
    finally:
        # A private Python-only fixture must not outlive its temporary folder.
        sys.modules.pop('av', None)


def test_sparse_only_seals_before_finishing_without_starting_dense(tmp_path, monkeypatch):
    from scripts.pilot import reconstruct_route, sparse_scene_receipt
    calls = []
    monkeypatch.setattr(sparse_scene_receipt, 'create_sparse_receipt', lambda job: calls.append(('seal', job)))
    monkeypatch.setattr(reconstruct_route, 'train_dense', lambda *args, **kwargs: calls.append(('dense', args)))
    reconstruct_route.finish_sparse(tmp_path, tmp_path, {}, {}, 'none', None, 30000, route_only=True)
    assert calls == [('seal', tmp_path)]
    assert json.loads((tmp_path/'state.json').read_text())['phase'] == 'sparse_complete'

from scripts.pilot.reconstruct_route import (
    brush_dataset,
    masked_inputs,
    preserve_checkpoint,
    validate_splats,
)


def test_separate_masks_preserve_source_and_exclude_avatar(tmp_path):
    image_module = pytest.importorskip('PIL.Image')
    images = tmp_path / 'images'
    images.mkdir()
    source = images / '000.png'
    image_module.new('RGB', (960, 540), (11, 22, 33)).save(source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    assert masked_inputs(tmp_path, 'none') is None
    folder = masked_inputs(tmp_path, 'game')
    with image_module.open(folder / '000.png.png') as mask:
        assert mask.size == (960, 540)
        assert mask.getpixel((20, 20)) == 0
        assert mask.getpixel((480, 400)) == 0
        assert mask.getpixel((300, 300)) == 255
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_hiding_hud_keeps_avatar_exclusion_and_preserves_buildings(tmp_path):
    from PIL import Image
    from scripts.pilot.route_masks import excluded_rectangles
    images=tmp_path/'images';images.mkdir();Image.new('RGB',(960,540),(11,22,33)).save(images/'000.png')
    folder=masked_inputs(tmp_path,'avatar')
    with Image.open(folder/'000.png.png') as mask:
        assert mask.getpixel((480,400))==0
        assert mask.getpixel((20,20))==255
        assert mask.getpixel((300,300))==255
    assert excluded_rectangles('avatar')==((.33,.45,.67,1.),(0.,.975,1.,1.))
    with pytest.raises(ValueError):excluded_rectangles('unsupported')


def ply(path, *, nan=False):
    import struct

    fields = ['x', 'y', 'z', 'opacity', 'scale_0', 'scale_1', 'scale_2',
              'rot_0', 'rot_1', 'rot_2', 'rot_3', 'f_dc_0', 'f_dc_1', 'f_dc_2']
    header = 'ply\nformat binary_little_endian 1.0\nelement vertex 400\n'
    header += ''.join('property float ' + name + '\n' for name in fields) + 'end_header\n'
    values = [1.] * (400 * len(fields))
    if nan:
        values[-1] = float('nan')
    path.write_bytes(header.encode() + struct.pack('<' + 'f' * len(values), *values))


def test_all_exported_floats_are_validated(tmp_path):
    pytest.importorskip('numpy')
    path = tmp_path / 'scene.ply'
    ply(path)
    assert validate_splats(path)['vertices'] == 400
    ply(path, nan=True)
    with pytest.raises(RuntimeError, match='nonfinite'):
        validate_splats(path)
    ply(path)
    path.write_bytes(path.read_bytes()[:-4])
    with pytest.raises(RuntimeError, match='invalid_layout'):
        validate_splats(path)


def test_detail_checkpoints_fit_existing_disk_budget_at_full_splat_capacity():
    from scripts.pilot.reconstruction_quality import export_interval

    # The current degree-2 native PLY uses 38 float32 properties per splat.
    # Include a conservative 64 KiB header for each worst-case checkpoint.
    bytes_per_export = 750000 * 38 * 4 + 65536
    assert (30000 // export_interval(30000)) * bytes_per_export <= 2**31
    assert (30000 // 1000) * bytes_per_export > 2**31


def test_resource_refusal_retains_measurement_and_does_not_modify_input(tmp_path, monkeypatch):
    import json

    from scripts.pilot import reconstruct_route as route

    source = tmp_path / 'original.h264'
    source.write_bytes(b'original capture')
    snapshot = dict(availableRamBytes=2 * 1024**3, measurement='test fixture')
    monkeypatch.setattr(route, 'collect', lambda _: snapshot)
    monkeypatch.setattr(route, 'evaluate', lambda measured: ['ram_headroom_low'])
    with pytest.raises(RuntimeError, match='resource_guard'):
        route.checkpoint(tmp_path)
    receipt = json.loads((tmp_path / 'resource-refusal.json').read_text())
    assert receipt == dict(snapshot=snapshot, findings=['ram_headroom_low'])
    assert source.read_bytes() == b'original capture'


def test_failed_training_preserves_latest_valid_checkpoint_without_complete(tmp_path):
    import json

    pytest.importorskip('numpy')
    (tmp_path / 'dense').mkdir()
    ply(tmp_path / 'dense/scene_1000.ply')
    ply(tmp_path / 'dense/scene_2000.ply', nan=True)
    preserve_checkpoint(tmp_path, 5000)
    checkpoint = json.loads((tmp_path / 'checkpoint.json').read_text())
    assert checkpoint['steps'] == 1000 and checkpoint['partial'] is True
    assert not (tmp_path / 'COMPLETE').exists()


def test_brush_receives_only_one_model_and_only_its_registered_images(tmp_path):
    prepared = tmp_path / 'prepared'
    (prepared / 'images').mkdir(parents=True)
    (prepared / 'sparse/0').mkdir(parents=True)
    (prepared / 'models/1').mkdir(parents=True)
    (prepared / 'masks').mkdir()
    for name in ('cameras.bin', 'images.bin', 'points3D.bin'):
        (prepared / 'sparse/0' / name).write_bytes(b'selected')
        (prepared / 'models/1' / name).write_bytes(b'wrong-component')
    for name in ('00000001.png', '00000002.png'):
        (prepared / 'images' / name).write_bytes(b'RGB')
        (prepared / 'masks' / name).write_bytes(b'mask')
    folder = brush_dataset(tmp_path, prepared, ['00000001.png'])
    assert len(list(folder.rglob('points3D.bin'))) == 1
    assert (folder / 'sparse/0/points3D.bin').read_bytes() == b'selected'
    assert [path.name for path in (folder / 'images').iterdir()] == ['00000001.png']
    assert not (folder / 'models').exists()
