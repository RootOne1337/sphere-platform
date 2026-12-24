"""On-demand device observer and native guest graph invariants."""

from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

import numpy as np
import pytest

from scripts.pilot import black_russia_bank as bank
from scripts.pilot.black_russia_entry import MAX_SAMPLES, saved_guest, workflow
from scripts.pilot.black_russia_visual import READ, VISUAL, visual

BINDING = {"uid": 10001, "table": 14000}


def test_instrumentation_is_self_targeted_test_only():
    root = ElementTree.parse(Path(bank.__file__).parent / "br_qa" / "AndroidManifest.xml").getroot()
    a = "{http://schemas.android.com/apk/res/android}"
    assert root.find("instrumentation").get(a + "targetPackage") == root.get("package")
    app = root.find("application")
    assert app.get(a + "testOnly") == "true" and app.get(a + "allowBackup") == "false"
    assert not list(app) and not root.findall("uses-permission")


def test_pack_has_known_layout_without_saving_images(tmp_path, monkeypatch):
    x = np.arange(1920, dtype=np.uint8)
    sample = np.tile(x * 27, (1080, 1))
    monkeypatch.setattr(bank, "frame", lambda _: sample)
    buf = bank.compile_bank(tmp_path)
    assert buf[:4] == b"BRV1"
    assert 40000 < len(buf) < 250000
    monkeypatch.setattr(bank, "frame", lambda _: sample * 0)
    with pytest.raises(ValueError):
        bank.compile_bank(tmp_path)


@pytest.mark.parametrize("mode", VISUAL)
def test_observe_before_each_single_tap_and_verify_afterwards(mode):
    nodes = visual(mode, **BINDING)["dag"]["nodes"]
    actions = [n["action"] for n in nodes]
    taps = [i for i, n in enumerate(actions) if n["type"] == "tap"]
    assert all(n["retry"] == 0 for n in nodes)
    assert len(taps) == int(mode != "world")
    if taps:
        i = taps[0]
        assert actions[i - 2]["command"] == READ and actions[i - 1]["type"] == "assert"
        assert actions[i + 2]["command"] == READ and actions[i + 3]["type"] == "assert"
        assert 0 < actions[i]["x"] < 1280 and 0 < actions[i]["y"] < 720


def test_native_entry_has_a_hard_budget_and_separate_one_shot_decisions():
    graph = saved_guest(**BINDING)["dag"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert len(nodes) == len(graph["nodes"]) and 0 < graph["timeout_ms"] < 120000
    assert all(n["retry"] == 0 for n in nodes.values())
    assert nodes["wait"]["on_success"] == "count"
    assert nodes["count"]["action"] == {"type": "increment_variable", "key": "samples", "step": 1}
    assert nodes["budget"]["action"]["on_false"] == "stop"
    assert str(MAX_SAMPLES) in nodes["budget"]["action"]["code"]
    assert nodes["stop"]["action"]["type"] == "assert" and not nodes["stop"].get("on_success")
    buttons = {name for name, n in nodes.items() if n["action"]["type"] == "tap"}
    assert buttons == {
        "play",
        "enter_selected",
        "close_registration",
        "close_winter",
        "close_event",
    }
    for tap in buttons:
        parents = [n["action"] for n in nodes.values() if n["action"].get("on_true") == tap]
        assert len(parents) == 1 and "== '0'" in parents[0]["code"]
        after = nodes[nodes[tap]["on_success"]]["action"]
        assert after["type"] == "set_variable" and after["value"] == "1"
    assert nodes["stable"]["action"]["on_true"] == "end"
    assert "br_screen=[spawn_pending]" in nodes["loading"]["action"]["code"]
    assert nodes["loading"]["action"]["on_true"] == "wait"
    assert "spawn_pending" not in nodes["is_spawn"]["action"]["code"]
    assert not any(
        n["action"]["type"] in {"type_text", "tap_element", "stop_app", "launch_app", "screenshot"}
        for n in nodes.values()
    )


def test_read_screen_cannot_control_device():
    from scripts.pilot.black_russia_visual import read_state

    nodes = read_state(**BINDING)["dag"]["nodes"]
    assert all(
        n["retry"] == 0
        and (
            n["action"]["type"] in {"start", "end", "shell", "assert"}
            or (
                n["id"] == "agent_supported"
                and n["action"]
                == {
                    "type": "lua",
                    "code": (
                        "if ctx.agent_package_value ~= 'package:com.sphereplatform.agent.ldplayer.debug versionCode:10309' "
                        "then error('Requires Sphere Agent 1.3.9-dev LDPlayer') end return true"
                    ),
                }
            )
        )
        for n in nodes
    )
    assert sum(n["action"].get("command") == READ for n in nodes) == 1
    assert nodes[-2]["action"]["params"]["value"] == "br_screen=["


def test_position_requires_map_and_only_closes_its_own_map():
    from scripts.pilot.black_russia_visual import READ_MAP, position

    items = position(**BINDING)["dag"]["nodes"]
    nodes = {n["id"]: n for n in items}
    assert all(n["retry"] == 0 for n in items)
    assert len(items) == len(nodes)
    assert nodes["from_world"]["action"]["on_true"] == "open_map"
    assert nodes["from_world"]["action"]["on_false"] == "map_already_open"
    assert nodes["map_already_open"]["action"]["params"]["value"] == "br_screen=[map]"
    assert nodes["measure"]["action"]["command"] == READ_MAP
    assert nodes["verified"]["action"]["params"]["value"] == "br_screen=[map_estimate]"
    assert nodes["coordinates"]["action"]["params"]["value"] == "br_xy="
    assert nodes["restore"]["action"]["on_false"] == "end"
    assert sum(n["action"]["type"] == "tap" for n in items) == 2
    assert "screenshot" not in repr(items)


def test_all_visual_scripts_check_agent_before_assert_and_observer_before_use():
    from scripts.pilot.black_russia_visual import position, read_state

    graphs = [visual(k, **BINDING) for k in VISUAL] + [
        s(**BINDING) for s in (saved_guest, position, read_state)
    ]
    for d in graphs:
        nodes = d["dag"]["nodes"]
        assert [n["id"] for n in nodes[:5]] == [
            "start",
            "agent_package",
            "agent_supported",
            "observer_package",
            "observer_supported",
        ]
        assert nodes[2]["action"]["type"] == "lua" and "error(" in nodes[2]["action"]["code"]
        assert (
            nodes[4]["action"]["params"]["value"]
            == "package:com.sphereplatform.pilot.brqa versionCode:10100"
        )
        assert all(a["on_success"] == b["id"] for a, b in zip(nodes[:5], nodes[1:6], strict=True))


def test_pipeline_is_not_a_schedule_or_batch():
    a, b = str(uuid4()), str(uuid4())
    p = workflow(a, b)
    assert p["max_retries"] == 0
    assert [s["params"]["script_id"] for s in p["steps"]] == [a, b]
    assert p["steps"][0]["on_success"] == p["steps"][1]["id"]
    assert all("on_failure" not in s and s["retries"] == 0 for s in p["steps"])
    with pytest.raises(ValueError):
        workflow(a, a)
