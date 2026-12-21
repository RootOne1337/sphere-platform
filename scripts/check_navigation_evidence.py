"""Verify the frozen 0.22.0 measurements from a checkout. No runtime, network or GPU."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "labs/navigation/results"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def load(root: Path, name: str, expected: str | None = None) -> dict:
    file = root / f"summary-{name}.json"
    raw = file.read_bytes()
    if expected is not None:
        # The original Windows recorder hashed CRLF. Git archives may contain LF.
        recorded = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        require(hashlib.sha256(recorded).hexdigest() == expected, f"{file.name}: SHA-256 mismatch")
    return json.loads(raw)


def trials(root: Path, tag: str, source: dict) -> tuple[dict, set]:
    grade = load(root, "sa-paired-" + tag, source["grade"])
    load(root, "registered-" + tag, grade["registration"])
    rows = load(root, "sa-global-" + tag, source["cases"])["trials"]
    by_id = {row["id"]: row for row in rows}
    missed = set(grade["acquisitionFailures"])
    require(len(rows) == len(by_id) == 96 and missed.issubset(by_id), f"{tag}: incomplete cohort")
    for key, row in by_id.items():
        accurate = row["accepted"] and 0 <= row["error"] <= 2 and 0 <= row["degrees"] <= 5
        timely = accurate and 0 <= row["combined"] <= 10
        require(
            accurate is row["accurate"] and timely is row["onTime"], f"{key}: inconsistent grade"
        )
    return by_id, missed


def survey(root: Path) -> dict:
    report = load(root, "sa-survey-visible")
    rows = report["rows"]
    indexed = {r["id"]: r for r in rows}
    require(
        len(indexed) == len(rows) == len({r["packet"] for r in rows}) == 288,
        "duplicate or missing view",
    )
    for cohort in ("range", "factor", "season"):
        left = f"single-{cohort}-a"
        right = f"visible-{cohort}-a"
        before, failed = trials(root, left, report["sources"][left])
        after, missed = trials(root, right, report["sources"][right])
        keys = {f"{cohort}-{slot}-{i:02d}" for slot in "abcd" for i in range(24)}
        require(
            before.keys() == after.keys() == keys and failed == missed, f"{cohort}: cohort changed"
        )
        for key in keys:
            old, new, result = before[key], after[key], indexed[key]
            require(old["packet"] == new["packet"] == result["packet"], f"{key}: input changed")
            acquired = key not in failed
            checks = {
                "acquired": acquired,
                "site": cohort + "-" + key[-2:],
                "before": acquired and old["onTime"],
                "after": acquired and new["onTime"],
                "wrong": acquired and new["accepted"] and not new["accurate"],
                "late": acquired and new["accurate"] and not new["onTime"],
                "seconds": new["combined"],
                "distance": new.get("error"),
                "heading": new.get("degrees"),
            }
            require(
                all(result[k] == value for k, value in checks.items()), f"{key}: incorrect summary"
            )
    score = report["score"]
    sites = {r["site"] for r in rows}
    require(
        score["total"] == len(rows) and score["sites"] == len(sites) == 72, "denominator changed"
    )
    for phase in ("before", "after"):
        counts = Counter(r["site"] for r in rows if r[phase])
        expected = {
            "onTime": sum(counts.values()),
            "always": sum(n == 4 for n in counts.values()),
            "never": sorted(sites - counts.keys()),
        }
        require(score[phase] == expected, f"{phase}: site totals changed")
    for name, select in (
        ("issues", lambda r: not r["acquired"]),
        ("gained", lambda r: r["after"] and not r["before"]),
        ("lost", lambda r: r["before"] and not r["after"]),
    ):
        require(score[name] == [r["id"] for r in rows if select(r)], f"wrong {name}")
    for key in ("wrong", "late"):
        require(score[key] == sum(r[key] for r in rows), f"incorrect {key} count")
    return {
        "views": len(rows),
        "before": score["before"]["onTime"],
        "after": score["after"]["onTime"],
        "capture_failures": len(score["issues"]),
        "refused": sum(
            r["acquired"] and not r["after"] and not r["wrong"] and not r["late"] for r in rows
        ),
        "wrong": score["wrong"],
        "late": score["late"],
    }


def recordings(root: Path) -> dict:
    openings = load(root, "sa-opening-settle-b")
    rows = openings["observations"]
    require(openings["permitMotion"] is False, "Android opening is replay only")
    require(
        len(rows) == openings["count"] == len({r["source"] for r in rows}) == 21, "opening count"
    )
    require({r["index"] for r in rows} == set(range(21)), "opening IDs")
    selected = {r["index"] for r in rows if r["confirmed"]}
    require(
        len(selected) == openings["confirmed"] == openings["timely"] == 8,
        "selected openings changed",
    )
    for row in rows:
        if row["confirmed"]:
            require(row["timely"] and 0 <= row["elapsed"] <= 10, "opening exceeds budget")
        else:
            require(not row["timely"] and row["reason"] == "short turn", "unclassified opening")
    totals = {}
    verified = {}
    for trial in ("initial", "guard-a"):
        replay = load(root, "sa-android-follow-" + trial)
        clips = replay["clips"]
        require(replay["permitMotion"] is False, f"{trial}: not a replay")
        require(
            len(clips) == len(selected) and {c["index"] for c in clips} == selected,
            "different recordings",
        )
        frames = {c["index"]: c["stats"]["total"] for c in clips}
        require(not totals or totals == frames, "different observation counts")
        totals = frames
        require(
            all(0 <= c["stats"]["verified"] <= frames[c["index"]] for c in clips),
            "invalid observation count",
        )
        verified[trial] = sum(c["stats"]["verified"] for c in clips)
    return {
        "openings": len(rows),
        "confirmed": len(selected),
        "observations": sum(totals.values()),
        "before": verified["initial"],
        "after": verified["guard-a"],
    }


def trip(data: dict) -> dict:
    goals, visits, bike = data["requested"], data["visits"], data["bike"]
    name = data["name"]
    require(data["setup"]["mode"] == "walk-ride-walk" and len(goals) == 11, f"{name}: wrong route")
    require(data["approach"]["onFoot"] and bike["seated"], f"{name}: incomplete approach or mount")
    require(0 < data["timeToFix"] <= data["commandToMove"] <= data["duration"], f"{name}: timing")
    require(
        [v["point"] for v in visits] == goals[:-1][: len(visits)],
        f"{name}: unexpected waypoint order",
    )
    times = [0, *(v["second"] for v in visits), data["duration"]]
    require(all(a < b for a, b in zip(times, times[1:])), f"{name}: non-monotone times")
    vision = bike["vision"]
    require(0 < vision["valid"] <= vision["samples"] == bike["updates"], f"{name}: observations")
    if data["arrived"]:
        require(
            data["reason"] == "arrived" and bike["arrived"] and len(visits) == 10,
            f"{name}: false arrival",
        )
        require(
            data["departure"]["onFoot"] and 0 <= data["departure"]["finish"] < 1, f"{name}: finish"
        )
    else:
        require(
            data["reason"] == "lost camera" and not bike["arrived"] and not visits,
            f"{name}: expected the recorded night loss before waypoint 1",
        )
    require(math.isfinite(bike["travel"]) and bike["travel"] > 0, f"{name}: distance")
    return {
        "arrived": data["arrived"],
        "visited": len(visits),
        "travel_m": bike["travel"],
        "finish_m": data.get("departure", {}).get("finish"),
        "first_step_s": data["commandToMove"],
    }


def verify(root: Path = RESULTS) -> dict:
    walk = load(root, "sa-walk-town")
    require(
        walk["arrived"] and walk["visited"] == walk["requested"] == len(walk["goals"]) == 9,
        "walk goals",
    )
    require(
        walk["travelMetres"] >= 1200 and walk["verifiedPavement"] is False, "walk scope changed"
    )
    rides = {
        key: trip(load(root, "sa-delivery-" + key)) for key in ("northexit", "steppe", "nightview")
    }
    require(
        [t["arrived"] for t in rides.values()] == [True, True, False], "unexpected trip outcomes"
    )
    return {
        "offline_views": survey(root),
        "android_replay": recordings(root),
        "offline_rides": rides,
        "offline_walk_m": walk["travelMetres"],
        "verified_pavement": walk["verifiedPavement"],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(verify(), indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"Invalid navigation evidence: {error}", file=sys.stderr)
        sys.exit(1)
