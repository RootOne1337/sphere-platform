import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from scripts.pilot.reconstruct_saved_graph_trial import run, verify_fixed_focal


class FixedFocalVerificationTests(unittest.TestCase):
    def test_explicit_focal_must_be_fixed_and_positive(self):
        with TemporaryDirectory() as workspace:
            folder = Path(workspace)
            for value, optimize in ((416.1368, True), (True, False), (0., False), (float("nan"), False)):
                with (
                    self.subTest(value=value, optimize=optimize),
                    self.assertRaisesRegex(ValueError, "invalid_explicit_fixed_focal"),
                ):
                    run(folder / "source", folder / "output", fixed_focal_px=value, optimize_focal=optimize)
                self.assertFalse((folder / "output").exists())

    def test_detects_any_changed_or_nonfinite_camera(self):
        verify_fixed_focal((SimpleNamespace(params=[605.186]),), 605.186)
        for value in (589.9, float("nan"), float("inf")):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(RuntimeError, "fixed_focal_not_preserved"),
            ):
                verify_fixed_focal(
                    (SimpleNamespace(params=[605.186]), SimpleNamespace(params=[value])), 605.186
                )

    def test_requires_valid_nonempty_cameras(self):
        with self.assertRaisesRegex(ValueError, "fixed_focal_invalid"):
            verify_fixed_focal((), 605.0)
        with self.assertRaisesRegex(ValueError, "fixed_focal_invalid"):
            verify_fixed_focal((SimpleNamespace(params=[1]),), float("nan"))


if __name__ == "__main__":
    unittest.main()
