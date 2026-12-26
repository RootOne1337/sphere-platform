"""Generate individual on-demand Sphere scripts. No API connection or device I/O.

The renderer must be called with the current installation's numeric package UID and
verified VPN routing table. The result belongs to that private Sphere instance.
A native DAG can witness a GL surface, not prove that the world is playable.
"""

from __future__ import annotations

from .black_russia_xpath import PACKAGE, scoped_xpath

VERSION_CODE = 1641
AGENT = "com.sphereplatform.agent.ldplayer.debug"
OBSERVER = "com.sphereplatform.pilot.brqa"
# PackageManager's list filter is a substring search. Do not shadow OBSERVER.
SANDBOX = "com.sphereplatform.pilot.brsandbox20261226"
AGENT_BUILD = 10309
OBSERVER_BUILD = 10100
QA_OBSERVER_BUILD = 10101
QA_CLIENTS = {1641: "16.124.0", 1643: "16.124.2"}
REVISION = "Проверка совместимости до запуска. Требуется Sphere Agent 1.3.9-dev. Для кадров нужен Screen QA 1.1.0."
SURFACE = f"//*[@package='{PACKAGE}' and @resource-id='{PACKAGE}:id/jniactivity_gl_surface_view']"
MODES = {
    "check": (
        "01",
        "Проверить VPN игры",
        "Проверяет версию, UID, маршрут приложения и блокировки IPv4 и IPv6. Экран не меняется.",
    ),
    "surface": (
        "02",
        "Проверить окно игры",
        "Ищет игровую поверхность Android. Это промежуточный статус. Мир подтверждает визуальная проверка.",
    ),
    "open": (
        "03",
        "Открыть игру",
        "Открывает приложение и ждёт появления игрового окна. Никаких действий с аккаунтом.",
    ),
    "restart": (
        "04",
        "Перезапустить игру",
        "Завершает текущую сессию приложения только по запуску этого сценария. Повторно проверяет маршрут перед открытием.",
    ),
    "guest": (
        "05",
        "Выбрать «Я гость»",
        "Только открытая страница авторизации. Ищет уникальную кнопку гостя в WebView и ждёт её исчезновения. Создание персонажа не подтверждает.",
    ),
    "expired": (
        "06",
        "Закрыть истёкшую сессию",
        "Только при точном тексте ошибки «Ваша сессия устарела.». Другие ошибки оставляет оператору.",
    ),
    "auth": (
        "07",
        "Проверить страницу гостя",
        "Читает страницу и проверяет доступность гостевого входа. Кнопки не нажимает.",
    ),
}


def render(
    mode: str,
    *,
    uid: int,
    table: int,
    need_screen: bool = False,
    qa_build: int | None = None,
    sandbox: bool = False,
) -> dict:
    if (
        type(uid) is not int
        or type(table) is not int
        or not (10000 <= uid <= 99999 and 0 < table < 2**32)
    ):
        raise ValueError("Check locally observed application UID and VPN table")
    # Newer compatibility applies only to the passive Screen QA preflight.
    # Keep every existing script pinned to its original client and observer.
    if qa_build is not None and (
        mode != "check"
        or need_screen is not True
        or type(qa_build) is not int
        or qa_build not in QA_CLIENTS
    ):
        raise ValueError("Unsupported passive Screen QA profile")
    if type(sandbox) is not bool or (sandbox and qa_build is None):
        raise ValueError("Sandbox requires a passive Screen QA profile")
    observer_package = SANDBOX if sandbox else OBSERVER
    client = VERSION_CODE if qa_build is None else qa_build
    observer = OBSERVER_BUILD if qa_build is None else QA_OBSERVER_BUILD
    revision = REVISION if qa_build is None else REVISION.replace("1.1.0", "1.1.1")
    required = (
        "Для распознавания нужен Screen QA 1.1.0" if qa_build is None else "Нужен Screen QA 1.1.1"
    )
    if sandbox:
        revision = revision.replace("Screen QA", "Sandbox QA")
        required = "Нужен Sandbox QA 1.1.1 от 26.12.2026"
    number, title, about = MODES[mode]
    name = f"BR · {number} · {title}"
    nodes = []

    def node(key, action, *, ms=9000, **params):
        if nodes:
            nodes[-1]["on_success"] = key
        nodes.append(
            {"id": key, "action": {"type": action, **params}, "timeout_ms": ms, "retry": 0}
        )

    def read(key, command):
        node(key, "shell", command=command, save_to=key + "_value", fail_on_error=True)

    def verify(key, source, value, message, *, exact=False):
        node(
            key,
            "assert",
            check="variable_equals" if exact else "variable_contains",
            params={"key": source + "_value", "value": value},
            message=message,
        )

    def tunnel(p):
        read(p + "build", f"pm list packages -U --show-versioncode {PACKAGE}")
        verify(
            p + "known",
            p + "build",
            f"package:{PACKAGE} versionCode:{client} uid:{uid}",
            "Изменилась сборка или UID",
            exact=True,
        )
        read(p + "route", f"ip -4 route get 192.0.2.1 uid {uid}")
        verify(
            p + "tunnel",
            p + "route",
            f"dev tun0 table {table} ",
            "Маршрут игры вне проверенной таблицы VPN",
        )
        read(p + "rules", f"ip -4 route show table {table}")
        verify(p + "default", p + "rules", "default dev tun0 ", "Отсутствует маршрут через tun0")
        verify(p + "deny", p + "rules", "blackhole default", "Отсутствует блокировка обхода IPv4")
        read(p + "ipv6", "ip -6 route show table tun0")
        verify(
            p + "deny6", p + "ipv6", "unreachable default", "Нет запрета резервного маршрута IPv6"
        )

    def element(key, action, selector, wait):
        node(
            key,
            action,
            selector=selector,
            strategy="xpath",
            timeout_ms=wait,
            ms=wait + 9000,
            fail_if_not_found=True,
        )

    node("start", "start")
    # Never execute even a failing assertion on an older agent. Such builds
    # throw AssertionError outside the task's Exception handler and lose VPN.
    # Lua errors, in contrast, are contained by the existing task runner.
    read("agent_package", f"pm list packages --show-versioncode {AGENT}")
    node(
        "agent_supported",
        "lua",
        code=(
            f"if ctx.agent_package_value ~= 'package:{AGENT} versionCode:{AGENT_BUILD}' "
            "then error('Requires Sphere Agent 1.3.9-dev LDPlayer') end return true"
        ),
    )
    if need_screen:
        read("observer_package", f"pm list packages --show-versioncode {observer_package}")
        verify(
            "observer_supported",
            "observer_package",
            f"package:{observer_package} versionCode:{observer}",
            required,
            exact=True,
        )
    tunnel("pre_")
    if mode == "restart":
        node("stop_game", "stop_app", package=PACKAGE, delay_ms=500)
        tunnel("recheck_")
    if mode in {"open", "restart"}:
        node("open_game", "launch_app", package=PACKAGE, delay_ms=800, ms=16000)
    if mode in {"open", "restart", "surface"}:
        element("check_surface", "find_element", SURFACE, 22000 if mode != "surface" else 3500)
    if mode in {"auth", "guest", "expired"}:
        selector = scoped_xpath("dismiss_expired" if mode == "expired" else "guest")
        element("check_page", "find_element", selector, 3500)
        if mode != "auth":
            element("tap_once", "tap_element", selector, 1500)
            element("check_transition", "wait_for_element_gone", selector, 15000)
    node("end", "end")
    return dict(
        name=name,
        description=about
        + f" Проверка для одной установки {QA_CLIENTS[client]} и её VPN. При смене UID или таблицы заново проверьте привязку.",
        changelog=revision,
        dag=dict(name=name, version="1.0", entry_node="start", nodes=nodes, timeout_ms=150000),
    )
