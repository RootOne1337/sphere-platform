"""Bounded visual login for the saved guest. No new accounts, text or recovery daemon."""

from .black_russia_scripts import render
from .black_russia_visual import READ

MAX_SAMPLES = 14
POLL_MS = 3500


def saved_guest(*, uid: int, table: int):
    doc = render("check", uid=uid, table=table, need_screen=True)
    doc["name"] = doc["dag"]["name"] = "BR · 11 · Играть сохранённым гостем"
    doc["description"] = (
        "После открытия игры ждёт лобби и один раз нажимает «Играть». "
        "Если выбран «Вокзал» или «Последнее место», подтверждает видимую кнопку «Войти». "
        "Проверяет игровой интерфейс дважды с интервалом пять секунд. "
        "Требуется Screen QA 1.1.0. Создание аккаунта, ввод данных и перезапуск исключены."
    )
    doc["changelog"] = (
        "Системное уведомление может закрывать «Войти». Дождаться двух чистых кадров в пределах бюджета."
    )
    doc["dag"]["timeout_ms"] = 110000
    nodes = doc["dag"]["nodes"]
    end = nodes.pop()

    def put(node_id, kind, next_key=None, **args):
        d = dict(id=node_id, action=dict(type=kind, **args), timeout_ms=10500, retry=0)
        if next_key:
            d["on_success"] = next_key
        nodes.append(d)

    def branch(key, expr, yes, no):
        put(key, "condition", code="return " + expr, on_true=yes, on_false=no)

    def screen(name):
        return f"string.find(ctx.frame or '', 'br_screen=[{name}]', 1, true) ~= nil"

    def action(key, xy, success):
        x, y = (round(n * 2 / 3) for n in xy)
        put(key, "tap", success, x=x, y=y)

    nodes[-1]["on_success"] = "initial"
    put("initial", "set_variable", "reset_samples", key="played", value="0")
    put("reset_samples", "set_variable", "reset_notice", key="samples", value="0")
    put("reset_notice", "set_variable", "reset_winter", key="registration", value="0")
    put("reset_winter", "set_variable", "reset_spawn", key="winter", value="0")
    put("reset_spawn", "set_variable", "reset_event", key="spawned", value="0")
    put("reset_event", "set_variable", "count", key="dismissed", value="0")
    put("count", "increment_variable", "budget", key="samples", step=1)
    branch("budget", f"tonumber(ctx.samples) <= {MAX_SAMPLES}", "observe", "stop")
    put("observe", "shell", "is_world", command=READ, save_to="frame", fail_on_error=True)
    branch("is_world", screen("world_hud"), "settle", "is_lobby")
    put("settle", "sleep", "confirm", ms=5300)
    put("confirm", "shell", "stable", command=READ, save_to="frame", fail_on_error=True)
    branch("stable", screen("world_hud"), "end", "is_lobby")
    branch("is_lobby", screen("guest_lobby"), "first_play", "is_spawn")
    branch(
        "is_spawn",
        screen("spawn_station") + " or " + screen("spawn_last"),
        "first_spawn",
        "is_notice",
    )
    branch("first_spawn", "ctx.spawned == '0'", "enter_selected", "stop")
    action("enter_selected", (960, 980), "spawn_once")
    put("spawn_once", "set_variable", "wait", key="spawned", value="1")
    branch("first_play", "ctx.played == '0'", "play", "stop")
    action("play", (1603, 966), "played_once")
    put("played_once", "set_variable", "wait", key="played", value="1")
    for first, kind, field, other in (
        ("is_notice", "registration_notice", "registration", "is_winter"),
        ("is_winter", "winter_notice", "winter", "is_event"),
    ):
        branch(first, screen(kind), "limit_" + field, other)
        branch("limit_" + field, f"ctx.{field} == '0'", "close_" + field, "stop")
        action("close_" + field, (1894, 292), field + "_once")
        put(field + "_once", "set_variable", "wait", key=field, value="1")
    branch("is_event", screen("event_center"), "event_limit", "loading")
    branch("event_limit", "ctx.dismissed == '0'", "close_event", "stop")
    action("close_event", (1840, 57), "event_once")
    put("event_once", "set_variable", "wait", key="dismissed", value="1")
    branch(
        "loading",
        # A chain of short LDPlayer toasts can outlast the first device sample.
        # An occluded button consumes the ordinary sample budget without a tap.
        " or ".join(
            screen(s) for s in ("dim_or_transition", "unknown", "unstable", "spawn_pending")
        ),
        "wait",
        "stop",
    )
    put("wait", "sleep", "count", ms=POLL_MS)
    put(
        "stop",
        "assert",
        check="variable_equals",
        params={"key": "frame", "value": "no_match"},
        message="Вход не подтверждён. Проверьте экран. Повторного нажатия «Играть» не было.",
    )
    nodes.append(end)
    return doc


def workflow(restart_id, entry_id):
    """Definition only. Never starts or schedules the two steps."""
    from uuid import UUID

    first, second = str(UUID(restart_id)), str(UUID(entry_id))
    if first == second:
        raise ValueError("Distinct scripts required")
    steps = [
        dict(
            id="restart",
            name="Проверить VPN и перезапустить игру",
            type="execute_script",
            params={"script_id": first},
            on_success="enter",
            timeout_ms=160000,
            retries=0,
        ),
        dict(
            id="enter",
            name="Распознать «Играть» и дождаться игрового интерфейса",
            type="execute_script",
            params={"script_id": second},
            timeout_ms=125000,
            retries=0,
        ),
    ]
    return dict(
        name="BR · Перезайти за сохранённого гостя",
        steps=steps,
        description="Разовый запуск на выбранном устройстве. Игра будет закрыта и открыта заново. "
        "Без регистрации, перехвата ошибок и повторного запуска. Требуется модуль Screen QA.",
        global_timeout_ms=300000,
        max_retries=0,
        tags=["BR", "16.124.0", "QA"],
    )
