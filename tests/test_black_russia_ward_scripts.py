"""Passive ward exports, sandbox isolation and synthetic BRV1 fixtures."""

import io
import json
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

from scripts.pilot import black_russia_bank as bank
from scripts.pilot import black_russia_mine_scripts as mine
from scripts.pilot import black_russia_ward_scripts as ward
from scripts.pilot.black_russia_scripts import OBSERVER, SANDBOX, SURFACE, render
from scripts.pilot.black_russia_visual import READ

BINDING = {"uid": 10001, "table": 4321, "build": 1643}
COMPONENT = f"{SANDBOX}/{OBSERVER}.Observer"


def test_sandbox_is_test_only_self_targeted_and_does_not_match_legacy_package_filter():
    manifest = Path(ward.__file__).parent / "br_qa" / "AndroidManifest-sandbox.xml"
    root = ET.parse(manifest).getroot()
    key = "{http://schemas.android.com/apk/res/android}"
    assert root.get("package") == SANDBOX == "com.sphereplatform.pilot.brsandbox20261226"
    assert OBSERVER not in SANDBOX and SANDBOX not in OBSERVER
    assert root.get(key + "versionCode") == "10101"
    assert [child.tag for child in root] == [
        "uses-sdk",
        "queries",
        "application",
        "instrumentation",
    ]
    assert root.find("uses-sdk").get(key + "minSdkVersion") == "24"
    assert root.find("queries/package").get(key + "name") == "com.br.top"
    app = root.find("application")
    assert len(app) == 0
    assert app.get(key + "testOnly") == "true"
    assert app.get(key + "allowBackup") == app.get(key + "usesCleartextTraffic") == "false"
    instrument = root.find("instrumentation")
    assert instrument.get(key + "targetPackage") == SANDBOX
    assert instrument.get(key + "name") == OBSERVER + ".Observer"


@pytest.mark.parametrize("build", [1641, 1643])
@pytest.mark.parametrize("screen", ward.SCREENS)
def test_ward_uses_existing_preflight_and_one_fixed_passive_observer(screen, build):
    args = {**BINDING, "build": build, "agent_build": 10309}
    graph = ward.ward_dag(screen, **args)
    assert graph["name"].startswith("Sandbox QA")
    assert graph["timeout_ms"] == 90000 and graph["entry_node"] == "start"
    nodes = graph["nodes"]
    assert len(nodes) == len({node["id"] for node in nodes}) == 18
    assert all(n["retry"] == 0 and n["on_failure"] is None for n in nodes)
    assert [n["on_success"] for n in nodes] == [n["id"] for n in nodes[1:]] + [None]
    actions = [n["action"] for n in nodes]
    assert actions[2]["type"] == "lua" and "versionCode:10309'" in actions[2]["code"]
    assert actions[3]["command"] == f"pm list packages --show-versioncode {SANDBOX}"
    assert actions[4]["check"] == "variable_equals"
    assert actions[4]["params"] == {
        "key": "observer_package_value",
        "value": f"package:{SANDBOX} versionCode:10101",
    }
    assert actions[-4]["selector"] == SURFACE and actions[-4]["fail_if_not_found"] is True
    assert actions[-3] == {
        "type": "shell",
        "command": f"am instrument -w {COMPONENT}",
        "save_to": "screen_result",
        "fail_on_error": True,
    }
    assert actions[-2]["check"] == "variable_contains"
    assert actions[-2]["params"] == {"key": "screen_result", "value": f"br_screen=[{screen}]"}
    # Everything else, including UID, game build, both tunnel checks and guards,
    # must stay byte-for-byte identical to the already pinned mine action list.
    baseline = mine.mine_dag("mine_carry", **args)["nodes"]
    assert baseline[-3]["action"]["command"] == READ
    assert nodes[:3] == baseline[:3]
    assert nodes[5:-3] == baseline[5:-3]
    assert nodes[-1] == baseline[-1]


@pytest.mark.parametrize(
    "change",
    [
        {"agent_build": 10308},
        {"agent_build": 10309.0},
        {"build": None},
        {"build": 1642},
        {"uid": None},
        {"table": False},
        {"screen": "mine_carry"},
        {"screen": "ward_health"},
        {"screen": "ward_choice]"},
    ],
)
def test_ward_declines_unverified_profiles_and_arbitrary_labels(change):
    with pytest.raises(ValueError):
        ward.ward_dag(**{**BINDING, "agent_build": 10309, "screen": "ward_choice", **change})


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "restart"},
        {"mode": "open"},
        {"mode": "auth"},
        {"mode": "guest"},
        {"qa_build": None},
        {"need_screen": False},
        {"sandbox": "yes"},
    ],
)
def test_sandbox_does_not_extend_other_script_capabilities(change):
    args = {
        "mode": "check",
        "uid": 10001,
        "table": 4321,
        "qa_build": 1643,
        "need_screen": True,
        "sandbox": True,
    }
    with pytest.raises(ValueError):
        render(**{**args, **change})


def test_private_line_and_superimposed_modal_excluded():
    _, heading, icu, wait = ward.WARD_TEMPLATES["ward_choice"]
    assert heading == (714, 449, 1012, 481)
    assert icu[1] > 820 and wait[1] > 820
    for name in ("ward_treatment_notice", "ward_discharge_notice"):
        _, left, right, hand = ward.WARD_TEMPLATES[name]
        assert left[1] == right[1] == 235
        assert left[3] == right[3] == 259
        assert hand[1] > 900
    assert ward.WARD_TEMPLATES["ward_free_prompt"][1][3] <= 458


def test_native_profiles_are_additive_disjoint_and_bounded(monkeypatch):
    pattern = np.tile(np.arange(1920, dtype=np.uint8) * 27, (1080, 1))
    monkeypatch.setattr(bank, "frame", lambda _: pattern)

    def compile_local(**options):
        return bank.compile_bank(Path("local"), **options)

    base = compile_local()
    only_mine = compile_local(mine=True)
    only_ward = compile_local(ward=True)
    both = compile_local(ward=True, mine=True)
    assert [int.from_bytes(b[4:6], "big") for b in (base, only_mine, only_ward, both)] == [
        50,
        63,
        59,
        72,
    ]
    assert base[:4] == only_ward[:4] == both[:4] == b"BRV1"
    assert both[6:] == only_mine[6:] + only_ward[len(base) :]
    assert only_ward[6 : len(base)] == base[6:]
    assert ward.SCREENS.keys() == ward.WARD_TEMPLATES.keys()
    assert not ward.SCREENS.keys() & mine.SCREENS.keys()
    stream = io.BytesIO(both[len(only_mine) :])
    for key, (_, *crops) in ward.WARD_TEMPLATES.items():
        name_len = int.from_bytes(stream.read(2), "big")
        assert stream.read(name_len).decode("ascii") == key
        assert 2 <= len(crops) == stream.read(1)[0] <= 10
        for box in crops:
            x, y, w, h, stride = struct.unpack(">HHHHB", stream.read(9))
            assert box == (x, y, x + w, y + h)
            assert x >= 8 and y >= 8 and x + w <= 1912 and y + h <= 1072
            assert (w + 16) * (h + 16) <= 180000
            size = len(range(0, w, stride)) * len(range(0, h, stride))
            assert 48 <= size <= 1550 and len(stream.read(size)) == size
    assert stream.read() == b""


@pytest.mark.parametrize("names", [["world_hud"], ["mine_carry"], [f"extra{i}" for i in range(60)]])
def test_duplicate_or_oversized_bank_declined_before_reading_any_frames(monkeypatch, names):
    for name in names:
        monkeypatch.setitem(ward.WARD_TEMPLATES, name, ward.WARD_TEMPLATES["ward_injury"])
    with pytest.raises(ValueError, match="Invalid BRV1 extension"):
        bank.compile_bank(Path("none"), mine=True, ward=True)


@pytest.mark.parametrize("combined", [False, True])
def test_sandbox_export_is_private_and_never_switches_package(combined, tmp_path):
    folder = tmp_path / "sandbox"
    ward.export_sandbox(folder, BINDING, agent_build=10309, include_mine=combined)
    files = sorted(folder.iterdir())
    labels = [*ward.SCREENS] + (list(mine.SCREENS) if combined else [])
    for p, label in zip(files, labels, strict=True):
        assert p.name.endswith(label + ".json")
        graph = json.loads(p.read_bytes())
        assert graph["name"].startswith("Sandbox QA")
        assert graph["nodes"][3]["action"]["command"].endswith(" " + SANDBOX)
        assert graph["nodes"][-3]["action"]["command"] == f"am instrument -w {COMPONENT}"
        assert graph["nodes"][-2]["action"]["params"]["value"] == f"br_screen=[{label}]"
    with pytest.raises(FileExistsError):
        ward.export_sandbox(folder, BINDING, agent_build=10309)


def test_export_rejects_bad_binding_or_duplicate_screen_before_writing(monkeypatch, tmp_path):
    folder = tmp_path / "sandbox"
    with pytest.raises(ValueError):
        ward.export_sandbox(Path(__file__).parent, BINDING, agent_build=10309)
    for data in ({}, {**BINDING, "extra": "x"}):
        with pytest.raises(ValueError):
            ward.export_sandbox(folder, data, agent_build=10309)
    with pytest.raises(ValueError):
        ward.export_sandbox(folder, BINDING, agent_build=10309, include_mine="yes")
    monkeypatch.setitem(mine.SCREENS, "ward_choice", "test")
    with pytest.raises(ValueError, match="Duplicate sandbox screen"):
        ward.export_sandbox(folder, BINDING, agent_build=10309, include_mine=True)
    assert not folder.exists()
