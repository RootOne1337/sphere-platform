"""On-demand device checks using a private, installed, test-only visual observer.

Only named transitions are exposed. A zero instrumentation exit code means that
the runner finished. A separate exact screen assertion is always mandatory.
"""

from __future__ import annotations

from .black_russia_scripts import OBSERVER, render

READ = f"am instrument -w {OBSERVER}/.Observer"
VISUAL = {
    "world": ("08", "Вижу игровой интерфейс", "world_hud", None, None),
    "show_map": ("09", "Открыть карту", "world_hud", (154, 143), "map"),
    "hide_map": ("10", "Закрыть карту", "map", (1807, 76), "world_hud"),
}


def visual(mode, *, uid, table):
    number, title, before, xy, after = VISUAL[mode]
    doc = render("check", uid=uid, table=table, need_screen=True)
    doc["name"] = doc["dag"]["name"] = f"BR · {number} · {title}"
    doc["description"] = (
        "Проверка VPN и двух кадров 1920 × 1080 на Android. "
        "Используется установленный модуль Sphere Screen QA 1.1.0. "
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


READ_MAP = f"am instrument -w -e mode map {OBSERVER}/.Observer"


def read_state(*, uid: int, table: int):
    doc = render("check", uid=uid, table=table, need_screen=True)
    doc["name"] = doc["dag"]["name"] = "BR · 13 · Распознать экран"
    doc["description"] = (
        "Screen QA 1.1.0 проверяет два кадра в памяти эмулятора. Возвращает название экрана в br_screen без кликов. Статус выполнения не подтверждает вход в игру."
    )
    doc["changelog"] = "Разовая диагностика загрузки, предупреждения и остальных известных экранов."
    nodes = doc["dag"]["nodes"]
    end = nodes.pop()
    nodes[-1]["on_success"] = "read_screen"
    nodes.append(
        dict(
            id="read_screen",
            action=dict(type="shell", command=READ, save_to="observed", fail_on_error=True),
            timeout_ms=10500,
            retry=0,
            on_success="confirmed",
        )
    )
    nodes.append(
        dict(
            id="confirmed",
            action=dict(
                type="assert",
                check="variable_contains",
                params={"key": "observed", "value": "br_screen=["},
                message="Нет ответа модуля Screen QA",
            ),
            timeout_ms=2000,
            retry=0,
            on_success="end",
        )
    )
    nodes.append(end)
    return doc


def position(*, uid: int, table: int):
    doc = render("check", uid=uid, table=table, need_screen=True)
    doc["name"] = doc["dag"]["name"] = "BR · 12 · Определить координаты"
    doc["description"] = (
        "Считывает две карты на Android. В результате шага measure ищите br_xy и br_types. "
        "Из игры кратко открывает и закрывает карту. Уже открытую карту оставляет. "
        "Для агента 1.3.9-dev и Sphere Screen QA 1.1.0, Full HD. "
        "Не меняет метку и не двигает персонажа."
    )
    doc["changelog"] = (
        "Координаты по стрелке и пяти или более типам ориентиров. Проверка повторным кадром."
    )
    graph = doc["dag"]
    graph["timeout_ms"] = 45000
    nodes = graph["nodes"]
    end = nodes.pop()

    def put(key, kind, next_key=None, **params):
        item = dict(id=key, action=dict(type=kind, **params), timeout_ms=10500, retry=0)
        if next_key:
            item["on_success"] = next_key
        nodes.append(item)

    def world(yes, no):
        return dict(
            code="return string.find(ctx.initial or '', 'br_screen=[world_hud]', 1, true) ~= nil",
            on_true=yes,
            on_false=no,
        )

    def require(key, var, value, msg, next_key):
        put(
            key,
            "assert",
            next_key,
            check="variable_contains",
            params={"key": var, "value": value},
            message=msg,
        )

    nodes[-1]["on_success"] = "initial_screen"
    put(
        "initial_screen", "shell", "from_world", command=READ, save_to="initial", fail_on_error=True
    )
    put("from_world", "condition", **world("open_map", "map_already_open"))
    require(
        "map_already_open",
        "initial",
        "br_screen=[map]",
        "Нужна карта без легенды или игровой интерфейс",
        "measure",
    )
    put("open_map", "tap", "open_delay", x=103, y=95)
    put("open_delay", "sleep", "measure", ms=660)
    put("measure", "shell", "verified", command=READ_MAP, save_to="position", fail_on_error=True)
    require(
        "verified",
        "position",
        "br_screen=[map_estimate]",
        "Позиция не подтверждена двумя кадрами карты",
        "coordinates",
    )
    require("coordinates", "position", "br_xy=", "Нет пары координат", "restore")
    put("restore", "condition", **world("close_map", "end"))
    put("close_map", "tap", "close_delay", x=1205, y=51)
    put("close_delay", "sleep", "read_back", ms=600)
    put("read_back", "shell", "check_back", command=READ, save_to="restored", fail_on_error=True)
    require(
        "check_back", "restored", "br_screen=[world_hud]", "Возврат в игру не подтверждён", "end"
    )
    nodes.append(end)
    return doc
