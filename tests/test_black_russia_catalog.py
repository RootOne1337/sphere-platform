"""Public fixtures for the private screenshot catalogue. No reference images needed."""

import struct
from pathlib import Path

import pytest

from scripts.pilot import black_russia_catalog as c


def auth_stub(folder):
    for stem, names in (("01-login", tuple(c.LABELS)), ("02-guest", ("dismiss_expired",))):
        title = "Авторизация" if stem == "01-login" else "Ошибка авторизации"
        labels = [title] + (["Ваша сессия устарела."] if stem == "02-guest" else [])

        def node(text):
            return (
                '<node package="com.br.top" class="android.widget.Button" enabled="true" clickable="true" password="false" text="'
                + text
                + '" bounds="[31,22][81,65]"/>'
            )

        text = '<hierarchy><node package="com.br.top" class="android.webkit.WebView" resource-id="com.br.top:id/oauthWebView">'
        text += "".join(node(name) for name in labels)
        text += "".join(node(c.LABELS.get(name, "Закрыть")) for name in names)
        (folder / f"{stem}-a9.xml").write_text(text + "</node></hierarchy>", encoding="utf-8")


def test_catalogue_marks_scope_without_collecting_personal_text(tmp_path):
    auth_stub(tmp_path)
    rows = c.inventory(tmp_path)
    keys = {r.key: r for r in rows}
    assert len(keys) == len(rows) > 280 and len({r.frame for r in rows}) >= 50
    assert {r.key for r in rows if r.xpath} == {"auth." + k for k in (*c.LABELS, "dismiss_expired")}
    assert all(0 <= v <= 1 for r in rows for v in r.fraction)
    assert keys["auth.guest"].bounds == (31, 22, 81, 65)
    assert all("count(" in r.xpath for r in rows if r.xpath)
    for k in (
        "auth.email",
        "auth.telegram",
        "guest.create",
        "events.claim",
        "hud.store",
        "lobby.register",
    ):
        assert keys[k].status == c.RESTRICTED
    assert keys["quest.stop"].bounds[1] > keys["quest.restart"].bounds[1]
    assert keys["quest.confirm"].bounds[2] < keys["quest.back"].bounds[0]
    assert keys["cords.reply"].frame == "292-first-coordinates"
    assert keys["cords.send"].frame == "291-mycords"
    assert keys["bed.hand"].bounds == (1353, 885, 1476, 1011)
    assert keys["treatment.busy"].frame != keys["discharge.free"].frame
    assert keys["map.track"].bounds == keys["map.untrack"].bounds
    assert keys["map.track"].frame != keys["map.untrack"].frame


def test_rejects_bad_boxes_and_duplicate_keys():
    i = c.Index()
    a = i.page("Игра", "Тест", "frame", "test")
    for box in ((-1, 0, 20, 20), (200, 140, 200, 170), (50, 20, 600, 338)):
        with pytest.raises(ValueError):
            a("bad", "bad", box)
    a("ok", "ok", (5, 1, 6, 9))
    with pytest.raises(ValueError):
        a("ok", "other", (10, 1, 12, 8))


def test_bad_native_size_and_incomplete_tree_fail_closed(tmp_path):
    auth_stub(tmp_path)
    tree = tmp_path / "01-login-a9.xml"
    data = tree.read_bytes()
    tree.write_bytes(data.replace(b"Google", b"unknown"))
    with pytest.raises(ValueError):
        c.inventory(tmp_path)
    tree.write_bytes(data)
    fake = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4 + b"IHDR" + struct.pack(">II", 1280, 720)
    Path(tmp_path, "01-login.png").write_bytes(fake)
    with pytest.raises(ValueError, match="Full HD"):
        c.package(tmp_path)
