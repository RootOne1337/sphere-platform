"""Read a local Android UI Automator tree without contacting or controlling a device."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

PACKAGE = "com.br.top"
LABELS = {
    "guest": "Я гость",
    "google": "ic_socials_google Войти через Google",
    "email": "ic_mail Войти через почту",
    "telegram": "ic_socials_telegram Телеграм",
    "vk": "ic_socials_vk ID",
    "rules": "Правила регистрации",
    "help": "Открыть руководство",
}
BUTTON = {
    "package": PACKAGE,
    "class": "android.widget.Button",
    "enabled": "true",
    "clickable": "true",
    "password": "false",
}
LIMIT = 2 * 1024 * 1024
BOUNDS = re.compile(r"\[(\d{1,5}),(\d{1,5})\]\[(\d{1,5}),(\d{1,5})\]")


def xpath(name: str) -> str:
    """XPath 1.0 for a known label. Do not interpolate account fields or arbitrary input."""
    label = LABELS[name]
    attrs = " and ".join(f"@{key}='{value}'" for key, value in BUTTON.items())
    return f"//*[{attrs} and (@text='{label}' or @content-desc='{label}')]"


def bounds(node: ET.Element) -> tuple[int, int, int, int] | None:
    match = BOUNDS.fullmatch(node.get("bounds", ""))
    if not match:
        return None
    left, top, right, bottom = map(int, match.groups())
    if left >= right or top >= bottom:
        return None
    return left, top, right, bottom


def inspect_tree(raw: bytes) -> dict:
    """Publish only fixed labels, counts and geometry. No XML, IDs or free text in results."""
    if len(raw) > LIMIT or b"\0" in raw or b"<!" in raw:
        raise ValueError("Unsupported UI dump")
    root = ET.fromstring(raw.decode("utf-8-sig"))
    if root.tag != "hierarchy":
        raise ValueError("Expected an Android UI hierarchy")
    nodes = list(root.iter("node"))
    result = {"state": "unknown", "nodes": len(nodes), "controls": {}}
    if not nodes or any(n.get("package") != PACKAGE for n in nodes):
        return result
    views = [n for n in nodes if n.get("class") == "android.webkit.WebView"]
    if not views:
        return result
    # The loaded Chromium subtree replaces the launcher's resource ID with a page title.
    if not any(
        n.get("resource-id") == f"{PACKAGE}:id/oauthWebView"
        or "Black Russia: Авторизация" in (n.get("text"), n.get("content-desc"))
        for n in views
    ):
        return result
    web_nodes = {n for view in views for n in view.iter("node")}
    if not any(n.get("text") or n.get("content-desc") for n in web_nodes):
        result["state"] = "webview_pending"
        return result
    if not any(n.get("text") == "Авторизация" for n in web_nodes):
        return result
    if any(
        n.get("password") == "true" or n.get("class") == "android.widget.EditText" for n in nodes
    ):
        return result
    result["state"] = "auth_unresolved"
    for name, label in LABELS.items():
        matches = [
            n
            for n in nodes
            if label in (n.get("text"), n.get("content-desc"))
            and all(n.get(k) == v for k, v in BUTTON.items())
        ]
        if len(matches) != 1 or matches[0] not in web_nodes:
            continue
        box = bounds(matches[0])
        if box:
            result["controls"][name] = {"xpath": xpath(name), "bounds": list(box)}
    if "guest" in result["controls"]:
        result["state"] = "guest_option_visible"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path)
    args = parser.parse_args()
    try:
        with args.tree.open("rb") as stream:
            report = inspect_tree(stream.read(LIMIT + 1))
    except (OSError, ValueError, ET.ParseError):
        parser.error("Cannot read a supported UI Automator XML dump")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
