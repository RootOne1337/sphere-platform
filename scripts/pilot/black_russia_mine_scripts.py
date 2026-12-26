"""Compile passive mine-screen checks for the existing Sphere Studio DAG 1.0.

Each exported JSON is one on-demand assertion against a locally provisioned
Screen QA BRV1 bank. This module never executes or publishes the graph.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import black_russia_mine_ui as ui
from . import black_russia_settlement as closeout
from .black_russia_meter import _MARKERS
from .black_russia_scripts import AGENT_BUILD, OBSERVER, QA_CLIENTS, SANDBOX, SURFACE, render
from .black_russia_visual import READ

# Only generic artwork. No name line, balance, variable weight or target location.
# The BRV1 matcher can identify static surfaces. Dynamic readings remain on the host.
MINE_TEMPLATES = {
    **{
        f"mine_{key}": (d.source, ui._TITLE, d.text, d.tail, d.button)
        for key, d in ui._DIALOGS.items()
    },
    **{f"mine_{key}": (stem, ui._HEADER, ui._TASK, ui._MIC) for key, stem in ui._TASKS.items()},
    "mine_digging": ("1040-spot-end", ui._HEADER, ui._TASK, ui._DIG),
    "mine_meter_visible": ("1041-metal-end", *_MARKERS),
    "mine_leave_offer": ("1153-offer-end", *closeout._OFFER),
    "mine_statement_visible": ("1154-leave-later", closeout._PREFIX, (834, 994, 940, 1028)),
}

SCREENS = {
    "mine_foreman": "Предложение экскурсии",
    "mine_tour_locker": "Обучение · Раздевалка",
    "mine_tour_dig": "Обучение · Добыча",
    "mine_tour_belt": "Обучение · Лента",
    "mine_take_shift": "Предложение начать смену",
    "mine_locker": "Задание переодеться",
    "mine_find_ore": "Задание добыть руду",
    "mine_digging": "Карточка раскопки",
    "mine_meter_visible": "Окно шкалы",
    "mine_carry": "Задание сдать руду",
    "mine_receipt": "Первая приёмка",
    "mine_leave_offer": "Предложение завершить смену",
    "mine_statement_visible": "Уведомление о расчёте",
}


def mine_dag(
    screen: str, *, uid: int, table: int, build: int, agent_build: int, sandbox: bool = False
) -> dict:
    """Return a raw importable DAG. Both the binding and installed builds are local inputs."""
    if screen not in SCREENS or screen not in MINE_TEMPLATES:
        raise ValueError("Unknown mine screen")
    return _passive_dag(
        screen,
        title="Шахта",
        caption=SCREENS[screen],
        uid=uid,
        table=table,
        build=build,
        agent_build=agent_build,
        sandbox=sandbox,
    )


def _passive_dag(
    screen: str,
    *,
    title: str,
    caption: str,
    uid: int,
    table: int,
    build: int,
    agent_build: int,
    sandbox: bool,
) -> dict:
    """Keep the package preflight and its instrumentation component in lockstep."""
    if type(agent_build) is not int or agent_build != AGENT_BUILD:
        raise ValueError("Requires Sphere Agent 1.3.9-dev LDPlayer")
    if build is None:
        raise ValueError("Missing game build")
    dag = render("check", uid=uid, table=table, need_screen=True, qa_build=build, sandbox=sandbox)[
        "dag"
    ]
    command = f"am instrument -w {SANDBOX}/{OBSERVER}.Observer" if sandbox else READ
    dag.update(
        name=f"BR · {title} · {caption}",
        description=(
            f"Разовая проверка двух кадров в версии {QA_CLIENTS[build]} при 1920×1080. "
            "Требуется Screen QA 1.1.1 с локальным профилем шахты. Без ввода. "
            "Подтверждает только видимость экрана. Не измеряет шкалу и не проверяет сумму выплаты."
        ),
        timeout_ms=90000,
    )
    if sandbox:
        dag["name"] = f"Sandbox QA · {title} · {caption}"
        dag["description"] = (
            f"Два кадра версии {QA_CLIENTS[build]} при 1920×1080. "
            "Нужен отдельный Sandbox QA от 26.12.2026 с соответствующим профилем. "
            "Проверяется только видимость экрана, без ввода и подтверждения игровых событий."
        )
    nodes = dag["nodes"]
    end = nodes.pop()

    def add(key, kind, timeout, **fields):
        nodes[-1]["on_success"] = key
        nodes.append(
            {"id": key, "action": {"type": kind, **fields}, "timeout_ms": timeout, "retry": 0}
        )

    add(
        "game_surface",
        "find_element",
        12500,
        selector=SURFACE,
        strategy="xpath",
        timeout_ms=3500,
        fail_if_not_found=True,
    )
    add("observe", "shell", 10500, command=command, save_to="screen_result", fail_on_error=True)
    add(
        "verify",
        "assert",
        2000,
        check="variable_contains",
        params={"key": "screen_result", "value": f"br_screen=[{screen}]"},
        message="Нужный экран не подтверждён двумя кадрами"
        if sandbox
        else "Нужный экран шахты не подтверждён двумя кадрами",
    )
    nodes[-1]["on_success"] = end["id"]
    nodes.append(end)
    # Studio's canvas serializer and DAGScript emit explicit null edges.
    for node in nodes:
        node.setdefault("on_success", None)
        node.setdefault("on_failure", None)
    return dag


def export_checks(folder: Path, binding: dict, *, agent_build: int):
    """Write only importable DAGs to a new private directory outside the checkout."""
    if folder.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep local installation bindings outside the checkout")
    if not isinstance(binding, dict) or set(binding) != {"uid", "table", "build"}:
        raise ValueError("Provide only uid, table and build")
    graphs = [mine_dag(screen, **binding, agent_build=agent_build) for screen in SCREENS]
    folder.mkdir(parents=True, exist_ok=False)
    for i, (screen, dag) in enumerate(zip(SCREENS, graphs, strict=True), 1):
        (folder / f"{i:02}-{screen}.json").write_text(
            json.dumps(dag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binding", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--agent-build", required=True, type=int)
    args = parser.parse_args()
    binding = json.loads(args.binding.read_text(encoding="utf-8-sig"))
    export_checks(args.output, binding, agent_build=args.agent_build)


if __name__ == "__main__":
    main()
