"""Login recognition fixtures contain no game files or player details."""

import json
from xml.etree import ElementTree as ET

import pytest

from scripts.pilot.black_russia_xpath import BUTTON, LABELS, LIMIT, PACKAGE, inspect_tree, xpath


def tree(*buttons, ready=True):
    root = ET.Element("hierarchy")
    attrs = (
        {"text": "Black Russia: Авторизация"}
        if ready
        else {"resource-id": f"{PACKAGE}:id/oauthWebView"}
    )
    web = ET.SubElement(
        root, "node", package=PACKAGE, **{"class": "android.webkit.WebView", **attrs}
    )
    if ready:
        ET.SubElement(web, "node", package=PACKAGE, text="Авторизация")
    for item in buttons:
        ET.SubElement(
            web, "node", {**BUTTON, "bounds": "[10,12][90,35]", "text": LABELS["guest"], **item}
        )
    return ET.tostring(root, encoding="utf-8")


@pytest.mark.parametrize("attrs", [{}, {"text": "", "content-desc": "Я гость"}])
def test_one_exact_button_in_current_webview(attrs):
    result = inspect_tree(tree(attrs))
    assert result["state"] == "guest_option_visible"
    assert result["controls"]["guest"] == {"bounds": [10, 12, 90, 35], "xpath": xpath("guest")}
    assert "@package='com.br.top'" in xpath("guest")


@pytest.mark.parametrize(
    "attrs",
    [
        {"clickable": "false"},
        {"enabled": "false"},
        {"package": "another.app"},
        {"password": "true"},
        {"class": "android.widget.EditText"},
        {"text": "Я гость?"},
        {"bounds": "[15,1][3,4]"},
        {"bounds": "[0,0][0,0]"},
    ],
)
def test_unknown_or_unsafe_matches_are_never_returned(attrs):
    assert "guest" not in inspect_tree(tree(attrs))["controls"]


def test_repeated_match_is_ambiguous():
    assert inspect_tree(tree({}, {})) == {"state": "auth_unresolved", "nodes": 4, "controls": {}}


def test_shell_and_canvas_cannot_be_mistaken_for_guest():
    assert inspect_tree(tree(ready=False))["state"] == "webview_pending"
    canvas = b'<hierarchy><node package="com.br.top" class="android.view.View"/></hierarchy>'
    assert inspect_tree(canvas)["state"] == "unknown"


@pytest.mark.parametrize(
    ("error_text", "duplicate", "expected"),
    [
        ("Ваша сессия устарела.", False, "session_expired"),
        ("Ваша сессия устарела.", True, "unknown"),
        ("Доступ ограничен", False, "unknown"),
        ("", False, "unknown"),
    ],
)
def test_expired_session_requires_both_texts_and_one_button(error_text, duplicate, expected):
    root = ET.fromstring(tree({"text": "Закрыть"}))
    web = root[0]
    web[0].set("text", "Ошибка авторизации")
    ET.SubElement(web, "node", package=PACKAGE, text=error_text)
    if duplicate:
        ET.SubElement(web, "node", {**BUTTON, "text": "Закрыть"})
    result = inspect_tree(ET.tostring(root, encoding="utf-8"))
    assert result["state"] == expected
    if expected == "session_expired":
        command = result["controls"]["dismiss_expired"]
        assert error_text in command["xpath"] and "Ошибка авторизации" in command["xpath"]
    else:
        assert not result["controls"]


def test_unrecognized_fields_stay_private():
    buttons = [{"text": v} for v in LABELS.values()]
    result = inspect_tree(tree(*buttons, {"text": "private text"}))
    assert set(result["controls"]) == set(LABELS)
    assert "private text" not in json.dumps(result)


def test_duplicate_outside_webview_invalidates_xpath():
    root = ET.fromstring(tree({}))
    ET.SubElement(root, "node", {**BUTTON, "text": "Я гость"})
    assert not inspect_tree(ET.tostring(root))["controls"]


@pytest.mark.parametrize(
    "raw",
    [b"<!DOCTYPE x><hierarchy/>", b"\0", b"x" * (LIMIT + 1), b"<x/>"],
    ids=["doctype", "nul", "size-limit", "wrong-root"],
)
def test_unexpected_input_rejected(raw):
    with pytest.raises(ValueError):
        inspect_tree(raw)
