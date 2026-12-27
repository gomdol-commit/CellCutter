"""Faithful clarity enhancement for single-cell fluorescence crops.

Pipeline (per channel, blue = nucleus, red = mitochondria, green stays 0):
    denoise -> LapSRN x8 super-resolution (PSNR-oriented, no GAN) ->
    Lanczos resize to target size -> mild unsharp mask -> raw RGB TIFF.

Never overwrites an existing output file.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

MODEL_NAME = "LapSRN_x8.pb"
ONNX_MODEL_NAME = "LapSRN_x8.onnx"
OUTPUT_DIR_NAME = "高清切割"
DENOISE_H = {"off": 0.0, "light": 4.0, "medium": 8.0, "strong": 14.0}

_SR_CACHE: dict[str, object] = {}
_ORT_CACHE: dict[tuple[str, bool], object] = {}
_CUDA_OK: bool | None = None
# Minimal ONNX Identity graph used to probe real CUDA initialization.
_MIN_ONNX_PROBE = bytes.fromhex(
    "080b3a3b0a100a017812017922084964656e74697479120570726f6265"
    "5a0f0a0178120a0a08080112040a020801620f0a0179120a0a080801"
    "12040a02080142040a00100d"
)


def _bundle_base() -> Path:
    """Bundle root in a frozen (onedir) build, or app/src/ in development."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def model_path() -> Path:
    """Bundled TensorFlow model (fallback engine)."""
    return _bundle_base() / "models" / MODEL_NAME


def onnx_model_path() -> Path:
    """Bundled ONNX model used by ONNX Runtime (CUDA / CPU)."""
    return _bundle_base() / "models" / ONNX_MODEL_NAME


def prepare_runtime_dlls() -> None:
    """Make bundled CUDA/cuDNN DLLs discoverable in a frozen build (onedir _internal)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return
    capi = Path(meipass) / "onnxruntime" / "capi"
    dirs = [str(meipass)] + ([str(capi)] if capi.is_dir() else [])
    if hasattr(os, "add_dll_directory"):
        for d in dirs:
            os.add_dll_directory(d)
    path = os.environ.get("PATH", "")
    for d in reversed(dirs):
        if d.lower() not in path.lower():
            path = d + os.pathsep + path
    os.environ["PATH"] = path


def ort_module():
    """Import onnxruntime after unlocking bundled DLLs; return None if unavailable."""
    prepare_runtime_dlls()
    try:
        import onnxruntime as ort
    except Exception:
        return None
    try:
        ort.preload_dlls(directory=getattr(sys, "_MEIPASS", None) or "")
    except Exception:
        pass
    return ort


def cuda_available() -> bool:
    """True only when CUDAExecutionProvider actually initializes (driver OK)."""
    global _CUDA_OK
    if _CUDA_OK is not None:
        return _CUDA_OK
    ort = ort_module()
    if ort is None:
        _CUDA_OK = False
        return False
    try:
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            _CUDA_OK = False
        else:
            probe = ort.InferenceSession(_MIN_ONNX_PROBE, providers=["CUDAExecutionProvider"])
            _CUDA_OK = "CUDA" in str(probe.get_providers()[0])
    except Exception:
        _CUDA_OK = False
    return _CUDA_OK


def describe_backend(mode: str = "auto") -> str:
    """Human-readable backend status for UI / selftest without loading the model."""
    m = str(mode or "auto").lower()
    gpu = cuda_available()
    if m == "gpu":
        return "GPU (CUDA)" if gpu else "GPU 不可用（需 NVIDIA 驱动 >=525）"
    if m == "cpu":
        return "CPU (ONNX)" if onnx_model_path().is_file() and ort_module() is not None else "CPU (OpenCV)"
    if gpu and onnx_model_path().is_file():
        return "GPU (CUDA)"
    if onnx_model_path().is_file() and ort_module() is not None:
        return "CPU (ONNX)"
    return "CPU (OpenCV)"


def _ascii_model_path(path: Path) -> Path:
    """OpenCV 4.x dnn cannot open UTF-8 paths on Windows; stage an ASCII copy."""
    try:
        path.as_posix().encode("ascii")
        return path
    except UnicodeEncodeError:
        cache = Path(tempfile.gettempdir()) / ("cellcutter_" + path.name)
        if not cache.is_file() or cache.stat().st_size != path.stat().st_size:
            shutil.copy2(path, cache)
        return cache


def get_superres(path: Path):
    """Load and cache the LapSRN x8 model (one instance per path)."""
    from cv2 import dnn_superres

    key = str(path)
    if key not in _SR_CACHE:
        readable = _ascii_model_path(path)
        if not readable.is_file():
            raise FileNotFoundError(f"Super-resolution model missing: {path}")
        sr = dnn_superres.DnnSuperResImpl_create()
        sr.readModel(str(readable))
        sr.setModel("lapsrn", 8)
        _SR_CACHE[key] = sr
    return _SR_CACHE[key]


def get_ort_session(path: Path, prefer_gpu: bool = True):
    """Load and cache an ONNX Runtime session; returns (session, label)."""
    ort = ort_module()
    if ort is None:
        raise RuntimeError("onnxruntime is not available")
    if not path.is_file():
        raise FileNotFoundError(f"ONNX super-resolution model missing: {path}")
    providers = [p for p in ort.get_available_providers()]
    use_gpu = bool(prefer_gpu and "CUDAExecutionProvider" in providers)
    ordered = ["CUDAExecutionProvider"] if use_gpu else ["CPUExecutionProvider"]
    key = (str(path), use_gpu)
    if key not in _ORT_CACHE:
        _ORT_CACHE[key] = ort.InferenceSession(str(path), providers=ordered)
    sess = _ORT_CACHE[key]
    label = "GPU (CUDA)" if "CUDA" in str(sess.get_providers()[0]) else "CPU (ONNX)"
    return sess, label


def resolve_superres(backend: str, sr_model: Path | None = None):
    """Resolve backend mode -> (label, upsample_fn | None).

    upsample_fn maps a uint8 single-channel array to its 8x uint8 counterpart.
    None means Lanczos-only fallback.
    """
    mode = str(backend or "auto").strip().lower()
    if mode not in ("auto", "cpu", "gpu"):
        raise ValueError(f"Unknown enhance_backend: {backend}")

    onnx = (sr_model.parent / ONNX_MODEL_NAME) if sr_model else onnx_model_path()
    pb = sr_model or model_path()

    if onnx.is_file() and ort_module() is not None:
        gpu = cuda_available()
        if mode == "gpu" and not gpu:
            raise RuntimeError("GPU 加速不可用：未检测到 CUDAExecutionProvider（需 NVIDIA 驱动 >= 525）")
        try:
            sess, label = get_ort_session(onnx, prefer_gpu=(mode != "cpu"))
        except Exception:
            if mode == "gpu":
                raise RuntimeError("无法初始化 CUDAExecutionProvider，请检查 NVIDIA 驱动版本")
            sess, label = get_ort_session(onnx, prefer_gpu=False)
        if mode == "gpu" and label != "GPU (CUDA)":
            raise RuntimeError("无法初始化 CUDAExecutionProvider，请检查 NVIDIA 驱动版本")

        def _upsample_ort(ch: np.ndarray) -> np.ndarray:
            x = (ch.astype(np.float32) / 255.0)[None, None, :, :]
            y = sess.run(["output"], {"input": x})[0]
            return np.clip(np.round(y[0, 0] * 255.0), 0, 255).astype(np.uint8)

        return label, _upsample_ort

    if mode == "gpu":
        raise RuntimeError("GPU 加速不可用：未内置 ONNX 运行时或模型")

    if pb.is_file():
        sr = get_superres(pb)

        def _upsample_cv(ch: np.ndarray) -> np.ndarray:
            return sr.upsample(ch)

        return "CPU (OpenCV)", _upsample_cv

    return "CPU (Lanczos)", None


def _denoise_channel(ch: np.ndarray, strength: str) -> np.ndarray:
    h = DENOISE_H.get(str(strength).lower(), DENOISE_H["medium"])
    if h <= 0:
        return ch
    return cv2.fastNlMeansDenoising(ch, None, h, 7, 21)


def _resize_lanczos(ch: np.ndarray, size: int) -> np.ndarray:
    if ch.shape[0] == size and ch.shape[1] == size:
        return ch
    return cv2.resize(ch, (size, size), interpolation=cv2.INTER_LANCZOS4)


def _as_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _sharpen(ch: np.ndarray, amount: float) -> np.ndarray:
    if amount <= 0:
        return ch
    blur = cv2.GaussianBlur(ch, (0, 0), 1.0)
    return cv2.addWeighted(ch, 1.0 + amount, blur, -amount, 0)


def enhance_array(
    rgb: np.ndarray,
    target_size: int = 1536,
    denoise: str = "medium",
    sharpness: float = 0.30,
    use_sr: bool = True,
    sr_model: Path | None = None,
    backend: str = "auto",
) -> tuple[np.ndarray, str]:
    """Enhance an 8-bit RGB fluorescence crop; returns (rgb_out, method)."""
    size = max(256, min(4096, int(target_size)))
    rgb = np.asarray(rgb, dtype=np.uint8)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("Expected an 8-bit RGB image")

    label = "CPU (Lanczos)"
    upsample = None
    if use_sr:
        try:
            label, upsample = resolve_superres(backend, sr_model)
        except Exception:
            if str(backend).lower() == "gpu":
                raise
            label, upsample = "CPU (Lanczos)", None

    method = f"lapsrn_x8+lanczos[{label}]" if upsample is not None else "denoise+lanczos"

    out = np.zeros((size, size, 3), dtype=np.uint8)
    # Channel order in RGB array: R = mitochondria (0), G = 0 (1), B = nucleus (2).
    for idx in (0, 2):
        ch = _denoise_channel(rgb[:, :, idx], denoise)
        if upsample is not None:
            ch = upsample(ch)
        ch = _resize_lanczos(ch, size)
        out[:, :, idx] = _sharpen(ch, float(sharpness))
    return out, method


def enhance_file(
    src: Path,
    dst: Path,
    cfg: dict | None = None,
    sr_model: Path | None = None,
) -> dict:
    """Enhance one TIFF file; never overwrite an existing destination."""
    cfg = cfg or {}
    started = time.time()
    result = {
        "ok": False,
        "skipped": False,
        "name": src.name,
        "size": 0,
        "bytes": 0,
        "method": "",
        "seconds": 0.0,
        "error": "",
    }
    if dst.is_file():
        result["skipped"] = True
        result["ok"] = True
        return result
    try:
        with Image.open(src) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.uint8)
        out, method = enhance_array(
            rgb,
            target_size=int(cfg.get("enhance_target_size", 1536)),
            denoise=str(cfg.get("enhance_denoise", "medium")),
            sharpness=float(cfg.get("enhance_sharpness", 0.30)),
            use_sr=_as_bool(cfg.get("enhance_use_sr", True)),
            sr_model=sr_model,
            backend=str(cfg.get("enhance_backend", "auto")),
        )
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(out, mode="RGB").save(dst, format="TIFF", compression=None)
        st = dst.stat()
        result.update({
            "ok": True,
            "size": out.shape[0],
            "bytes": st.st_size,
            "method": method,
            "seconds": round(time.time() - started, 2),
        })
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        result["seconds"] = round(time.time() - started, 2)
    return result


def scan_enhance(root: str, cfg: dict, only_cell_line: str | None = None) -> dict:
    """Count crop inputs and existing enhanced outputs for a root directory."""
    from cell_cropper import cell_line_contains

    p = Path(root)
    if not root or not p.is_dir():
        return {"valid": False, "error": "目录不存在", "cell_lines": [], "total": 0}
    lines = []
    total = 0
    out_dir_name = str(cfg.get("enhance_output_dir", OUTPUT_DIR_NAME))
    for d in sorted(x for x in p.iterdir() if x.is_dir()):
        if only_cell_line and not cell_line_contains(d.name, only_cell_line):
            continue
        cut = d / "切割"
        if not cut.is_dir():
            continue
        crops = sorted(cut.glob("*.tif"))
        if not crops:
            continue
        enhanced = d / out_dir_name
        done = len(list(enhanced.glob("*.tif"))) if enhanced.is_dir() else 0
        lines.append({"name": d.name, "crops": len(crops), "enhanced": done})
        total += len(crops)
    if not lines:
        return {"valid": False, "error": "未找到包含 切割 文件夹的细胞系目录", "cell_lines": [], "total": 0}
    return {"valid": True, "error": "", "cell_lines": lines, "total": total}


def process_root(
    root: Path,
    cfg: dict,
    only_cell_line: str | None = None,
    progress=None,
) -> dict:
    """Enhance all crops under <root>/<cell_line>/切割 into <cell_line>/高清切割."""
    from cell_cropper import cell_line_contains

    info = scan_enhance(str(root), cfg, only_cell_line)
    if not info["valid"]:
        return {"processed": 0, "skipped": 0, "errors": 0, "seconds": 0.0, "error": info["error"]}
    out_dir_name = str(cfg.get("enhance_output_dir", OUTPUT_DIR_NAME))
    started = time.time()
    done = skipped = errors = 0
    for line in info["cell_lines"]:
        name = line["name"]
        if only_cell_line and not cell_line_contains(name, only_cell_line):
            continue
        if progress:
            progress({"type": "cell_line", "cell_line": name, "total": line["crops"]})
        cut = root / name / "切割"
        out = root / name / out_dir_name
        for src in sorted(cut.glob("*.tif")):
            res = enhance_file(src, out / src.name, cfg)
            if res["ok"]:
                if res["skipped"]:
                    skipped += 1
                else:
                    done += 1
            else:
                errors += 1
            if progress:
                progress({
                    "type": "progress",
                    "cell_line": name,
                    "image": src.name,
                    "done": done + skipped + errors,
                    "total": info["total"],
                    "skipped": skipped,
                    "errors": errors,
                    "bytes": res["bytes"],
                    "method": res["method"],
                    "seconds": res["seconds"],
                    "error": res["error"],
                })
    return {
        "processed": done,
        "skipped": skipped,
        "errors": errors,
        "seconds": round(time.time() - started, 2),
        "error": "",
    }


def main() -> int:
    """Single-image CLI for tuning and verification."""
    import argparse

    ap = argparse.ArgumentParser(description="Enhance one single-cell crop TIFF")
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--size", type=int, default=1536)
    ap.add_argument("--denoise", default="medium", choices=sorted(DENOISE_H))
    ap.add_argument("--sharpness", type=float, default=0.30)
    ap.add_argument("--no-sr", action="store_true")
    ap.add_argument("--model", type=Path, default=None)
    ap.add_argument("--backend", default="auto", choices=["auto", "cpu", "gpu"])
    args = ap.parse_args()
    cfg = {
        "enhance_target_size": args.size,
        "enhance_denoise": args.denoise,
        "enhance_sharpness": args.sharpness,
        "enhance_use_sr": not args.no_sr,
        "enhance_backend": args.backend,
    }
    res = enhance_file(args.src, args.dst, cfg, args.model)
    print(res)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
