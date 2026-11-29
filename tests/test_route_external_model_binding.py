"""External COLMAP files must remain bound throughout offline export."""

import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest

from motor_worker.landmarks import RouteViewProfile
from motor_worker.protocol import ProtocolError
from scripts.pilot import export_route_localization as exporter


@pytest.fixture
def text_model(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    (model / "cameras.txt").write_text("1 PINHOLE 16 9 10 10 8 4.5\n")
    (model / "images.txt").write_text(
        "1 1 0 0 0 0 0 0 1 00000000.png\n\n"
        "2 1 0 0 0 -1 0 0 1 00000001.png\n\n"
    )
    (model / "points3D.txt").write_text("# no measured points\n")
    return model


@pytest.mark.parametrize("suffix", ["txt", "bin"])
@pytest.mark.parametrize("rigs", [False, True])
def test_bind_complete_legacy_and_rig_models(tmp_path, suffix, rigs):
    names = ["cameras", "images", "points3D"] + (["rigs", "frames"] if rigs else [])
    for name in names:
        (tmp_path / f"{name}.{suffix}").write_bytes(name.encode())
    bindings = exporter._model_bindings(tmp_path)
    assert set(bindings) == {f"{name}.{suffix}" for name in names}
    assert bindings[f"images.{suffix}"] == hashlib.sha256(b"images").hexdigest()


@pytest.mark.parametrize("change", ["missing", "mixed", "partial_rig", "mixed_case"])
def test_reject_invalid_model_layout(text_model, change):
    if change == "missing":
        (text_model / "points3D.txt").unlink()
    elif change == "mixed":
        (text_model / "cameras.bin").write_bytes(b"other model")
    elif change == "partial_rig":
        (text_model / "rigs.txt").write_text("# no frames\n")
    else:
        (text_model / "CAMERAS.BIN").write_bytes(b"other model")
    with pytest.raises(ProtocolError, match="sparse_export_model_layout"):
        exporter._model_bindings(text_model)


@pytest.mark.parametrize("mutate", [None, "edit_model", "remove_model", "add_binary", "remove_index",
                                    "wrong_aspect", "wrong_size", "resize_accepted", "profile_aspect"])
def test_external_text_model_export_binds_bytes_and_detects_mutation(
    text_model, tmp_path, monkeypatch, mutate
):
    cv = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    pytest.importorskip("pycolmap")
    from scripts.pilot import route_landmark_builder

    images = tmp_path / "images"
    images.mkdir()
    if mutate in {"resize_accepted", "profile_aspect"}:
        (text_model / "cameras.txt").write_text("1 PINHOLE 1920 1080 1200 1200 960 540\n")
    rows = []
    for index in range(2):
        name = f"{index:08}.png"
        path = images / name
        shape = (9, 16, 3)
        if index == 0 and mutate == "wrong_aspect":
            shape = (9, 8, 3)
        elif index == 0 and mutate == "wrong_size":
            shape = (18, 32, 3)
        elif mutate in {"resize_accepted", "profile_aspect"}:
            shape = (1080, 1920, 3)
        assert cv.imwrite(str(path), np.zeros(shape, dtype=np.uint8))
        rows.append(dict(image=f"images/{name}", source_index=index,
                         relative_ticks_90k=index * 90000,
                         png_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    provenance = tmp_path / "index.json"
    provenance.write_text(json.dumps(dict(images=rows, source_manifest_sha256="a" * 64)))
    if mutate in {"resize_accepted", "profile_aspect"}:
        profile = RouteViewProfile(str(uuid.uuid4()), 960, 540 if mutate == "resize_accepted" else 600,
                                   (0., 0., 1., 1.), ((0., 0., .1, .1),))
    else:
        profile = SimpleNamespace(width=16, height=9)
    output = tmp_path / "route.json"
    monkeypatch.setattr(exporter, "feature_mask", lambda _: None)
    observed_sizes = []
    def features(frame, _mask):
        observed_sizes.append((frame.width, frame.height))
        return [], []
    monkeypatch.setattr(exporter, "extract_features", features)

    def build(*args, **kwargs):
        if mutate == "edit_model":
            with (text_model / "images.txt").open("a") as stream:
                stream.write("# changed during export\n")
        elif mutate == "remove_model":
            (text_model / "points3D.txt").unlink()
        elif mutate == "add_binary":
            (text_model / "cameras.bin").write_bytes(b"shadow")
        elif mutate == "remove_index":
            provenance.unlink()
        return [], {"accepted": 0}

    monkeypatch.setattr(route_landmark_builder, "build", build)
    monkeypatch.setattr(route_landmark_builder, "select_spatially_diverse",
                        lambda *args, **kwargs: ([], {}))

    written_intrinsics = []

    class FakeRoute:
        def __init__(self, identity, revision, source_sha, pipeline, profile, intrinsics,
                     points, descriptors, trace, seconds, hashes, views, capture, indices):
            self.id, self.source_capture_sha256 = identity, capture
            self.pipeline_sha256 = pipeline
            written_intrinsics.append(intrinsics)

        def save(self, path):
            path.write_text("saved")
            return "receipt-sha"

    monkeypatch.setattr(exporter, "SparseRoute", FakeRoute)
    monkeypatch.setattr(exporter, "pipeline_id", lambda: "b" * 64)
    monkeypatch.setattr(exporter, "map_support", lambda _: {})
    args = (text_model, provenance, images, output)
    kwargs = dict(profile=profile, world_revision=str(uuid.uuid4()), checkpoint_fn=lambda _: None)
    if mutate and mutate != "resize_accepted":
        reason = ("sparse_export_source_geometry" if mutate in {"wrong_aspect", "wrong_size"} else
                  "sparse_export_profile_geometry" if mutate == "profile_aspect" else
                  "sparse_export_source_changed")
        with pytest.raises(ProtocolError, match=reason):
            exporter.export(*args, **kwargs)
        assert not output.exists()
        if mutate == "profile_aspect":
            assert observed_sizes == []
    else:
        receipt = exporter.export(*args, **kwargs)
        assert receipt["source_bindings"]["images.txt"] == hashlib.sha256(
            (text_model / "images.txt").read_bytes()
        ).hexdigest()
        assert set(receipt["source_bindings"]) == {
            "cameras.txt", "images.txt", "points3D.txt", "provenance"
        }
        assert output.read_text() == "saved"
        if mutate == "resize_accepted":
            assert observed_sizes == [(960, 540), (960, 540)]
            assert written_intrinsics == [(600.0, 600.0, 479.5, 269.5)]
