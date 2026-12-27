"""Build the standalone CellCropper.exe with PyInstaller.

Note: this console CLI is the one intentional ``--onefile`` build in this repo
(no CUDA/ONNX runtime, small output). The desktop app (``app/src/build_app.py``)
is always built ``--onedir``.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DIST_DIR = SCRIPT_DIR.parent / "app"
WORK_DIR = SCRIPT_DIR / "_build_tmp"


def main() -> int:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--console",
        "--name",
        "CellCropper",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--clean",
        "--noconfirm",
        str(SCRIPT_DIR / "run.py"),
    ]
    print("[BUILD]", " ".join(cmd))
    subprocess.run(cmd, check=True)
    shutil.copy2(SCRIPT_DIR / "config.json", DIST_DIR / "config.json")
    print("[DONE]", DIST_DIR / "CellCropper.exe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
