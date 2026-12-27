"""Build the CellCutter onedir bundle (pywebview GUI) with PyInstaller."""

from __future__ import annotations

import shutil
import site
import subprocess
import sys
from pathlib import Path

APP_SRC = Path(__file__).resolve().parent
DIST = APP_SRC.parent                      # F:\切割脚本\切割软件
CROPPER = APP_SRC.parent.parent / "切割脚本" / "cell_cropper.py"
STAGE = APP_SRC / "_stage"
WORK = APP_SRC / "_build_tmp"


def main() -> int:
    if not CROPPER.is_file():
        print("[ERROR] cell_cropper.py not found:", CROPPER)
        return 1
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    cfg_src = DIST / "config.json" if (DIST / "config.json").is_file() else CROPPER.parent / "config.json"
    if not cfg_src.is_file():
        print("[ERROR] config.json not found:", cfg_src)
        return 1
    model = APP_SRC / "models" / "LapSRN_x8.pb"
    onnx_model = APP_SRC / "models" / "LapSRN_x8.onnx"
    if not model.is_file() or not onnx_model.is_file():
        print("[ERROR] LapSRN model(s) not found:", model, onnx_model)
        return 1
    site_pkgs = next((Path(p) for p in site.getsitepackages() if (Path(p) / "nvidia").is_dir()), None)
    cuda_dlls = sorted((site_pkgs / "nvidia").rglob("*.dll")) if site_pkgs else []
    if not cuda_dlls:
        print("[ERROR] CUDA/cuDNN runtime DLLs not found in site-packages")
        return 1
    shutil.copy2(APP_SRC / "main.py", STAGE / "main.py")
    shutil.copy2(APP_SRC / "enhance.py", STAGE / "enhance.py")
    shutil.copy2(CROPPER, STAGE / "cell_cropper.py")
    shutil.copy2(cfg_src, STAGE / "config.json")
    (STAGE / "models").mkdir(exist_ok=True)
    shutil.copy2(model, STAGE / "models" / model.name)
    shutil.copy2(onnx_model, STAGE / "models" / onnx_model.name)
    shutil.copytree(APP_SRC / "web", STAGE / "web")
    icon = APP_SRC / "app.ico"
    if icon.is_file():
        shutil.copy2(icon, STAGE / "app.ico")
    DIST.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "CellCutter",
        "--distpath", str(DIST),
        "--workpath", str(WORK),
        "--specpath", str(WORK),
        "--add-data", f"{STAGE / 'web'};web",
        "--add-data", f"{STAGE / 'cell_cropper.py'};.",
        "--add-data", f"{STAGE / 'enhance.py'};.",
        "--add-data", f"{STAGE / 'config.json'};.",
        "--add-data", f"{STAGE / 'models' / 'LapSRN_x8.pb'};models",
        "--add-data", f"{STAGE / 'models' / 'LapSRN_x8.onnx'};models",
        "--add-binary", r"C:\ProgramData\anaconda3\Library\bin\ffi-8.dll;.",
        "--add-binary", r"C:\ProgramData\anaconda3\Library\bin\ffi-7.dll;.",
        "--collect-all", "onnxruntime",
        "--hidden-import", "onnxruntime.capi.onnxruntime_pybind11_state",
        "--collect-all", "webview",
        "--collect-all", "pythonnet",
        "--collect-all", "clr_loader",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "cv2.dnn_superres",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pandas",
        "--exclude-module", "contourpy",
        "--exclude-module", "numba",
        "--exclude-module", "PyQt5",
        "--exclude-module", "PyQt6",
        str(STAGE / "main.py"),
    ]
    for dll in cuda_dlls:
        if dll.name.endswith(".alt.dll"):
            continue
        cmd.extend(["--add-binary", f"{dll};onnxruntime/capi"])
    if (STAGE / "app.ico").is_file():
        cmd[cmd.index("--name") : cmd.index("--name")] = ["--icon", str(STAGE / "app.ico")]
    print("[BUILD]", " ".join(cmd))
    subprocess.run(cmd, check=True)
    cfg = DIST / "config.json"
    if not cfg.exists():
        shutil.copy2(CROPPER.parent / "config.json", cfg)
    print("[DONE]", DIST / "CellCutter" / "CellCutter.exe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
