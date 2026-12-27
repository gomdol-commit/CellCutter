# CellCutter

Single-cell fluorescence image cropper & HD enhancer for Windows.

CellCutter takes 1024×1024 dual-channel fluorescence originals (blue = nucleus, red = mitochondria) and automatically cuts them into fixed-size single-cell images — one nucleus plus the mitochondria that belong to it. It ships as a dark-themed desktop app (Edge app-mode window) with a matching command-line tool, and adds a LapSRN ×8 super-resolution pass with optional NVIDIA GPU acceleration.

![CellCutter overview](docs/screenshots/overview.png)

## Features

- **Strict single-nucleus cropping** — 13 filter rules (nucleus area, solidity, isolation, mitochondria coverage, bi-lobed notch check, single-nucleus hard gate …). Every cell line uses the global strict profile by default.
- **Non-destructive** — existing output files are never overwritten; the original-image folders are read-only.
- **HD enhancement** — fluorescence denoise (non-local means) → red/blue channels processed independently with LapSRN ×8 (ONNX) → Lanczos resize to 1536×1536 → mild unsharp mask; uncompressed RGB TIFF output ≈ 7 MB per image, written to a sibling `高清切割` folder.
- **GPU acceleration (optional)** — ONNX Runtime CUDAExecutionProvider with `auto` / `cpu` / `gpu` modes; falls back to CPU cleanly on machines without a supported NVIDIA driver. Verified on a real RTX A5000 (2026-12-27): the HD enhancement page reports backend `GPU (CUDA)` and an enhancement run completed on the GPU.
- **Editable configuration** — three-layer merge (built-in defaults → config file → `%APPDATA%\CellCutterApp\config.json` override) with a form and raw-JSON editor in the GUI; no rebuild needed.
- **Robust batch runs** — a running job is never killed by minimising, locking the screen, or a bad image; per-image progress and an unbounded `job.log`.
- **Offline** — no network access, no telemetry.

> The desktop UI is in Chinese; code, docs and screenshots index are in English. Data folder names inside an image root (`原图`, `切割`, `高清切割`) are the on-disk convention.

## Screenshots

| Overview | Run crop |
|---|---|
| ![overview](docs/screenshots/overview.png) | ![run](docs/screenshots/run.png) |

| HD enhancement | Settings |
|---|---|
| ![enhance](docs/screenshots/enhance.png) | ![config](docs/screenshots/config.png) |

**Cropping demo — multi-cell original → single-cell crops**

![Cropping demo: one multi-cell original cut into 8 single-cell crops](docs/screenshots/cropping_demo.png)

**Enhancement before / after**

![enhancement before and after](docs/screenshots/enhance_compare.png)

## Repository layout

```
cli/               Command-line core & tools
  cell_cropper.py  Core algorithm (segmentation, assignment, strict filters, crop)
  run.py           Interactive / CLI entry point
  config.json      Source default parameters
  build_exe.py     Rebuilds app\CellCropper.exe
  run_crop.bat     Double-click entry (finds .venv → _venv_app → python)
app/               Desktop app
  src\             main.py (server + GUI logic), enhance.py (HD enhancement),
                   build_app.py (PyInstaller onedir build), convert_lapsrn.py,
                   verify_*.py + check_regression.py (acceptance tests),
                   web\ (UI), models\ (LapSRN_x8.pb / .onnx)
  config.json      Default parameters baked into the app at build time
  CellCutter\      Packaged onedir bundle (only CellCutter.exe is tracked in git;
                   the ~4 GB _internal\ folder is git-ignored — rebuild it locally)
docs/
  MANUAL.md        Full user manual (v13.4)
  screenshots/     UI captures, cropping demo & enhancement comparison
examples/
  DLD（C型）/      Minimal sample: 原图\101.tif + its 8 reference crops in 切割\
requirements.txt   Pinned Python dependencies (Python 3.12, Windows x64)
```

## Quick start

**If you have the full `app\CellCutter\` bundle** (exe + `_internal\`, ~4.0 GB — not in git):

```
app\CellCutter\CellCutter.exe
```

Pick the image root folder in **概览**, then run **运行切割** or **高清增强**. No Python, no CUDA Toolkit needed — only an NVIDIA driver ≥ 525 for GPU acceleration.

**From source** (Python 3.12):

```bat
git clone https://github.com/HuiyongWang789/CellCutter.git CellCutter
cd /d CellCutter
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

:: CLI on the bundled example (one 1024×1024 original -> 8 single-cell crops)
.venv\Scripts\python.exe cli\cell_cropper.py examples

:: Desktop app from source
.venv\Scripts\python.exe app\src\main.py
```

(No `py` launcher? Use `python -m venv .venv` with a Python 3.12 interpreter.) The bundled `examples\` already contains the 8 reference crops, and CellCutter never overwrites existing files — delete `examples\DLD（C型）\切割\*.tif` first if you want to watch them being regenerated (the result is byte-identical).

**Rebuild the packaged app** (≈ 8 minutes, `--onedir`):

```bat
.venv\Scripts\python.exe app\src\build_app.py
```

**Verification** (after any change; `D:\data\cells` stands for your own data root, laid out as under [Data convention](#data-convention)):

```bat
.venv\Scripts\python.exe app\src\verify_embedded.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells"
.venv\Scripts\python.exe app\src\verify_enhance.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells" "D:\data\cells\DLD（C型）\切割\1_cell2.tif"
.venv\Scripts\python.exe app\src\check_regression.py "D:\data\cells\DLD（C型）\切割"
```

These checks need a full-sized dataset; the bundled `examples\` is only a smoke-test sample (the original behind the cropping demo below), so substitute your own folders.

## Data convention

```
<any root>\
  <cell line>\
    原图\       input originals (read-only)
    切割\       cropped single-cell outputs
    高清切割\   HD-enhanced outputs
```

Output files are named `<original>_cell<N>.tif` and never overwrite existing files.

## Documentation

- **[docs/MANUAL.md](docs/MANUAL.md)** — full manual: directory layout, all 13 filtering rules, the complete parameter table, HD enhancement pipeline, rebuild & acceptance instructions, and FAQ (v13.4).

## Contributors

- **HuiyongWang789** — author & maintainer

See [CONTRIBUTORS.md](CONTRIBUTORS.md) for details.

## Third-party

- **LapSRN** (×8 super-resolution) — the `LapSRN_x8.pb` weights come from the TensorFlow [TF-LAPSRN](https://github.com/fannymonori/TF-LAPSRN) implementation (Apache-2.0); `app\src\convert_lapsrn.py` converts them to `LapSRN_x8.onnx`.
- **ONNX Runtime** — MIT License.
- **OpenCV** (`opencv-contrib-python`) — Apache-2.0.

## License

No license has been declared yet (private project).
