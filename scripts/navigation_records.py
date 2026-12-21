"""Build the navigation register from tracked reports, or find a report offline."""

from __future__ import annotations

import argparse
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = Path("labs/navigation/records")
NAME = re.compile(r"(NAV-(\d{8})-\d{3})-[a-z0-9-]+\.md")


@dataclass(frozen=True)
class Record:
    key: str
    day: str
    title: str
    priority: str
    path: Path
    text: str


def parse(path: Path) -> Record:
    match = NAME.fullmatch(path.name)
    if not match:
        raise ValueError(f"{path.name}: expected NAV-YYYYMMDD-NNN-topic.md")
    key, date = match.groups()
    day = datetime.strptime(date, "%Y%m%d").date().isoformat()
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    prefix = f"# {key} · "
    if not lines or not lines[0].startswith(prefix) or not lines[0][len(prefix) :].strip():
        raise ValueError(f"{path.name}: missing title or mismatched record ID")
    priority = re.findall(r"\bP[1-5]\b", "\n".join(lines[1:3]))
    if len(priority) != 1:
        raise ValueError(f"{path.name}: expected one retention class in the header")
    return Record(key, day, lines[0][len(prefix) :].strip(), priority[0], path, text)


def records(root: Path = ROOT) -> list[Record]:
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--", FOLDER.as_posix() + "/*.md"], cwd=root
    )
    files = [root / p.decode() for p in paths.split(b"\0") if p]
    return [parse(p) for p in files if p.name != "INDEX.md"]


def render(entries: list[Record]) -> str:
    if not entries or len({r.key for r in entries}) != len(entries):
        raise ValueError("Empty catalog or duplicate navigation ID")
    lines = [
        "# Протоколы Sphere Navigation",
        "",
        "[Обзор и результаты](../README.md) · [Правила хранения](NAV-20261219-001-storage.md)",
        "",
        "Отчёты сгруппированы по дате. Внутри дня более поздние номера идут первыми. "
        "Класс P1 означает постоянное хранение.",
        "",
        "Из корня репозитория можно найти документы по всем словам запроса.",
        "",
        "```console",
        'python scripts/navigation_records.py --find "ноч туман"',
        "```",
    ]
    day = None
    for report in sorted(entries, key=lambda x: x.key, reverse=True):
        if report.day != day:
            day = report.day
            lines += ["", f"## {day}", "", "| Номер | Хранение | Тема |", "| --- | --- | --- |"]
        title = report.title.replace("|", r"\|")
        lines.append(f"| [{report.key}]({report.path.name}) | {report.priority} | {title} |")
    return "\n".join(lines) + "\n"


def search(entries: list[Record], query: str) -> list[Record]:
    terms = set(query.casefold().split())
    if not terms:
        raise ValueError("Empty search query")
    matches = [r for r in entries if all(t in r.text.casefold() for t in terms)]
    return sorted(
        matches, key=lambda r: (sum(t in r.title.casefold() for t in terms), r.key), reverse=True
    )


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group()
    action.add_argument("--find", help="Case-insensitive fragments separated by spaces")
    action.add_argument(
        "--write-index", action="store_true", help="Rebuild the tracked Markdown register"
    )
    options = cli.parse_args()
    file = ROOT / FOLDER / "INDEX.md"
    try:
        entries = records()
        content = render(entries)
        if options.find is not None:
            hits = search(entries, options.find)
            for record in hits:
                print(
                    f"{record.key} · {record.title}\n  {record.path.relative_to(ROOT).as_posix()}"
                )
            if not hits:
                print("Нет совпадений по всем словам запроса.")
            return 0
        if options.write_index:
            file.write_text(content, encoding="utf-8", newline="\n")
        elif not file.exists() or file.read_text(encoding="utf-8") != content:
            cli.error("Outdated navigation index. Stage reports and run with --write-index.")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        cli.error(str(error))
    print(f"{len(entries)} navigation records verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
