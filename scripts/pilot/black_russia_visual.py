"""On-demand device checks using a private, installed, test-only visual observer.

Only named transitions are exposed. A zero instrumentation exit code means that
the runner finished. A separate exact screen assertion is always mandatory.
"""

from __future__ import annotations

from .black_russia_scripts import render

OBSERVER = "com.sphereplatform.pilot.brqa"
READ = f"am instrument -w {OBSERVER}/.Observer"
VISUAL = {
    "world": ("08", "Вижу игровой интерфейс", "world_hud", None, None),
    "show_map": ("09", "Открыть карту", "world_hud", (154, 143), "map"),
    "hide_map": ("10", "Закрыть карту", "map", (1807, 76), "world_hud"),
}


def visual(mode, *, uid, table):
    number, title, before, xy, after = VISUAL[mode]
    doc = render("check", uid=uid, table=table)
    doc["name"] = doc["dag"]["name"] = f"BR · {number} · {title}"
    doc["description"] = (
        "Проверка VPN и двух кадров 1920 × 1080 на Android. "
        "Используется установленный модуль Sphere Screen QA 1.0.0. "
        "Без записи кадров. Не подтверждает связь с игровым сервером. "
        + ("Только проверка." if xy is None else "Один переход с проверкой результата.")
    )
    doc["changelog"] = "Распознавание на устройстве. Работа прекращается при неопознанном экране."
    nodes = doc["dag"]["nodes"]
    end = nodes.pop()

    def push(key, kind, **params):
        nodes[-1]["on_success"] = key
        nodes.append(dict(id=key, action=dict(type=kind, **params), timeout_ms=8500, retry=0))

    def observe(which, expected):
        push(
            which + "_observe", "shell", command=READ, save_to=which + "_screen", fail_on_error=True
        )
        push(
            which + "_verify",
            "assert",
            check="variable_contains",
            params={"key": which + "_screen", "value": f"br_screen=[{expected}]"},
            message=f"Нет двух совпадающих кадров {expected}",
        )

    observe("before", before)
    if xy is not None:
        # The installed Sphere tap action scales landscape coordinates from 1280 × 720.
        x, y = (round(n * 2 / 3) for n in xy)
        push("tap_once", "tap", x=x, y=y)
        push("transition", "sleep", ms=600)
        observe("after", after)
    nodes[-1]["on_success"] = "end"
    nodes.append(end)
    return doc
