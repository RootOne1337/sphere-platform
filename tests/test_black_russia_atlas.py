"""Cross-language fixture with generated intensity samples only."""

import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from scripts.pilot import black_russia_atlas as atlas


def fixture():
    image = np.random.default_rng(42).integers(0, 255, (1080, 1920), dtype=np.uint8)
    legend = {i: [(100, 50), (-190.0, -83.0)] for i, *_ in atlas.ICONS}
    return image, legend


def test_reject_bad_calibrations():
    img, legend = fixture()
    assert atlas.encode(img, legend).startswith(b"BRM1")
    with pytest.raises(ValueError):
        atlas.encode(img * 0, legend)
    legend[atlas.ICONS[0][0]] = [(np.nan, 20)]
    with pytest.raises(ValueError):
        atlas.encode(img, legend)


def executable(name):
    if os.environ.get("JAVA_HOME"):
        executable = (
            Path(os.environ["JAVA_HOME"]) / "bin" / (name + (".exe" if os.name == "nt" else ""))
        )
        if executable.is_file():
            return str(executable)
    return shutil.which(name)


def test_device_parses_private_bank_and_refuses_a_second_city(tmp_path):
    javac, java = map(executable, ["javac", "java"])
    if not javac or not java:
        pytest.skip("Requires JDK")
    layout = tmp_path / "layout.brm"
    layout.write_bytes(atlas.encode(*fixture()))
    folder = Path(atlas.__file__).parent / "br_qa"
    classes = [str(folder / f"{name}.java") for name in ("MapChecks", "LandmarkFit", "MapLocator")]
    subprocess.run(
        [javac, "-J-Xmx96m", "-encoding", "UTF-8", "-d", str(tmp_path), *classes],
        check=True,
        timeout=30,
    )
    subprocess.run(
        [
            java,
            "-Xmx96m",
            "-cp",
            str(tmp_path),
            "com.sphereplatform.pilot.brqa.MapChecks",
            str(layout),
        ],
        check=True,
        timeout=15,
    )
