"""Passive ward checks using the existing BRV1 matcher and a private sandbox package.

No device I/O, installation, background process, health inference or user input.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import black_russia_mine_scripts as mine
from .black_russia_ward import _REFERENCES

_HAND = _REFERENCES["hand"][1]
WARD_TEMPLATES = {
    "ward_injury": ("253-status", _REFERENCES["injury"][1], _REFERENCES["ack"][1]),
    # Both buttons remain visible under the injury dialog. Require the generic
    # heading as well, stopping above the player name and below the world HUD.
    "ward_choice": (
        "254-injured",
        (714, 449, 1012, 481),
        _REFERENCES["icu"][1],
        _REFERENCES["wait"][1],
    ),
    "ward_room_view": (
        "255-hospital",
        _REFERENCES["near"][1],
        _REFERENCES["left"][1],
        _REFERENCES["right"][1],
    ),
    # The free-bed label can reappear at discharge. The arc crop restricts
    # this landmark to the observed pre-treatment appearance.
    "ward_free_prompt": ("1157b-bed16-before", (865, 427, 1318, 458), _HAND, (22, 160, 52, 224)),
    "ward_treatment_notice": ("275-bed-choice", (366, 235, 752, 259), (768, 235, 1219, 259), _HAND),
    "ward_discharge_notice": ("280-bed-state", (366, 235, 668, 259), (682, 235, 1004, 259), _HAND),
    "ward_room03_sign": ("1165-corridor-end", (1434, 414, 1500, 490), (1501, 427, 1606, 472)),
    "ward_lobby_sign": ("1172-lobby-end", (1550, 325, 1690, 482), (1540, 490, 1689, 625)),
    "ward_city_exit": ("1179-city-sign-end", (921, 524, 1275, 565), (944, 585, 1245, 646)),
}

SCREENS = {
    "ward_injury": "Сообщение о ранении",
    "ward_choice": "Выбор помощи",
    "ward_room_view": "Первый вид палаты",
    "ward_free_prompt": "Свободная койка и рука",
    "ward_treatment_notice": "Подсказка о полном курсе лечения",
    "ward_discharge_notice": "Сообщение о завершении лечения",
    "ward_room03_sign": "Табличка палаты 03",
    "ward_lobby_sign": "Указатель в холле",
    "ward_city_exit": "Подсказка выхода на улицу",
}


def ward_dag(screen: str, *, uid: int, table: int, build: int, agent_build: int) -> dict:
    """One read-only Studio DAG. Always require the isolated sandbox package."""
    if screen not in SCREENS or screen not in WARD_TEMPLATES:
        raise ValueError("Unknown ward screen")
    return mine._passive_dag(
        screen,
        title="Больница",
        caption=SCREENS[screen],
        uid=uid,
        table=table,
        build=build,
        agent_build=agent_build,
        sandbox=True,
    )


def export_sandbox(folder: Path, binding: dict, *, agent_build: int, include_mine=False):
    """Emit raw JSON graphs for a new private destination, without touching older profiles."""
    if folder.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Keep local installation bindings outside the checkout")
    if not isinstance(binding, dict) or set(binding) != {"uid", "table", "build"}:
        raise ValueError("Provide only uid, table and build")
    if type(include_mine) is not bool:
        raise ValueError("Explicitly select the optional mine profile")
    graphs = {key: ward_dag(key, **binding, agent_build=agent_build) for key in SCREENS}
    if include_mine:
        if graphs.keys() & mine.SCREENS.keys():
            raise ValueError("Duplicate sandbox screen")
        graphs.update(
            {
                key: mine.mine_dag(key, **binding, agent_build=agent_build, sandbox=True)
                for key in mine.SCREENS
            }
        )
    folder.mkdir(parents=True, exist_ok=False)
    for i, (key, graph) in enumerate(graphs.items(), 1):
        (folder / f"{i:02}-{key}.json").write_text(
            json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binding", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--agent-build", required=True, type=int)
    parser.add_argument("--include-mine", action="store_true")
    args = parser.parse_args()
    binding = json.loads(args.binding.read_text(encoding="utf-8-sig"))
    export_sandbox(
        args.output, binding, agent_build=args.agent_build, include_mine=args.include_mine
    )


if __name__ == "__main__":
    main()
