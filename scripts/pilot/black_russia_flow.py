"""State-driven, operator-invoked steps for a single local game test.

No unattended loop. A complete run stops at the first uncertain action. Native
WebView actions require both the calibrated visual page and a fresh hierarchy.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

import cv2
import numpy as np

from .black_russia_map import FullMap
from .black_russia_prologue import Live, guarded_route
from .black_russia_screens import Screens
from .black_russia_session import BOOT, BindingError, BoundDevice, bind
from .black_russia_xpath import PACKAGE, inspect_tree

BUILDS = frozenset({1641, 1643})
ACTIVITY = f"{PACKAGE}/com.blackhub.bronline.game.core.JNIActivity"
REST = {"unknown", "dim_or_transition"}
STOP = {
    "disconnected_banner",
    "ambiguous_overlay",
    "other_quest_menu",
    "quest_selection_unclear",
    "content_patch_required",
    "launcher_update_required",
    "store_247",
}
SCREEN_SIZE = (1080, 1920)
Bounds = tuple[int, int, int, int]


class Halt(Exception):
    """Safe, machine-readable stop. Never include captured application text."""


@dataclass(frozen=True)
class Seen:
    state: str
    bounds: Bounds | None = None

    def center(self):
        if not self.bounds:
            raise Halt("missing_unique_button")
        x, y, X, Y = self.bounds
        if not (0 <= x < X <= 1920 and 0 <= y < Y <= 1080):
            raise Halt("outside_screen")
        return (x + X) // 2, (y + Y) // 2


def auth(state, xml):
    required = {
        "auth_page": ("guest_option_visible", "guest"),
        "expired_page": ("session_expired", "dismiss_expired"),
    }
    expected, key = required[state]
    parsed = inspect_tree(xml)
    if parsed["state"] != expected:
        return Seen("auth_unresolved")
    return Seen(expected, tuple(parsed["controls"][key]["bounds"]))


def verify_route(lines, uid, table, *, focus, build=1641):
    packages = [s for s in lines.splitlines() if s.startswith(f"package:{PACKAGE} ")]
    if build not in BUILDS or packages != [f"package:{PACKAGE} versionCode:{build} uid:{uid}"]:
        raise Halt("build_or_uid_changed")
    if len(re.findall(rf"\bdev tun0 table {table}\b", lines)) != 1 or not guarded_route(
        lines, lines, lines
    ):
        raise Halt("unverified_vpn")
    if focus:
        current = [s for s in lines.splitlines() if "mCurrentFocus=Window" in s]
        if len(current) != 1 or f" u0 {PACKAGE}/" not in current[0]:
            raise Halt("focus_changed")


class Game(Live):
    def __init__(self, adb: str, serial: str | BoundDevice, root: Path):
        self.binding = serial if isinstance(serial, BoundDevice) else None
        super().__init__(adb, serial, root / "references")
        self.folder = root / "flow-01"
        self.screens = Screens(self.folder, self)
        self.map = FullMap(self.folder, root / "client-16.124.0" / "jsons" / "client-jsons.zip")
        self.uid, self.table, self.build = self.resolve()

    def resolve(self):
        p = self.shell(f"pm list packages -U --show-versioncode {PACKAGE}")
        found = re.fullmatch(r"package:com\.br\.top versionCode:(\d{4}) uid:(\d{5})", p)
        if (
            not found
            or int(found[1]) not in BUILDS
            or self.shell("wm size") != "Physical size: 1920x1080"
        ):
            raise Halt("build_or_resolution")
        build, uid = int(found[1]), int(found[2])
        route = self.shell(f"ip -4 route get 192.0.2.1 uid {uid}")
        found = re.search(r"\bdev tun0 table ([0-9]+)\b", route)
        if not found:
            raise Halt("vpn_route_not_found")
        return uid, int(found[1]), build

    def guard(self, *, focus=True):
        commands = [
            f"pm list packages -U --show-versioncode {PACKAGE}",
            f"ip -4 route get 192.0.2.1 uid {self.uid}",
            f"ip -4 route show table {self.table}",
            "ip -6 route show table tun0 | grep default",
        ]
        if focus:
            commands.append("dumpsys -t 4 window | grep 'mCurrentFocus=Window'")
        if self.binding:
            commands.insert(0, BOOT)
        raw = self.shell("; ".join(commands)).replace("\r", "") + "\n"
        if self.binding:
            boot, _, raw = raw.partition("\n")
            self.binding.verify(boot)
        verify_route(raw, self.uid, self.table, focus=focus, build=self.build)

    def launch(self, restart=False):
        self.guard(focus=False)
        component = self.shell(
            f"cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {PACKAGE}"
        )
        if component.splitlines()[-1:] != [ACTIVITY]:
            raise Halt("unrecognised_launcher")
        if restart:
            self.guard(focus=False)
            self.shell(f"am force-stop {PACKAGE}")
        self.guard(focus=False)
        reply = self.shell(
            f"am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -n {ACTIVITY}"
        )
        if "Error" in reply or "Exception" in reply:
            raise Halt("launch_failed")

    def snapshot(self):
        self.guard()
        raw = self.read("exec-out", "screencap", "-p")
        if not raw.startswith(b"\x89PNG") or len(raw) > 16 * 1024 * 1024:
            raise Halt("invalid_frame")
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape != (*SCREEN_SIZE, 3):
            raise Halt("screen_geometry")
        return image

    def tree(self):
        self.guard()
        name = "/data/local/tmp/sphere-observe-" + secrets.token_hex(8) + ".xml"
        try:
            if "dumped to" not in self.shell("uiautomator dump " + name):
                raise Halt("missing_tree")
            data = self.read("exec-out", "cat", name)
            self.guard()
            return data
        finally:
            self.shell("rm -f " + name)

    def see(self):
        image = self.snapshot()
        state = self.screens.classify(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        if state in {"auth_page", "expired_page"}:
            return auth(state, self.tree())
        return Seen(state)

    def press(self, xy):
        self.tap(*xy)


@dataclass(frozen=True)
class Rule:
    point: tuple[int, int] | None
    targets: frozenset[str]
    wait: float = 12.0
    allowed_visits: int = 1


def rule(xy, *targets, wait=12.0, visits=1):
    return Rule(xy, frozenset(targets), wait, visits)


WORLD = {
    "world_hud",
    "event_center",
    "registration_notice",
    "winter_notice",
    "pass_offer",
    "kiosk_empty",
}
PROLOGUE = {"tutorial_visible", "quest_restart_selected", "quest_stop_selected"}
ENTRANCE = {
    "guest_option_visible": rule(
        None,
        "session_expired",
        "create_guest",
        "starter_skin",
        "guest_lobby",
        *PROLOGUE,
        *WORLD,
        wait=90,
        visits=2,
    ),
    "session_expired": rule(None, "guest_option_visible", "guest_lobby", wait=35),
    "create_guest": rule((962, 715), "starter_skin", *WORLD, *PROLOGUE, wait=100),
    "starter_skin": rule((1480, 1004), *WORLD, *PROLOGUE, wait=120),
    "guest_lobby": rule((1603, 966), "spawn_station", "spawn_last", *WORLD, *PROLOGUE, wait=120),
    "spawn_station": rule((960, 980), *WORLD, *PROLOGUE, wait=100),
    "spawn_last": rule((960, 980), *WORLD, *PROLOGUE, wait=100),
    "tutorial_visible": rule((1851, 67), "quest_restart_selected", "quest_stop_selected"),
    "quest_restart_selected": rule((917, 547), "quest_stop_selected"),
    "quest_stop_selected": rule((822, 633), *WORLD, wait=105),
    "event_center": rule((1840, 57), *sorted(WORLD - {"event_center"}), wait=35),
    "pass_offer": rule((1841, 56), *sorted(WORLD - {"pass_offer"}), wait=35),
    "kiosk_empty": rule((1440, 308), *sorted(WORLD - {"kiosk_empty"}), wait=35),
    "registration_notice": rule((1894, 292), *sorted(WORLD - {"registration_notice"}), wait=45),
    "winter_notice": rule((1894, 292), *sorted(WORLD - {"winter_notice"}), wait=45),
}
NEW_PLAYER = {"guest_option_visible", "session_expired", "create_guest", "starter_skin"}


def enter(
    device,
    *,
    guest=False,
    create=False,
    exit_prologue=False,
    timeout=240.0,
    clock=time.monotonic,
    pause=time.sleep,
):
    """Stop when the playable HUD has persisted, or after one bounded path.

    A guest retry is allowed only after the precise stale-session error has
    actually been closed. A second stale-session error ends this run.
    """
    trace = []
    actions = []
    start = clock()
    deadline = start + timeout
    step_end = deadline
    last = None
    stable_since = start
    count = 0
    expected = None
    pending = None
    answer = {"outcome": "timeout", "observed": trace, "actions": actions}
    while clock() < min(deadline, step_end):
        obs = device.see()
        now = clock()
        state = obs.state
        if now >= min(deadline, step_end):
            break
        if obs != last:
            stable_since = now
            count = 0
            last = obs
            if not trace or trace[-1] != state:
                trace.append(state)
        count += 1
        if state in STOP:
            answer["outcome"] = state
            break
        if state in REST or state == pending:
            pause(0.65)
            continue
        if expected and state not in expected:
            answer["outcome"] = "unexpected_screen"
            break
        if state == "world_hud":
            # Never mistake a few frames during a cut-scene for a successful login.
            if count >= 4 and now - stable_since >= (12 if actions else 7):
                answer["outcome"] = "world_ready"
                break
            pause(0.8)
            continue
        if state not in ENTRANCE:
            answer["outcome"] = "operator_required"
            break
        if (state in NEW_PLAYER and not guest) or (
            state in {"create_guest", "starter_skin"} and not create
        ):
            answer["outcome"] = "guest_decision_required"
            break
        if state in PROLOGUE and not exit_prologue:
            answer["outcome"] = "prologue_decision_required"
            break
        req = ENTRANCE[state]
        if actions.count(state) >= req.allowed_visits or (
            state == "guest_option_visible"
            and state in actions
            and actions[-1] != "session_expired"
        ):
            answer["outcome"] = "no_repeat"
            break
        wait = 3.0 if state in {"registration_notice", "winter_notice"} else 0.35
        if count < 2 or now - stable_since < wait:
            pause(0.4)
            continue
        if len(actions) >= 12:
            answer["outcome"] = "step_limit"
            break
        point = req.point or obs.center()
        device.press(point)
        actions.append(state)
        pending = state
        expected = req.targets
        step_end = clock() + req.wait
        pause(0.55)
    answer["seconds"] = round(clock() - start, 2)
    return answer


# Only transitions whose destination was captured. A catalog entry is not
# permission to press it. Currency, rewards, trading and identity settings
# intentionally have no input binding.
SETTINGS = {
    "personal",
    "winter",
    "audio",
    "audio_more",
    "graphics",
    "graphics_more",
    "controls",
    "controls_more",
    "controls_last",
    "controls_scroll",
    "graphics_scroll_1",
    "graphics_scroll_2",
    "graphics_scroll_3",
}
PHONE_GUIDES = {"phone_guide_profile", "phone_guide_side", "phone_guide_nav"}


def routes():
    routes = {
        "phone": {"world_hud": rule((1851, 66), "phone", "phone_more", *PHONE_GUIDES)},
        "inventory": {"world_hud": rule((1736, 66), "inventory")},
        "statistics": {"inventory": rule((161, 406), "statistics")},
        "map": {"world_hud": rule((154, 143), "map", "map_guide")},
        "dismiss-guide": {
            **{k: rule((1646, 247), "phone") for k in PHONE_GUIDES},
            "map_guide": rule((1759, 190), "map"),
        },
        "dismiss-notice": {k: ENTRANCE[k] for k in WORLD - {"world_hud"}},
        "preferences": {k: rule((1793, 623), "phone_preferences") for k in ("phone", "phone_more")},
        "settings": {"phone_preferences": rule((391, 681), "personal")},
        "gps": {"phone": rule((975, 728), "gps")},
        "chat": {"world_hud": rule((512, 214), "keyboard")},
        "legend": {"map": rule((119, 71), "map_legend"), "map_legend": rule((119, 71), "map")},
        "close": {
            "map": rule((1807, 76), "world_hud", "winter_notice", "registration_notice"),
            "inventory": rule((1751, 51), "world_hud", "registration_notice"),
            "statistics": rule((959, 925), "world_hud", "inventory"),
            "gps": rule((1095, 996), "world_hud"),
            "menu": rule((1094, 995), "world_hud", "registration_notice", "winter_notice"),
            **{
                k: rule((1792, 31), "world_hud", "winter_notice", "registration_notice")
                for k in SETTINGS | {"phone", "phone_more", "phone_preferences"}
            },
        },
    }
    for key, y, targets in [
        ("personal", 501, {"personal"}),
        ("winter", 592, {"winter"}),
        ("audio", 680, {"audio", "audio_more"}),
        (
            "graphics",
            771,
            {
                "graphics",
                "graphics_more",
                "graphics_scroll_1",
                "graphics_scroll_2",
                "graphics_scroll_3",
            },
        ),
        ("controls", 858, {"controls", "controls_more", "controls_last", "controls_scroll"}),
    ]:
        routes[key] = {k: rule((434, y), *targets) for k in SETTINGS - targets}
    return routes


ROUTES = routes()


def do_step(device, name, *, clock=time.monotonic, pause=time.sleep):
    current = device.see()
    req = ROUTES[name].get(current.state)
    if req is None:
        raise Halt("wrong_source_for_" + name)
    pause(0.3)
    if device.see() != current:
        raise Halt("unstable_before_" + name)
    device.press(req.point)
    end = clock() + req.wait
    previous = None
    while clock() < end:
        pause(0.4)
        after = device.see().state
        if after in req.targets:
            if after == previous:
                return after
        elif after not in REST | {current.state}:
            raise Halt("unexpected_after_" + name)
        previous = after
    raise Halt("unverified_after_" + name)


def consistent_map(first, second):
    if not first["valid"] or not second["valid"] or first["screen"] != second["screen"]:
        raise Halt("unverified_map")
    if (
        np.linalg.norm(np.subtract(first["xy"], second["xy"])) > 4.0
        or np.linalg.norm(np.subtract(first["player_px"], second["player_px"])) > 3.0
        or abs(first["px_per_m"] / second["px_per_m"] - 1) > 0.01
    ):
        raise Halt("moving_map")
    if ("marker_xy" in first) != ("marker_xy" in second):
        raise Halt("changing_marker")
    if (
        "marker_xy" in first
        and np.linalg.norm(np.subtract(first["marker_xy"], second["marker_xy"])) > 4
    ):
        raise Halt("moving_marker")
    return second


def locate(device):
    data = []
    for _ in range(2):
        im = device.snapshot()
        if device.screens.classify(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)) != "map":
            raise Halt("open_full_map_first")
        data.append(device.map.estimate(im))
    return consistent_map(*data)


def destination(map_data, target):
    if not map_data["valid"] or map_data["screen"] != "map_open":
        raise Halt("map_already_marked_or_invalid")
    if not target or len(target) != 2 or not all(-4000 < v < 4000 for v in target):
        raise Halt("supply_visible_target")
    dx, dy = np.subtract(target, map_data["xy"]) * map_data["px_per_m"]
    u, v = map_data["player_px"]
    x, y = round(float(u + dx)), round(float(v - dy))
    if not (110 <= x < 1780 and 160 <= y < 940) or np.hypot(dx, dy) < 50:
        raise Halt("target_outside_safe_area")
    return x, y


def mark(device, target, track=False):
    pos = locate(device)
    xy = destination(pos, target)
    device.press(xy)
    time.sleep(0.85)
    here = locate(device)

    def matches(state):
        return (
            here["screen"] == state
            and "marker_xy" in here
            and np.linalg.norm(np.subtract(here["marker_xy"], target)) <= 6.0
        )

    if not matches("map_pending"):
        raise Halt("marker_not_confirmed")
    if track:
        device.press((1554, 991))
        time.sleep(0.85)
        here = locate(device)
        if not matches("map_tracking"):
            raise Halt("tracking_not_confirmed")
    return here


def key_position(character):
    if character == "/":
        return (96, 1032)
    for i, letters in enumerate(("qwertyuiop", "asdfghjkl", "zxcvbnm")):
        if character in letters:
            return ((96, 192, 384)[i] + 192 * letters.index(character), 737 + 99 * i)
    raise Halt("unexpected_command_key")


def exact_line(gray, reference):
    ink = gray[602:670, 12:1904] > 208
    if reference is None:
        return not ink[:, 14:].any()
    gold = reference[602:670, 12:1904] > 208
    if gold.sum() < 600 or not gold[:, :40].any():
        return False
    # A captured reference can itself contain a 1px insertion cursor. Count
    # only a detached, uninterrupted trailing vertical stroke as that cursor.
    # Otherwise its disappearance consumes almost the entire ink budget.
    last = int(np.nonzero(gold)[1].max()) + 1
    if last > 314:
        return False
    stroke = np.flatnonzero(gold[:, last - 1])
    if (
        last >= 4
        and len(stroke) >= 55
        and int(stroke[-1] - stroke[0]) + 1 == len(stroke)
        and not gold[:, last - 3 : last - 1].any()
    ):
        masked = gold.copy()
        masked[:, last - 1] = False
        end = int(np.nonzero(masked)[1].max()) + 1
        if not (2 <= last - end <= 10 and masked.sum() >= 600 and masked[:, :40].any()):
            return False
        gold = masked
        last = end
    if ink[:, last + 10 :].any():
        return False
    # No extra punctuation or arbitrary sparse pixels in the cursor band.
    tail = ink[:, last : last + 10]
    if tail.any():
        iy, ix = np.nonzero(tail)
        if not (55 <= len(iy) <= 68 and np.ptp(ix) == 0 and np.ptp(iy) + 1 == len(iy)):
            return False
    return (ink[:, :last] != gold[:, :last]).sum() < 65


def keyboard(device):
    gray = cv2.cvtColor(device.snapshot(), cv2.COLOR_BGR2GRAY)
    if device.screens.classify(gray) != "keyboard":
        raise Halt("not_game_keyboard")
    return gray


def command(device, name):
    # Literal, reviewed client commands only. No account data or arbitrary chat.
    from .black_russia_ui_state import frame

    literal, source = {"menu": ("/mm", "31-mm-command"), "hide-hud": ("/cameditgui", "26-command")}[
        name
    ]
    ref = frame(device.folder / (source + ".png"))
    do_step(device, "chat")
    if not exact_line(keyboard(device), None):
        raise Halt("nonempty_chat")
    for character in literal:
        keyboard(device)
        device.press(key_position(character))
        time.sleep(0.07)
    for _ in range(2):
        time.sleep(0.23)
        if not exact_line(keyboard(device), ref):
            raise Halt("command_not_verified")
    device.press((1827, 1027))
    time.sleep(0.8)
    after = device.see().state
    if name == "menu" and after == "menu":
        return {"outcome": "menu"}
    if name == "hide-hud" and after == "unknown":
        return {"outcome": "hud_no_longer_detected", "world_confirmed": False}
    raise Halt("command_outcome_uncertain")


def snow(device):
    from .black_russia_ui_state import frame, region_score

    yes = frame(device.folder / "128-snow-off.png")
    low = frame(device.folder / "52-winter.png")

    def read_value():
        g = cv2.cvtColor(device.snapshot(), cv2.COLOR_BGR2GRAY)
        if device.screens.classify(g) != "winter":
            raise Halt("open_winter_settings_first")
        for label, r in [("off", yes), ("low", low)]:
            if (
                min(
                    region_score(r, g, rect)
                    for rect in [(1387, 207, 1575, 255), (649, 266, 1020, 342)]
                )
                > 0.90
            ):
                return label
        raise Halt("unrecognised_snow_level")

    level = read_value()
    if read_value() != level:
        raise Halt("unstable_snow_level")
    if level == "low":
        device.guard()
        device.shell("input swipe 977 304 665 303 710")
        time.sleep(0.75)
        if read_value() != "off" or read_value() != "off":
            raise Halt("snow_change_not_confirmed")
    return {"outcome": "snow_off", "changed": level == "low"}


def play(device, name):
    if name in ROUTES:
        return {"outcome": do_step(device, name)}
    if name == "position":
        state = device.see().state
        if state == "world_hud":
            state = do_step(device, "map")
        if state == "map_guide":
            state = do_step(device, "dismiss-guide")
        if state != "map":
            raise Halt("need_hud_or_map")
        return {"outcome": "map_estimate", **locate(device)}
    if name == "snow-off":
        return snow(device)
    if name in {"menu", "hide-hud"}:
        return command(device, name)
    if name == "inspect":
        return {"outcome": device.see().state}
    raise Halt("unknown_action")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--adb", default="adb")
    cli.add_argument("--device", required=True)
    cli.add_argument("--expect-android", help="Exact Android release to bind to one emulator boot")
    cli.add_argument("--expect-agent", help="Exact Sphere Agent versionName for that slot")
    cli.add_argument(
        "--root", type=Path, required=True, help="Local evidence and calibration directory"
    )
    cli.add_argument(
        "step",
        choices=sorted(
            set(ROUTES)
            | {
                "inspect",
                "open",
                "restart",
                "enter",
                "open-enter",
                "restart-enter",
                "menu",
                "hide-hud",
                "position",
                "mark",
                "track",
                "snow-off",
            }
        ),
    )
    cli.add_argument(
        "--allow-guest",
        action="store_true",
        help="Allow one guest login and a single expired-session recovery",
    )
    cli.add_argument(
        "--allow-create",
        action="store_true",
        help="Allow a new fixed-name guest and the exact starter skin",
    )
    cli.add_argument(
        "--exit-prologue", action="store_true", help="Allow stopping the confirmed starter quest"
    )
    cli.add_argument(
        "--xy", nargs=2, type=float, help="Visible empty map location in game coordinates"
    )
    args = cli.parse_args(argv)
    if args.allow_create and not args.allow_guest:
        cli.error("--allow-create also needs --allow-guest")
    if (args.step in {"mark", "track"}) != (args.xy is not None):
        cli.error("Use --xy only with mark or track")
    try:
        selected = args.device
        if args.expect_android is not None or args.expect_agent is not None:
            selected = bind(
                args.adb, args.device, android=args.expect_android, agent=args.expect_agent
            )
        device = Game(args.adb, selected, args.root)
        if args.step.split("-")[0] in {"open", "restart"}:
            device.launch(restart=args.step.startswith("restart"))
            time.sleep(1.7)
            if args.step in {"open", "restart"}:
                device.guard()
                return {"outcome": "focused_game", "world_confirmed": False}
        if args.step.endswith("enter"):
            return enter(
                device,
                guest=args.allow_guest,
                create=args.allow_create,
                exit_prologue=args.exit_prologue,
            )
        if args.step in {"mark", "track"}:
            return {"outcome": "marker_verified", **mark(device, args.xy, args.step == "track")}
        return play(device, args.step)
    except (Halt, BindingError) as e:
        return {"outcome": "halt", "reason": str(e)}
    except (
        ValueError,
        OSError,
        subprocess.SubprocessError,
        cv2.error,
        ElementTree.ParseError,
        KeyError,
    ):
        return {"outcome": "halt", "reason": "device_or_reference_error"}


if __name__ == "__main__":
    result = main()
    print(json.dumps(result, ensure_ascii=False))
    if (
        result["outcome"]
        in {
            "halt",
            "operator_required",
            "timeout",
            "guest_decision_required",
            "prologue_decision_required",
            "unexpected_screen",
            "no_repeat",
            "step_limit",
            "unknown",
            "auth_unresolved",
        }
        | STOP
    ):
        raise SystemExit(2)
