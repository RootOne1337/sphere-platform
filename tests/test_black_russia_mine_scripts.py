"""Passive Studio exports, synthetic pixels and local-only fake test bindings."""

import io
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from scripts.pilot import black_russia_bank as bank
from scripts.pilot.black_russia_mine_scripts import (
    MINE_TEMPLATES,
    SCREENS,
    export_checks,
    mine_dag,
)
from scripts.pilot.black_russia_scripts import SURFACE, render
from scripts.pilot.black_russia_visual import READ

BINDING = {"uid": 10001, "table": 4321, "build": 1643}


@pytest.mark.parametrize("build", [1641, 1643])
@pytest.mark.parametrize("screen", SCREENS)
def test_one_passive_assertion_per_screen_with_explicit_terminal_and_failure_routes(screen, build):
    graph = mine_dag(screen, uid=10001, table=4321, build=build, agent_build=10309)
    assert graph["version"] == "1.0" and graph["entry_node"] == "start"
    assert 0 < graph["timeout_ms"] <= 90000
    nodes = graph["nodes"]
    assert len({n["id"] for n in nodes}) == len(nodes) == 18
    assert all(n["retry"] == 0 and n["on_failure"] is None for n in nodes)
    assert all(a["on_success"] == b["id"] for a, b in zip(nodes, nodes[1:]))
    assert nodes[-1]["on_success"] is None
    actions = [n["action"] for n in nodes]
    assert actions[0] == {"type": "start"} and actions[-1] == {"type": "end"}
    assert {a["type"] for a in actions} == {
        "start",
        "end",
        "shell",
        "lua",
        "assert",
        "find_element",
    }
    assert actions[1]["type"] == "shell" and actions[2]["type"] == "lua"
    assert "versionCode:10309'" in actions[2]["code"]
    assert sum(a["type"] == "lua" for a in actions) == 1
    assert [a["command"] for a in actions if a["type"] == "shell"] == [
        "pm list packages --show-versioncode com.sphereplatform.agent.ldplayer.debug",
        "pm list packages --show-versioncode com.sphereplatform.pilot.brqa",
        "pm list packages -U --show-versioncode com.br.top",
        "ip -4 route get 192.0.2.1 uid 10001",
        "ip -4 route show table 4321",
        "ip -6 route show table tun0",
        READ,
    ]
    assert all(a["fail_on_error"] for a in actions if a["type"] == "shell")
    values = [a["params"]["value"] for a in actions if a["type"] == "assert"]
    assert values == [
        "package:com.sphereplatform.pilot.brqa versionCode:10101",
        f"package:com.br.top versionCode:{build} uid:10001",
        "dev tun0 table 4321 ",
        "default dev tun0 ",
        "blackhole default",
        "unreachable default",
        f"br_screen=[{screen}]",
    ]
    assert actions[-4] == {
        "type": "find_element",
        "selector": SURFACE,
        "strategy": "xpath",
        "timeout_ms": 3500,
        "fail_if_not_found": True,
    }
    assert actions[-3]["save_to"] == actions[-2]["params"]["key"] == "screen_result"
    assert actions[-2]["check"] == "variable_contains"


@pytest.mark.parametrize(
    "change",
    [
        dict(agent_build=10308),
        dict(agent_build=10309.0),
        dict(build=1642),
        dict(build=True),
        dict(build=None),
        dict(build="1643"),
        dict(table=0),
        dict(uid="10001"),
        dict(screen="world_hud"),
        dict(screen="mine_meter"),
    ],
)
def test_unverified_environment_or_free_text_rejected(change):
    with pytest.raises(ValueError):
        mine_dag(**{**BINDING, "agent_build": 10309, "screen": "mine_carry", **change})


def test_existing_compatibility_profile_does_not_change():
    old = render("check", uid=10001, table=4321, need_screen=True)
    values = [
        n["action"]["params"]["value"]
        for n in old["dag"]["nodes"]
        if n["action"]["type"] == "assert"
    ]
    assert "versionCode:10100" in values[0] and "versionCode:1641" in values[1]
    for mode in ("open", "restart", "guest", "surface"):
        with pytest.raises(ValueError):
            render(mode, uid=10001, table=4321, need_screen=True, qa_build=1643)
    with pytest.raises(ValueError):
        render("check", uid=10001, table=4321, qa_build=1643)


def test_native_bank_extension_appends_samples_without_altering_baseline(monkeypatch):
    x = np.arange(1920, dtype=np.uint8)
    sample = np.tile(x * 27, (1080, 1))
    monkeypatch.setattr(bank, "frame", lambda _: sample)
    base = bank.compile_bank(Path("local"))
    extended = bank.compile_bank(Path("local"), mine=True)
    assert base[:4] == extended[:4] == b"BRV1"
    assert base[6:] == extended[6 : len(base)]
    assert int.from_bytes(extended[4:6], "big") == int.from_bytes(base[4:6], "big") + 13 <= 128
    stream = io.BytesIO(extended[len(base) :])
    assert MINE_TEMPLATES.keys() == SCREENS.keys()
    for key, (_, *crops) in MINE_TEMPLATES.items():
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


def test_private_lines_and_dynamic_fields_are_excluded():
    for x, y, u, v in MINE_TEMPLATES["mine_receipt"][1:]:
        assert v <= 874 or y >= 969
    assert all(x > 310 or u <= 152 for x, y, u, v in MINE_TEMPLATES["mine_leave_offer"][1:])
    for x, y, u, v in MINE_TEMPLATES["mine_statement_visible"][1:]:
        assert (234 <= y < v <= 262 and u <= 851) or (y >= 994 and u <= 940)


def test_export_writes_raw_studio_files_only_outside_checkout_and_never_overwrites(tmp_path):
    target = tmp_path / "mine"
    with pytest.raises(ValueError):
        export_checks(Path(__file__).parent, BINDING, agent_build=10309)
    for data in ({}, {**BINDING, "extra": "x"}):
        with pytest.raises(ValueError):
            export_checks(target, data, agent_build=10309)
    assert not target.exists()
    export_checks(target, BINDING, agent_build=10309)
    files = sorted(target.iterdir())
    assert len(files) == 13
    for p, key in zip(files, SCREENS, strict=True):
        assert p.suffix == ".json"
        assert json.loads(p.read_bytes()) == mine_dag(key, **BINDING, agent_build=10309)
    with pytest.raises(FileExistsError):
        export_checks(target, BINDING, agent_build=10309)
