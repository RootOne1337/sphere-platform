"""On-demand script invariants, no device dependencies."""

import pytest

from scripts.pilot.black_russia_scripts import MODES, render


def actions(mode):
    doc = render(mode, uid=10001, table=1234)
    nodes = doc["dag"]["nodes"]
    assert doc["name"] == doc["dag"]["name"] and doc["description"]
    assert nodes[0]["id"] == doc["dag"]["entry_node"]
    assert nodes[-1]["action"]["type"] == "end"
    assert len({n["id"] for n in nodes}) == len(nodes)
    assert all(n["retry"] == 0 and "on_failure" not in n for n in nodes)
    assert all(a["on_success"] == b["id"] for a, b in zip(nodes, nodes[1:], strict=False))
    a = [n["action"] for n in nodes]
    assert (
        a[1]["type"] == "shell"
        and a[1]["command"]
        == "pm list packages --show-versioncode com.sphereplatform.agent.ldplayer.debug"
    )
    assert a[1]["fail_on_error"] and a[1]["save_to"] == "agent_package_value"
    assert a[2]["type"] == "lua" and "ctx.agent_package_value ~=" in a[2]["code"]
    assert "versionCode:10309'" in a[2]["code"] and "error(" in a[2]["code"]
    # Remaining expectations refer to the route and game operations only.
    return a[:1] + a[3:]


@pytest.mark.parametrize("mode", list(MODES))
def test_requires_package_tunnel_and_route_blockers(mode):
    a = actions(mode)
    assert [i["command"] for i in a[1:10] if i["type"] == "shell"] == [
        "pm list packages -U --show-versioncode com.br.top",
        "ip -4 route get 192.0.2.1 uid 10001",
        "ip -4 route show table 1234",
        "ip -6 route show table tun0",
    ]
    assert [i["params"]["value"] for i in a[1:10] if i["type"] == "assert"] == [
        "package:com.br.top versionCode:1641 uid:10001",
        "dev tun0 table 1234 ",
        "default dev tun0 ",
        "blackhole default",
        "unreachable default",
    ]
    assert a[2]["check"] == "variable_equals"
    assert all(i["fail_on_error"] for i in a if i["type"] == "shell")
    assert all(i["fail_if_not_found"] and i["strategy"] == "xpath" for i in a if "selector" in i)


@pytest.mark.parametrize(
    ("uid", "table"),
    [
        (True, 1),
        ("1000", 1234),
        (10001, 0),
        (10001, False),
        (99, 5000),
        (100001, 1),
        (10200, 2**32),
    ],
)
def test_no_interpolated_free_text_or_invalid_bindings(uid, table):
    with pytest.raises(ValueError):
        render("open", uid=uid, table=table)


def test_open_and_restart_are_distinct():
    a = actions("restart")
    assert a[10]["type"] == "stop_app" and a[20]["type"] == "launch_app"
    assert [i["type"] for i in a[11:20]] == [i["type"] for i in a[1:10]]
    assert [i["type"] for i in actions("open")[10:]] == ["launch_app", "find_element", "end"]
    assert [i["type"] for i in actions("surface")[10:]] == ["find_element", "end"]
    assert [i["type"] for i in actions("check")[10:]] == ["end"]


def test_page_match_and_postcondition_use_same_scoped_xpath():
    for k in ["guest", "expired"]:
        a = actions(k)[10:-1]
        assert [x["type"] for x in a] == ["find_element", "tap_element", "wait_for_element_gone"]
        assert len({x["selector"] for x in a}) == 1
        assert ("Я гость" if k == "guest" else "Ваша сессия устарела.") in a[0]["selector"]
        assert "WebView" in a[0]["selector"] and "count(" in a[0]["selector"]
    assert [x["type"] for x in actions("auth")[10:]] == ["find_element", "end"]
