"""Regression cases for the public 0.22.0 receipts. Do not start a simulator."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import check_navigation_evidence as nav


class EvidenceTests(unittest.TestCase):
    def test_frozen_offline_outcomes_include_failures(self):
        actual = nav.verify()
        self.assertEqual(
            actual["offline_views"],
            {
                "views": 288,
                "before": 233,
                "after": 245,
                "capture_failures": 4,
                "refused": 39,
                "wrong": 0,
                "late": 0,
            },
        )
        self.assertEqual(
            actual["android_replay"],
            {
                "openings": 21,
                "confirmed": 8,
                "observations": 2015,
                "before": 955,
                "after": 1730,
            },
        )
        self.assertFalse(actual["verified_pavement"])
        self.assertAlmostEqual(actual["offline_walk_m"], 1200.3461)
        rides = actual["offline_rides"]
        self.assertEqual(rides["nightview"]["visited"], 0)
        self.assertIsNone(rides["nightview"]["finish_m"])
        self.assertAlmostEqual(rides["nightview"]["travel_m"], 344.0595)
        self.assertAlmostEqual(rides["northexit"]["finish_m"], 0.617)
        self.assertAlmostEqual(rides["steppe"]["finish_m"], 0.7793)
        self.assertGreater(rides["steppe"]["first_step_s"], 10)

    def test_lf_and_crlf_validate_but_different_data_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "summary-sample.json"
            original = b'{"ok":1}\r\n'
            expected = hashlib.sha256(original).hexdigest()
            for data in (original, original.replace(b"\r\n", b"\n")):
                path.write_bytes(data)
                self.assertEqual(nav.load(root, "sample", expected), {"ok": 1})
            path.write_bytes(b'{"ok":0}\n')
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                nav.load(root, "sample", expected)

    def _replace(self, name, mutate):
        read = nav.load

        def changed(root, key, expected=None):
            data = read(root, key, expected)
            if name == key:
                mutate(data)
            return data

        return patch.object(nav, "load", side_effect=changed)

    def test_repeated_view_is_not_a_new_trial(self):
        def duplicate(report):
            report["rows"][1]["packet"] = report["rows"][0]["packet"]

        with (
            self._replace("sa-survey-visible", duplicate),
            self.assertRaisesRegex(ValueError, "duplicate"),
        ):
            nav.survey(nav.RESULTS)

    def test_changed_input_breaks_pairing_even_with_same_totals(self):
        def swap(data):
            a, b = data["trials"][:2]
            a["packet"], b["packet"] = b["packet"], a["packet"]

        with (
            self._replace("sa-global-visible-range-a", swap),
            self.assertRaisesRegex(ValueError, "input changed"),
        ):
            nav.survey(nav.RESULTS)

    def test_missing_capture_cannot_be_credited_to_a_replay(self):
        def credit(report):
            missing = next(row for row in report["rows"] if not row["acquired"])
            missing["after"] = True

        with (
            self._replace("sa-survey-visible", credit),
            self.assertRaisesRegex(ValueError, "incorrect summary"),
        ):
            nav.survey(nav.RESULTS)

    def test_android_replay_cannot_be_reported_as_motion(self):
        with self._replace("sa-opening-settle-b", lambda x: x.update(permitMotion=True)):
            with self.assertRaisesRegex(ValueError, "replay only"):
                nav.recordings(nav.RESULTS)

    def test_replays_must_cover_the_same_frames_per_clip(self):
        def remove_observation(data):
            data["clips"][0]["stats"]["total"] -= 1

        with self._replace("sa-android-follow-guard-a", remove_observation):
            with self.assertRaisesRegex(ValueError, "observation counts"):
                nav.recordings(nav.RESULTS)

    def test_marking_a_loss_as_arrival_fails(self):
        run = nav.load(nav.RESULTS, "sa-delivery-nightview")
        run["arrived"] = True
        with self.assertRaisesRegex(ValueError, "false arrival"):
            nav.trip(run)

    def test_route_order_is_not_just_a_count(self):
        run = nav.load(nav.RESULTS, "sa-delivery-steppe")
        run["visits"].reverse()
        with self.assertRaisesRegex(ValueError, "waypoint order"):
            nav.trip(run)

    def test_a_ride_cannot_substitute_for_the_final_walk(self):
        run = nav.load(nav.RESULTS, "sa-delivery-northexit")
        run["departure"]["onFoot"] = False
        with self.assertRaisesRegex(ValueError, "finish"):
            nav.trip(run)


if __name__ == "__main__":
    unittest.main()
