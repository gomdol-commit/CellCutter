# Single-Cell Auto Cropper — User Manual

> Version: v13.4 (2026-12-27)  ·  Project root: the repository root (clone anywhere)  ·  Platform: Windows 10/11 64-bit

---

## 1. What this is

Automatically crops 1024×1024 red/blue fluorescence originals into fixed-size single-cell thumbnails — one nucleus plus the mitochondria that belong to it. Every cell line uses the global strict profile by default; only strictly single-nucleus crops are written.

- Original image convention: **blue = nucleus, red = mitochondria, green channel is always 0** (RGB TIFF, uncompressed, 8 bit).
- Output convention: one square RGB TIFF per cell; **only the target nucleus and the mitochondria belonging to it are kept**, all other pixels are blacked out (neighbouring nuclei, neighbouring mitochondria and isolated noise are all excluded).

---

## 2. Directory layout

```
<repo root>\                      ← project root (this repo, cloned anywhere)
├─ cli\                             ← CLI source + configs
│   ├─ cell_cropper.py              ← core algorithm (segmentation / assignment / strict filters / crop)
│   ├─ run.py                       ← interactive entry (drag the root folder in)
│   ├─ config.json                  ← source default parameters (take effect immediately, no rebuild needed)
│   ├─ build_exe.py                 ← script to rebuild the CLI exe
│   └─ run_crop.bat                 ← double-click entry (locates .venv → _venv_app → python)
├─ app\                             ← standalone program side
│   ├─ CellCutter\                  ← desktop APP folder (onedir, fully self-contained; recommended)
│   │   ├─ CellCutter.exe           ← double-click entry
│   │   └─ _internal\               ← deps, CUDA/cuDNN, ONNX/TF models, embedded config.json, web assets
│   ├─ CellCropper.exe              ← single-file CLI program (batch / automation; built by cli\build_exe.py)
│   ├─ config.json                  ← default parameter template baked into the APP (not read from disk at runtime)
│   └─ src\                         ← APP source (main.py / enhance.py / web\index.html / build_app.py / …)
│       ├─ convert_lapsrn.py        ← TF .pb → ONNX converter
│       ├─ check_regression.py      ← 8-item regression self-check
│       ├─ models\                  ← LapSRN_x8.pb / LapSRN_x8.onnx
│       └─ web\                     ← index.html + icons/images
├─ docs\
│   ├─ MANUAL.md                    ← this file
│   └─ screenshots\                 ← UI screenshots + enhancement before/after
├─ examples\
│   └─ DLD（C型）\                  ← minimal sample: 原图\101.tif + its 8 reference crops in 切割\
├─ requirements.txt                 ← pinned Python dependencies
└─ (git-ignored / local: .venv\ , _venv_app\ , _tmp_shot\ , app\CellCutter\_internal\ , **\_stage\ , **\_build_tmp\ )
```

Data directory example (any root works; `D:\data\cells` is used as a placeholder throughout this manual):

```
D:\data\cells\
├─ DLD（C型）\
│   ├─ 原图\      ← 1.tif  2.tif  3.tif  4.tif  5.tif  (read-only, never modified)
│   ├─ 切割\      ← program output: 1_cell1.tif  1_cell2.tif …
│   └─ 高清切割\  ← HD-enhancement output: same names, ~6.75 MB each, never overwrites
├─ HCT116（B型）\  …
├─ lovo（C型）\    …
├─ NCM460（非肿瘤）\ …
└─ SW480（B型）\   …
```

> Folder names inside the data directory (`原图`, `切割`, `高清切割`) are part of the data convention and stay in Chinese.

---

## 3. Quick start

### Option A (recommended): desktop APP `CellCutter\`

1. Double-click `app\CellCutter\CellCutter.exe` (the whole `CellCutter\` folder must be kept together).
2. The app opens a dark 1440×920 standalone window (based on the local Edge in app mode — no address bar or tabs) and remembers the last folder used.
3. Five pages (left navigation):

   | Page | What it does |
   |---|---|
   | **概览 Overview** | Pick/scan the original-image root; show per-cell-line original count, cropped count, base size and strict profile (every line shows the global strict profile) |
   | **运行切割 Run crop** | Pick all cell lines or a single one → click «开始切割»; progress bar + live log (per-image start / cropped count / skipped count / errors); the full log is appended to `%APPDATA%\CellCutterApp\job.log`; a running job is never killed by minimising or switching away |
   | **结果浏览 Gallery** | Browse cropped single-cell thumbnails per cell line; click to enlarge; one-click open the output folder in Explorer |
   | **高清增强 HD enhance** | Fluorescence denoise + LapSRN ×8 super-resolution + mild sharpening, written to the sibling `高清切割` folder; per-cell-line, progress bar, result preview; never overwrites existing files |
   | **参数设置 Settings** | Form for common parameters + raw JSON editor; «保存并生效» writes immediately to `%APPDATA%\CellCutterApp\config.json` (user override layer) — no rebuild needed |

4. Closing the window or page exits the program automatically (background heartbeat check; process ends within about 15 s).
5. Data locations: window settings (recent folders) in `%APPDATA%\CellCutterApp\settings.json`; user parameter overrides in `%APPDATA%\CellCutterApp\config.json`; program output log `app.log`; full job log `job.log` (appended every run, per-image `[START]`/`[DONE]`/`[ERROR]` with timestamps, no truncation).
6. Extra start-up switches:
   - `CellCutter\CellCutter.exe --webview`: use a pywebview (WebView2) window (needs a working system WebView2; falls back to Edge mode automatically);
   - `CellCutter\CellCutter.exe --selftest result.json D:\data\cells`: windowless self-test, writes scan results to JSON;
   - `CellCutter\CellCutter.exe --headless`: start only the local server, no window (for automated acceptance).

> `CellCutter\` has `app\config.json` embedded as `_internal\config.json`. Copy the **whole folder** anywhere to run; no external `config.json` is needed beside it, and it never unpacks to `%TEMP%`. The APP and the CLI share the same segmentation algorithm and the same configuration layering (defaults + `%APPDATA%\CellCutterApp\config.json` user override layer); outputs are identical.

### Option B: double-click the CLI exe `CellCropper.exe`

1. Open `app\`, double-click `CellCropper.exe` (build it first with `cli\build_exe.py` if missing).
2. Drag the **original-image root** (e.g. `D:\data\cells`) into the black console window and press Enter.
3. The program walks every cell line's `原图` folder under the root and creates/writes `切割` beside it.

### Option C: pass command-line arguments to the exe

```bat
"app\CellCropper.exe" "D:\data\cells"
"app\CellCropper.exe" "D:\data\cells" --cell-line HCT116
```

| Argument | Meaning |
|---|---|
| `root` (positional) | Original-image root; each subfolder must contain an `原图` folder |
| `--cell-line keyword` | Process only cell lines whose folder name contains the keyword (full/half-width brackets are normalised) |

### Option D: run from source (development / parameter tuning)

```bat
.venv\Scripts\python.exe cli\cell_cropper.py "D:\data\cells"
```

Or double-click `cli\run_crop.bat` and drag the root folder in when prompted.

---

## 4. Input requirements

| Item | Requirement |
|---|---|
| Image format | TIFF, 1024×1024, RGB, 8 bit per channel, uncompressed |
| Channel meaning | Blue channel = nucleus, red channel = mitochondria, green unused |
| Folder layout | `<root>\<cell line>\原图\*.tif`; the `切割` folder may be absent (created automatically) |
| Cell-line naming | Names containing `DLD` / `HCT116` use base 256, all others base 384 (configurable in config); full/half-width brackets and spaces are normalised, so `DLD(C型)` and `DLD（C型）` match the same way |

---

## 5. Output rules

Example: one 1024×1024 multi-cell original (left) → the 8 single-cell crops produced from it (right).

![Cropping demo](screenshots/cropping_demo.png)

1. **File name**: `<original number>_cell<index>.tif`; index starts at 1, ordered by nucleus centroid top-to-bottom then left-to-right.
2. **Output location**: `<root>\<cell line>\切割\`; the program **never overwrites an existing file** (it skips and records a log line).
3. **Base size**:

   | Cell line | Base edge |
   |---|---|
   | DLD（C型） | 256 |
   | HCT116（B型） | 256 |
   | lovo（C型） | 384 |
   | NCM460（非肿瘤） | 384 |
   | SW480（B型） | 384 |
   | all others | 384 (`default_base_size`) |

   Anchored at the nucleus centre; if the cell's mitochondria extend beyond the base window, the window grows (square, even edge length) but never crosses the midline toward the nearest neighbour nucleus. The window must lie entirely inside the image, otherwise the nucleus is skipped (border nuclei).

4. **Pixel retention rule (per-channel isolation)**:
   - Blue channel: **only pixels inside the target nucleus label** → neighbour nuclei and the blue part of magenta pixels never appear.
   - Red channel: **only mitochondria assigned to the target nucleus that stay connected to its perinuclear zone** → distant fragments and neighbour mitochondria are blacked out.
   - Green channel is always 0.
   - **Single-nucleus hard gate**: the output image's blue channel must have exactly one connected component ≥300 px (second largest / largest < 5%); otherwise the whole crop is skipped. Watershed-merged double nuclei can never leak out.

---

## 6. Cell filtering rules (must pass every rule to be cropped)

Each candidate nucleus in the original image is checked in order; failing any rule skips it (reason recorded in the `skipped` field of the CSV):

| # | Rule | Default threshold | Notes |
|---|---|---|---|
| 1 | Min nucleus area | ≥ 1500 px | drops nuclear debris |
| 2 | Max nucleus area | ≤ 20000 px | drops large merged blobs |
| 3 | Min solidity | ≥ 0.40 | drops ragged nuclei |
| 4 | Border exclusion | on | nucleus touching the image border (within 1 px) is skipped |
| 5 | Isolation | nearest nucleus centroid ≥ 125 px | only nuclei that don't touch another nucleus |
| 6 | Enough assigned mitochondria | assigned mitochondria ≥ 150 px | nuclei with no red signal are skipped |
| 7 | Enough mito inside window | ≥ 500 px | total assigned mitochondria inside the base window |
| 8 | Mito wrapping | ≥ 8 of 12 angular sectors | rejects nuclei whose mitochondria are only on one side |
| 9 | Max nucleus/window area ratio | ≤ 0.22 × window area | drops giant fused nuclei |
| 10 | Nucleus incompleteness check | blue pixel ratio ≥ 1.2 % | skips images with tiny/incomplete blue nuclei |
| 11 | Red/blue ratio | ≥ 0.30 | skips images with too little mitochondria |
| 12 | Bi-lobed notch check (global strict) | depth > 17 px and depth / equivalent diameter > 0.14 | heart/peanut double-lobe nuclei skipped, reason `merged_multilobed_nucleus` |
| 13 | Single-nucleus hard gate (global) | exactly one blue component ≥ 300 px; second/largest < 0.05 | any output image with a second blue nucleus is skipped, reason `multiple_blue_nuclei` |

### Strict profile (applies to every cell line)

`max_defect_depth=17.0` and `max_defect_ratio=0.14` live in the global defaults, so **every existing and future cell line inherits them automatically** — no per-line configuration needed; the UI "严格档" column shows `全局 17/0.14` on each row.

| Cell line | Extra per-line parameters (`cell_line_overrides`) | Purpose |
|---|---|---|
| **HCT116** | `max_mito_distance=25`, `mito_near_dilation=8` | drop distant neighbour mitochondria (strict profile stays global 17/0.14) |
| **SW480** | `max_nucleus_area=13000`, `min_solidity=0.90` | drop giant / ragged nuclei (strict profile stays global 17/0.14) |

> When editing `cell_line_overrides` note: `max_mito_distance` scales automatically by `window edge / 256` (for 384 cell lines the effective value is the configured value × 1.5). To make one cell line looser or tighter, override `max_defect_depth` / `max_defect_ratio` in its override entry.

---

## 7. Configuration (three-layer merge)

Effective precedence (later overrides earlier): **built-in `DEFAULT_CONFIG` → default config file → user override layer**.

| Layer | File | Written by | Takes effect |
|---|---|---|---|
| Default config file | APP: `CellCutter\_internal\config.json` (embedded at build time from `app\config.json`); source/CLI: `cli\config.json` | build or hand edit | APP needs a rebuild; source/CLI immediate |
| User override layer | `%APPDATA%\CellCutterApp\config.json` | APP «参数设置» → «保存并生效» | immediate, persists across restarts, shared by APP and source/CLI |

«保存并生效» writes only **keys that differ from the built-in defaults** into the user layer, so future default upgrades are never masked by an old snapshot. Unknown keys are ignored; missing keys fall back to the built-in default. To restore one parameter, delete its key from the user layer (or write `{}` to restore all).

If a build does not embed `config.json` (e.g. a CLI `CellCropper.exe` rebuilt with an old `build_exe.py`), the program falls back to reading `config.json` beside the exe, for compatibility.

| Parameter | Default | Meaning |
|---|---|---|
| `default_base_size` | 384 | default window edge for unknown cell lines |
| `blue_threshold` | 25 | blue threshold for nucleus segmentation (0 = automatic Otsu) |
| `blue_sure_distance` | 3.0 | minimum seed distance for watershed (smaller splits touching nuclei more) |
| `min_nucleus_area` / `max_nucleus_area` | 1500 / 20000 | nucleus area lower/upper bounds |
| `min_neighbor_distance` | 125 | isolation threshold (nearest nucleus centroid distance) |
| `min_solidity` | 0.40 | minimum nucleus solidity |
| `red_min_threshold` | 30 | red threshold for mitochondria segmentation |
| `min_mito_pixels` | 150 | minimum mitochondria assigned to a nucleus |
| `min_own_mito_pixels` | 500 | minimum assigned mitochondria inside the window |
| `mito_near_dilation` | 20 | dilation radius of the perinuclear zone (connectivity test) |
| `min_mito_sectors` | 8 | minimum covered sectors (out of 12) |
| `max_nucleus_area_ratio` | 0.22 | max nucleus area / window area |
| `max_defect_depth` | 17.0 | global strict: notch depth threshold (0 = disable strict) |
| `max_defect_ratio` | 0.14 | global strict: notch depth / equivalent diameter (0 = disable strict) |
| `min_crop_solidity` | 0.0 | crop-stage minimum solidity (0 = off) |
| `max_mito_distance` | 40 | max mitochondria assignment distance (px, scaled from 256 base) |
| `min_blue_ratio` | 0.012 | min blue pixel ratio (nucleus incompleteness check) |
| `min_blue_component_area` | 300 | single-nucleus gate: minimum blue component area (px) |
| `max_second_blue_ratio` | 0.05 | single-nucleus gate: max second/largest blue ratio (exceed → skip) |
| `min_red_blue_ratio` | 0.30 | min red/blue pixel ratio (too-few-mitochondria check) |
| `crop_margin` | 4 | extra margin when expanding the window |
| `border_exclusion` | true | exclude border-touching nuclei |
| `cell_line_overrides` | see §6 | per-line parameter overrides (key = cell-line name keyword) |
| `enhance_output_dir` | 高清切割 | HD-enhancement output folder (sibling of `切割`; never overwrites) |
| `enhance_target_size` | 1536 | output edge in px; 1536 → uncompressed RGB TIFF ≈ 6.75 MB each (>5 MB) |
| `enhance_denoise` | medium | fluorescence denoise strength: `off` / `light` / `medium` / `strong` (non-local means) |
| `enhance_sharpness` | 0.30 | mild unsharp-mask strength; 0 = no sharpening |
| `enhance_use_sr` | true | `true` = LapSRN ×8 PSNR super-resolution (faithful; CPU ≈ 26 s/image, A5000 GPU target ≤2 s); `false` = Lanczos only (≈ 1 s/image) |
| `enhance_backend` | auto | acceleration mode: `auto` = GPU if CUDA available else CPU; `cpu` = force CPU; `gpu` = force GPU (errors out without NVIDIA driver) |

---

## 8. HD enhancement (sharper images)

The «高清增强» page enhances `<root>\<cell line>\切割\*.tif` image by image and writes `<root>\<cell line>\高清切割\*.tif` beside it. **An existing file with the same name is skipped — the original crop is never overwritten**; originals and the `切割` folder are read-only throughout.

**Pipeline (fidelity first; red and blue channels processed independently, green stays 0):**
1. Non-local-means denoise (default `medium`) — suppresses fluorescence noise and keeps edges;
2. Separate `LapSRN ×8` super-resolution for the red and blue channels (PSNR-oriented, no GAN → no cross-channel colour bleed, no hallucinated structure);
3. Lanczos resample to the target edge (default 1536×1536);
4. Mild unsharp mask (default 0.30);
5. Written as uncompressed 8-bit RGB TIFF, about **7.08 MB each** by default (256×256 sample measured 7,078,028 B).

**Model and source**: `LapSRN_x8.pb` (4,069,183 B, Apache-2.0) from [fannymonori/TF-LapSRN](https://github.com/fannymonori/TF-LapSRN); original paper Lai et al., *Deep Laplacian Pyramid Networks for Fast and Accurate Super-Resolution*, CVPR 2017. Converted exactly to `LapSRN_x8.onnx` (4,063,662 B) by `app\src\convert_lapsrn.py`; pixel-by-pixel comparison against OpenCV inference gives **MAE = 0.000027, PSNR = 93.79 dB** (max difference 1/255). Both models plus ONNX Runtime and the CUDA/cuDNN runtimes are embedded inside `CellCutter\_internal` — copy the whole `CellCutter\` folder and it runs.

**GPU acceleration (RTX A5000 24 GB)**:
- The acceleration path is `ONNX Runtime CUDAExecutionProvider` (`onnxruntime-gpu 1.26.0`, CUDA 12.8 + cuDNN 9); all DLLs are embedded in `CellCutter\_internal\onnxruntime\capi` — **a new computer needs no CUDA Toolkit**, only NVIDIA driver ≥ 525 (minimum for CUDA 12.x).
- «加速模式» on the «高清增强» page: `auto` prefers GPU, silently falls back to CPU when CUDA is unavailable; `cpu` forces CPU; `gpu` forces GPU (clear error when the driver is insufficient — never a silent downgrade). The page status and the `--selftest` JSON report the current backend (`GPU (CUDA)` / `CPU (ONNX)` / `CPU (OpenCV)`).
- **onedir folder shape**: the whole `CellCutter\` folder is about **4.0 GB** (`CellCutter.exe` 9.4 MB + `_internal\` with every dependency); **no unpacking to `%TEMP%`, zero temporary leftovers**; startup ≈ 11 s (including folder scan and ORT init; the old onefile took 43 s). A rebuild takes ≈ 8 minutes.
  - Distribution must carry the whole `CellCutter\` folder; copying only `CellCutter.exe` will not run.
  - An earlier 2.76 GB single-file (onefile) build was retired and its archive deleted — do not reintroduce onefile for the desktop app (it unpacks the whole bundle to `%TEMP%` on every start).
- **A5000 real-machine result (2026-12-27)**: on a real RTX A5000 machine, launching `app\CellCutter\CellCutter.exe` directly, the «高清增强» page showed backend `GPU (CUDA)` and a real enhancement run completed on the GPU. To re-verify or capture timing on another machine:
  ```bat
  .venv\Scripts\python.exe app\src\verify_gpu_a5000.py app\CellCutter\CellCutter.exe "D:\data\cells\DLD（C型）\切割\1_cell2.tif"
  ```
  The script runs an onedir self-test + a real enhancement in an isolated folder, checks the backend is `GPU (CUDA)`, per-image time ≤2 s, output >5 MB, and writes `app\verify_gpu_a5000.json`.

**Usage notes**:
- The page's parameters override the `enhance_*` config for that run only; to change defaults permanently, use «参数设置».
- On a CPU-only machine (i5-12400) expect ≈ 8–26 s/image (256 input; ONNX and OpenCV agree) or ≈ 60 s/image (384 input). Watch the progress bar; the watchdog never exits while a job runs. In a hurry, switch «超分模型» to «仅 Lanczos».
- 384 inputs carry more native information than 256; super-resolution takes longer but still outputs 1536.
- **Scientific boundary**: super-resolution and denoising cannot recover optical information that was never acquired — they are for display and visual inspection. Label them as "enhanced" in figures; do not treat them as raw acquisition data for quantitative intensity comparison.

---

## 9. Acceptance and self-check

The comparison-report feature has been removed; results are simply in `<root>\<cell line>\切割\`:

1. **Run log**: the GUI «运行切割» live log lists per-image cropped and skipped counts; the CLI console prints `auto=… skipped=…` per image.
2. **Gallery**: the GUI «结果浏览» page shows thumbnails per cell line, click to enlarge; every crop should contain exactly one blue nucleus.
3. **Single-nucleus hard gate**: the output image's blue channel must have exactly one connected component ≥300 px (second/largest < 5%), otherwise the crop is never written; verify with `app\src\check_regression.py` (pass the `切割` folder path as the argument, e.g. `...\DLD(C型)\切割`).
4. **Legacy comparison reports**: the comparison-report feature was removed, and any `报告` folder left over from older versions no longer takes part in runs.
5. **Job log**: `%APPDATA%\CellCutterApp\job.log` records start/finish/error times per image — if a job seems stuck, read the last line.

---

## 10. Rebuilding the exe after code changes

### 10.0 Reproducing from scratch (after cloning the repo)

Clone the repo to any directory, create an isolated Python 3.12 virtual environment and install the dependencies:

```bat
git clone https://github.com/HuiyongWang789/CellCutter.git CellCutter
cd /d CellCutter
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

(If the `py` launcher is unavailable, use `python -m venv .venv` with a Python 3.12 interpreter. Every command below is written relative to the repo root.)

Then build as in 10.2 and verify with:

```bat
.venv\Scripts\python.exe app\src\build_app.py
.venv\Scripts\python.exe app\src\verify_embedded.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells"
.venv\Scripts\python.exe app\src\verify_enhance.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells" "D:\data\cells\DLD（C型）\切割\1_cell2.tif"
```

- All dependencies are pinned in `requirements.txt` (pywebview, numpy, pillow, `opencv-contrib-python==4.11.0.86`, onnx, onnxruntime-gpu 1.26.0 plus the CUDA/cuDNN wheels, PyInstaller); installation is about 2.5 GB.
- `build_app.py` locates `ffi-8.dll` / `ffi-7.dll` automatically (`sys.base_prefix`, `sys.prefix`, the Python folder, then common Anaconda/Miniconda paths); if not found it stops with a clear error — no hard-coded drive letter.
- `examples\` in the repo is a minimal smoke-test sample: `examples\DLD（C型）\原图\101.tif` plus the 8 reference crops in `examples\DLD（C型）\切割\`. `CellCutter` is non-destructive, so running `.venv\Scripts\python.exe cli\cell_cropper.py examples` skips the 8 existing files; delete them first to regenerate (fresh outputs are byte-identical). The acceptance commands above need a full-sized root — on another machine substitute your own folder (`D:\data\cells`) and a single-cell image.
- UI screenshots live in `docs\screenshots\`: `overview.png` / `run.png` / `enhance.png` / `config.png` (captured on v1.2.0) and `enhance_compare.png` (before/after enhancement). The regression script `app\src\check_regression.py` re-checks the 8 thresholds after any change.

### 10.1 CLI `CellCropper.exe`

```bat
.venv\Scripts\python.exe cli\build_exe.py
```

The script invokes PyInstaller to produce `app\CellCropper.exe` and copies `config.json` beside it. The build takes ≈ 2 minutes; then run a self-test:

```bat
app\CellCropper.exe --help
```

> `CellCropper.exe` is the only `--onefile` build left in this repo: it is a small console CLI with no CUDA/ONNX runtime, so it does not carry the unpack cost of the desktop bundle. The desktop app `CellCutter` is always built `--onedir`; never switch it back to onefile.

### 10.2 Desktop APP `CellCutter\`

```bat
.venv\Scripts\python.exe app\src\build_app.py
```

- `.venv` is the clean virtual environment created in 10.0 (on the build machine it was named `_venv_app`). It holds only the packaging dependencies (pywebview, numpy, `opencv-contrib-python==4.11.0.86`, pillow, `onnxruntime-gpu[cuda,cudnn]==1.26.0`, `onnx==1.18.0`, PyInstaller) and does **not** inherit the rest of Anaconda, so unrelated packages such as torch are not pulled in.
- Before building, `build_app.py` copies the latest `cell_cropper.py`, `enhance.py`, `src\web\`, `src\main.py`, `models\LapSRN_x8.pb`, `models\LapSRN_x8.onnx` and `app\config.json` into `_stage`, then produces the `CellCutter\` folder with `--onedir`, embedding `config.json`, both models, ONNX Runtime and all CUDA/cuDNN DLLs into `_internal`. To regenerate the ONNX model:
  ```bat
  .venv\Scripts\python.exe app\src\convert_lapsrn.py app\src\models\LapSRN_x8.pb app\src\models\LapSRN_x8.onnx
  ```
- Acceptance after building (embedded onedir + layered regression):
  ```bat
  .venv\Scripts\python.exe app\src\verify_embedded.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells"
  .venv\Scripts\python.exe app\src\verify_enhance.py app\CellCutter\CellCutter.exe app\config.json "D:\data\cells" "D:\data\cells\DLD（C型）\切割\1_cell2.tif"
  ```
  The first copies the whole `CellCutter\` folder into an isolated directory, runs `--selftest`, compares the embedded config with `config.json` key by key and verifies the APPDATA override layer; the second additionally verifies the embedded LapSRN model, a real enhancement output >5 MB, that a second run does not overwrite files, and the «高清增强» page position in the navigation. You can also run `app\CellCutter\CellCutter.exe --selftest selftest.json "D:\data\cells"` and check `"ok": true`, `"enhance_model_ready": true`, `"enhance_onnx_ready": true` and `"enhance_backend_label"`. On an A5000 workstation run `verify_gpu_a5000.py` to capture GPU timing and write the pass/fail record (the `GPU (CUDA)` backend itself was verified on a real A5000 on 2026-12-27).
- Common packaging pitfalls: (1) `_ctypes` needs `Library\bin\ffi-8.dll` / `ffi-7.dll` (`build_app.py` searches the Python folder and common Anaconda/Miniconda paths automatically and adds them with `--add-binary`; missing → clear error); (2) system matplotlib must not leak in (excluded with `--exclude-module`); (3) OpenCV 5.1's `dnn_superres` only accepts ONNX and cannot read TF `.pb`, hence pinned to 4.11; (4) OpenCV 4.11 on Windows cannot open model files under non-ASCII paths, so `enhance.py` first copies the model to an ASCII path in the system temp folder; (5) in onedir `sys._MEIPASS` points to `CellCutter\_internal`, and the embedded config / models / CUDA DLLs rely on it — distribute the whole folder; (6) `ort.get_available_providers()` listing CUDA only means the DLLs exist, not that the driver works — `enhance.py` probes with a 69-byte minimal ONNX graph to avoid false GPU positives; (7) CUDA DLLs live in `_internal\onnxruntime\capi` next to the ORT provider and are loaded via `os.add_dll_directory` + `ort.preload_dlls`; (8) a fully self-contained onefile exe (2.76 GB) was tried and abandoned: every start unpacked about 3.94 GB to `%TEMP%`, abnormal exits left it behind and filled the 200 GB system drive.

---

## 11. FAQ

**Q: I want to crop again, but the program says files exist and skips them?**
A: By design it never overwrites existing files. First rename the cell line's `切割` folder (e.g. `切割_old`) or move it out of the data root (e.g. `D:\data\_old_outputs_xxx`), then rerun. **Do not delete — archiving lets you roll back.**

**Q: Why was a particular cell not cropped?**
A: The `comparison_summary.csv` report was removed together with the comparison-report feature; the run log shows cropped/skipped counts per original. To see which rule rejected it, temporarily inspect the `skipped` values of `crop_original()` in the source (`too_few_mitochondria_in_crop`, `mito_not_surrounding`, `merged_multilobed_nucleus`, `multiple_blue_nuclei`, `irregular_nucleus`, …). All thresholds are in the §7 table and can be tuned.

**Q: The run log stops updating after a few dozen lines — is it stuck?**
A: No. The old log box re-rendered only when the returned count changed; once the tail was capped at 60 entries it stopped repainting. The new version uses a monotonic event sequence number, so the log keeps scrolling. The progress bar denominator also matches the log denominator now (a single cell line no longer shows `92/1501` against `[59/299]`).

**Q: Will a job stop if I minimise the window, switch apps, or lock the screen?**
A: No. The old watchdog exited the process if the page sent no heartbeat for 15 s; the new one never exits while a job runs, and only exits when idle with no heartbeat for 10 minutes. If a page seems stuck at some progress, read the last lines of `%APPDATA%\CellCutterApp\job.log`: `[START]` without the matching `[DONE]` means that image is the culprit; if the process is gone, check Windows Event Viewer or just rerun (already cropped images are not overwritten).

**Q: What happens with a corrupt original image?**
A: `[ERROR]` is written to `job.log` and the UI log, the image is skipped automatically, the batch continues; `rows` still includes it at the end (with 0 crops).

**Q: Console shows garbled Chinese?**
A: Windows console uses the default code page when double-clicking the exe, so Chinese folder names appear as GBK; if a third-party terminal garbles it, switch the terminal encoding to GBK or use `run_crop.bat` (which sets `chcp 65001`).

**Q: Why is the output edge sometimes not 256 / 384?**
A: When the target cell's mitochondria extend beyond the base window, the window auto-expands (even edge length, never crossing the midline toward the nearest nucleus). Base sizes are in §5.

**Q: Can `CellCutter\` / `CellCropper.exe` be moved?**
A: The whole `CellCutter\` folder can be copied anywhere — its config is embedded, no external `config.json` needed; **but copying only `CellCutter.exe` does not work**. `CellCropper.exe` (CLI, unchanged) still expects `config.json` beside the exe, otherwise built-in defaults are used.

**Q: The APP opens as an Edge window — is that normal?**
A: Yes. It uses Edge's "app mode" standalone window (no address bar, no tabs), with sync and first-run prompts disabled. If system WebView2 works, `CellCutter\CellCutter.exe --webview` uses an embedded window. If port 8765 is taken, 8765–8794 are tried automatically.

**Q: APP vs CLI — which first? Do they conflict?**
A: No conflict: both share the same algorithm and config layering (default config file + `%APPDATA%\CellCutterApp\config.json` user override), only the entry point differs. Just don't run two crop jobs at once (the APP has a single-job lock).

**Q: Does HD enhancement overwrite crops?**
A: No. Enhancement reads `<cell line>\切割\` only and writes the sibling `<cell line>\高清切割\`; existing files are skipped and the UI shows the skip count.

**Q: HD enhancement is slow — what can I do?**
A: On an RTX A5000 workstation choose `auto` (or `gpu`) under «加速模式» to use CUDA; machines without an NVIDIA GPU fall back to CPU automatically. To go faster switch «超分模型» to «仅 Lanczos» (≈ 1 s/image) or test a single cell line first. Default LapSRN takes ≈ 8–60 s/image on CPU-only; run it in the background — minimising the page does not interrupt it.

**Q: Do I need to install CUDA on a new A5000 computer?**
A: No. CUDA 12.8 + cuDNN 9 runtimes are embedded in `CellCutter\_internal`; an NVIDIA driver ≥ 525 enables the GPU automatically. Copy the whole `CellCutter\` folder (≈ 4.0 GB), not just `CellCutter.exe`; nothing unpacks to `%TEMP%`, startup ≈ 11 s. «当前后端» showing `GPU (CUDA)` means acceleration is active; if it shows «GPU 不可用», update the NVIDIA driver.

**Q: Can enhanced images be used as raw data for intensity quantification?**
A: Not recommended. Denoising, super-resolution and sharpening alter pixel distributions; they are for visual inspection and display only. Use originals or raw crops for quantitative analysis and label enhanced images as such.

---

## 12. Maintenance and tuning tips

- **Double nuclei cropped by mistake**: the global strict profile (`max_defect_depth=17`, `max_defect_ratio=0.14`) and the single-nucleus hard gate (`min_blue_component_area` / `max_second_blue_ratio`) are on by default; tighten further by tuning `max_defect_depth` / `max_defect_ratio` in that cell line's `cell_line_overrides`.
- **Mitochondria bleeding from a neighbour**: lower that cell line's `max_mito_distance` and `mito_near_dilation` (HCT116 already has an override).
- **Too few crops**: loosen one parameter at a time — `min_neighbor_distance` (e.g. 125 → 100), `min_red_blue_ratio` (0.30 → 0.20), `min_mito_sectors` (8 → 6) — and verify just the affected cell line with `--cell-line`.
- **Add a new cell line**: register its edge in `BASE_SIZES` (source constant); the strict profile is global and inherited automatically. For extra special parameters, add a keyword key under `cell_line_overrides` in `config.json`.
- **After every change**: rerun the affected cell line and confirm single-nucleus crops and sizes in «结果浏览» plus the regression script `app\src\check_regression.py` before running the full batch.
