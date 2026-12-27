"""CellCutterApp - desktop GUI for the single-cell cropper.

Architecture: pywebview window (WebView2) + local dark-theme web UI.
The heavy lifting stays in cell_cropper.py (same code path as the CLI).
Data dir: %APPDATA%\\CellCutterApp (settings.json, app.log).
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "CellCutterApp"
VERSION = "1.2.0"

if getattr(sys, "frozen", False):
    RES_DIR = Path(sys._MEIPASS)
    APP_HOME = Path(sys.executable).resolve().parent
else:
    RES_DIR = Path(__file__).resolve().parent
    APP_HOME = RES_DIR

sys.path.insert(0, str(RES_DIR))
if not getattr(sys, "frozen", False):
    # dev run: source tree lives in F:\切割脚本\切割脚本
    sys.path.insert(0, str(RES_DIR.parent.parent / "切割脚本"))

DATA_HOME = Path(os.environ.get("APPDATA", str(APP_HOME))) / APP_NAME
DATA_HOME.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA_HOME / "settings.json"
LOG_FILE = DATA_HOME / "app.log"
JOB_LOG_FILE = DATA_HOME / "job.log"


def append_job_log(text: str) -> None:
    """Append one timestamped line to the unbounded per-job log file."""
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with JOB_LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {text}\n")
    except OSError:
        pass


def watchdog_should_exit(
    now: float,
    started: float,
    last_ping: float,
    job_running: bool,
    idle_grace: float = 600.0,
    startup_grace: float = 30.0,
) -> bool:
    """Never exit while a job is running; exit only after a long idle gap."""
    if job_running:
        return False
    return (now - started) > startup_grace and (now - last_ping) > idle_grace

# In windowed mode sys.stdout/stderr are None; redirect to a log file so that
# prints inside cell_cropper never crash.
try:
    if sys.stdout is None:
        sys.stdout = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
except Exception:
    pass

import cell_cropper as cc  # noqa: E402  (after sys.path setup)
import enhance as enh  # noqa: E402  (after sys.path setup)

try:
    import webview  # noqa: E402
except Exception:  # pragma: no cover - allows selftest without webview
    webview = None


# ---------------------------------------------------------------------------
# Settings persistence
# ---------------------------------------------------------------------------


def load_settings() -> dict:
    try:
        if SETTINGS_FILE.is_file():
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"root": "", "recent": []}


def save_settings(data: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def remember_root(root: str) -> dict:
    st = load_settings()
    st["root"] = root
    recent = [r for r in st.get("recent", []) if r != root]
    recent.insert(0, root)
    st["recent"] = recent[:8]
    save_settings(st)
    return st


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def scan_root(root: str, cfg: dict, only_cell_line: str | None = None) -> dict:
    """Return cell-line overview for a root directory."""
    p = Path(root)
    if not root or not p.is_dir():
        return {"valid": False, "error": "目录不存在", "cell_lines": [], "total_images": 0}
    lines = []
    total = 0
    for d in sorted(x for x in p.iterdir() if x.is_dir()):
        if only_cell_line and not cc.cell_line_contains(d.name, only_cell_line):
            continue
        orig = d / "原图"
        if not orig.is_dir():
            continue
        images = len(list(orig.glob("*.tif")))
        cut = d / "切割"
        crops = len(list(cut.glob("*.tif"))) if cut.is_dir() else 0
        cell_cfg = dict(cfg)
        strict = []
        for key, override in (cfg.get("cell_line_overrides") or {}).items():
            if cc.cell_line_contains(d.name, key):
                cell_cfg.update(override)
                strict.append(key)
                break
        depth = float(cell_cfg.get("max_defect_depth", 0) or 0)
        ratio = float(cell_cfg.get("max_defect_ratio", 0) or 0)
        if depth > 0 and ratio > 0:
            g_depth = float(cfg.get("max_defect_depth", 0) or 0)
            g_ratio = float(cfg.get("max_defect_ratio", 0) or 0)
            prefix = "全局" if (depth == g_depth and ratio == g_ratio) else "严格"
            strict.insert(0, f"{prefix} {depth:g}/{ratio:g}")
        lines.append(
            {
                "name": d.name,
                "images": images,
                "crops": crops,
                "base_size": cc.resolve_base_size(d.name, cfg),
                "strict": strict,
                "cut_exists": cut.is_dir(),
            }
        )
        total += images
    if not lines:
        return {"valid": False, "error": "未找到包含 原图 文件夹的细胞线目录", "cell_lines": [], "total_images": 0}
    return {"valid": True, "error": "", "cell_lines": lines, "total_images": total}


def thumb_data_uri(path: Path, max_size: int = 220) -> str:
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        if max_size and max(im.size) > max_size:
            im.thumbnail((max_size, max_size))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------------------
# Native Windows folder picker (no third-party dependency)
# ---------------------------------------------------------------------------


def _com_call(obj, index: int, restype, argtypes, *args):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0]
    addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    fn = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(addr)
    return fn(obj, *args)


def pick_folder_native(title: str = "选择文件夹") -> str:
    """Show the modern Windows folder picker (IFileOpenDialog) and return the path.

    Used in Edge-app / browser mode where no pywebview window exists.
    Returns "" when the user cancels or the dialog cannot be created.
    """
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    ole32 = ctypes.windll.ole32
    user32 = ctypes.windll.user32
    clsid = GUID(0xDC1C5A9C, 0xE88A, 0x4DDE,
                 (ctypes.c_ubyte * 8)(0xA5, 0xA1, 0x60, 0xF8, 0x2A, 0x20, 0xAE, 0xF7))
    iid = GUID(0xD57C7288, 0xD4AD, 0x4768,
               (ctypes.c_ubyte * 8)(0xBE, 0x02, 0x9D, 0x96, 0x95, 0x32, 0xD9, 0x60))
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

    init_hr = ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        dlg = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(dlg))
        if hr != 0 or not dlg.value:
            return ""
        try:
            options = wintypes.DWORD(0)
            _com_call(dlg, 10, ctypes.c_long, [ctypes.POINTER(wintypes.DWORD)], ctypes.byref(options))
            # FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST
            _com_call(dlg, 9, ctypes.c_long, [wintypes.DWORD], options.value | 0x20 | 0x40 | 0x800)
            _com_call(dlg, 17, ctypes.c_long, [ctypes.c_wchar_p], title)
            owner = user32.GetForegroundWindow()
            show_hr = _com_call(dlg, 3, ctypes.c_long, [wintypes.HWND], owner)
            if show_hr != 0:
                return ""
            item = ctypes.c_void_p()
            if _com_call(dlg, 20, ctypes.c_long, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(item)) != 0 or not item.value:
                return ""
            try:
                name = ctypes.c_void_p()
                # SIGDN_FILESYSPATH
                if _com_call(item, 5, ctypes.c_long, [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)], 0x80058000, ctypes.byref(name)) != 0 or not name.value:
                    return ""
                path = ctypes.wstring_at(name.value)
                ole32.CoTaskMemFree(name)
                return path or ""
            finally:
                _com_call(item, 2, ctypes.c_ulong, [])
        finally:
            _com_call(dlg, 2, ctypes.c_ulong, [])
    finally:
        if init_hr in (0, 1):
            ole32.CoUninitialize()


# ---------------------------------------------------------------------------
# JS API
# ---------------------------------------------------------------------------


class Api:
    def __init__(self) -> None:
        self._window = None
        self._lock = threading.Lock()
        self._job = {"state": "idle", "done": 0, "total": 0, "cell_line": "", "image": "", "rows": 0,
                     "error": "", "logs": [], "log_seq": 0, "started": 0.0, "finished": 0.0}
        self._enh_job = {"state": "idle", "done": 0, "total": 0, "cell_line": "", "image": "",
                         "processed": 0, "skipped": 0, "errors": 0, "error": "",
                         "logs": [], "log_seq": 0, "started": 0.0, "finished": 0.0}

    # -- bootstrap ---------------------------------------------------------
    def get_bootstrap(self) -> dict:
        cfg = cc.load_config()
        st = load_settings()
        return {
            "version": VERSION,
            "settings": st,
            "config": cfg,
            "config_path": str(cc.config_path()),
            "data_home": str(DATA_HOME),
            "base_sizes": cc.BASE_SIZES,
            "enhance_model_ready": enh.model_path().is_file(),
            "enhance_onnx_ready": enh.onnx_model_path().is_file(),
            "enhance_backend": str(cfg.get("enhance_backend", "auto")),
            "enhance_gpu_available": enh.cuda_available(),
            "enhance_backend_label": enh.describe_backend(str(cfg.get("enhance_backend", "auto"))),
            "enhance_output_dir": str(cfg.get("enhance_output_dir", enh.OUTPUT_DIR_NAME)),
        }

    def pick_folder(self) -> str:
        if webview is not None and self._window is not None:
            try:
                res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
                if isinstance(res, (list, tuple)):
                    return res[0] if res else ""
                return res or ""
            except Exception:
                pass
        try:
            return pick_folder_native("选择原图根目录")
        except Exception as exc:  # noqa: BLE001
            try:
                print("[pick_folder] failed:", exc)
            except Exception:
                pass
            return ""

    # -- root / settings ---------------------------------------------------
    def set_root(self, root: str) -> dict:
        root = (root or "").strip().strip('"')
        cfg = cc.load_config()
        info = scan_root(root, cfg)
        if info["valid"]:
            st = remember_root(root)
            info["settings"] = st
        else:
            info["settings"] = load_settings()
        return info

    def scan_root(self, root: str) -> dict:
        return scan_root((root or "").strip().strip('"'), cc.load_config())

    # -- job control -------------------------------------------------------
    def start_job(self, root: str, cell_line: str = "") -> dict:
        root = (root or "").strip().strip('"')
        cfg = cc.load_config()
        info = scan_root(root, cfg, cell_line or None)
        if not info["valid"]:
            return {"started": False, "error": info["error"]}
        with self._lock:
            if self._job["state"] == "running":
                return {"started": False, "error": "已有任务在运行"}
            self._job = {"state": "running", "done": 0, "total": info["total_images"], "cell_line": "",
                         "image": "", "rows": 0, "error": "", "logs": [], "log_seq": 0,
                         "started": time.time(), "finished": 0.0}
        remember_root(root)
        threading.Thread(target=self._run_job, args=(root, cell_line or None), daemon=True).start()
        return {"started": True, "error": ""}

    def _run_job(self, root: str, only: str | None) -> None:
        append_job_log(
            f"===== JOB START root={root} cell_line={only or 'ALL'} config={cc.config_path()} ====="
        )
        try:
            cfg = cc.load_config()

            def cb(ev: dict) -> None:
                etype = ev.get("type")
                if etype == "cell_line":
                    append_job_log(
                        f"[CELL LINE] {ev.get('cell_line', '')} base_size={ev.get('base_size', '')}"
                    )
                elif etype == "image_start":
                    append_job_log(
                        f"[START] {ev.get('cell_line', '')}/{ev.get('image', '')} "
                        f"({int(ev.get('done', 0)) + 1}/{ev.get('total', '')})"
                    )
                elif etype == "progress":
                    if ev.get("error"):
                        append_job_log(
                            f"[ERROR] {ev.get('cell_line', '')}/{ev.get('image', '')}: {ev.get('error')}"
                        )
                    else:
                        append_job_log(
                            f"[DONE] {ev.get('cell_line', '')}/{ev.get('image', '')} "
                            f"auto={ev.get('auto', 0)} skipped={ev.get('skipped', 0)} "
                            f"({ev.get('done', '')}/{ev.get('total', '')})"
                        )
                elif etype == "finished":
                    append_job_log(f"[FINISHED] rows={ev.get('rows', '')}")
                with self._lock:
                    j = self._job
                    j["logs"].append(ev)
                    j["log_seq"] += 1
                    if len(j["logs"]) > 400:
                        j["logs"] = j["logs"][-300:]
                    if etype == "cell_line":
                        j["cell_line"] = ev.get("cell_line", "")
                    elif etype == "progress":
                        j["done"] = ev.get("done", j["done"])
                        j["cell_line"] = ev.get("cell_line", j["cell_line"])
                        j["image"] = ev.get("image", "")

            rows = cc.process_root(Path(root), cfg, only_cell_line=only, progress=cb)
            with self._lock:
                self._job["state"] = "done"
                self._job["rows"] = len(rows)
                self._job["finished"] = time.time()
            append_job_log(f"===== JOB DONE rows={len(rows)} =====")
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._job["state"] = "error"
                self._job["error"] = f"{exc}\n{traceback.format_exc(limit=3)}"
                self._job["finished"] = time.time()
            append_job_log(f"===== JOB ERROR {exc} =====")
            append_job_log(traceback.format_exc(limit=5))

    def get_job(self) -> dict:
        with self._lock:
            j = dict(self._job)
            # log_seq is monotonic: the UI must re-render on new events even
            # when the returned tail stays capped at 60 entries.
            j["logs"] = list(self._job["logs"][-60:])
        return j

    # -- outputs -----------------------------------------------------------
    def list_outputs(self, root: str, cell_line: str) -> list:
        cut_dir = Path(root) / cell_line / "切割"
        if not cut_dir.is_dir():
            return []
        items = []
        for f in sorted(cut_dir.glob("*.tif")):
            try:
                st = f.stat()
                items.append({"name": f.name, "size": st.st_size, "mtime": st.st_mtime})
            except OSError:
                continue
        return items

    def get_image(self, root: str, cell_line: str, name: str, max_size: int = 480) -> str:
        p = Path(root) / cell_line / "切割" / Path(name).name
        try:
            return thumb_data_uri(p, int(max_size))
        except Exception:
            return ""

    def open_folder(self, path: str) -> bool:
        try:
            p = Path(path)
            if not p.exists():
                return False
            os.startfile(str(p))  # type: ignore[attr-defined]
            return True
        except Exception:
            return False

    # -- clarity enhancement ----------------------------------------------
    def get_enhance_overview(self, root: str, cell_line: str = "") -> dict:
        return enh.scan_enhance((root or "").strip().strip('"'), cc.load_config(), cell_line or None)

    def start_enhance(self, root: str, cell_line: str = "", opts: str | dict | None = None) -> dict:
        root = (root or "").strip().strip('"')
        cfg = cc.load_config()
        if opts:
            try:
                extra = json.loads(opts) if isinstance(opts, str) else dict(opts)
                if isinstance(extra, dict):
                    cfg.update({k: v for k, v in extra.items() if k.startswith("enhance_")})
            except Exception as exc:  # noqa: BLE001
                return {"started": False, "error": f"参数无效：{exc}"}
        info = enh.scan_enhance(root, cfg, cell_line or None)
        if not info["valid"]:
            return {"started": False, "error": info["error"]}
        with self._lock:
            if self._job["state"] == "running" or self._enh_job["state"] == "running":
                return {"started": False, "error": "已有任务在运行"}
            self._enh_job = {
                "state": "running", "done": 0, "total": info["total"], "cell_line": "", "image": "",
                "processed": 0, "skipped": 0, "errors": 0, "error": "",
                "logs": [], "log_seq": 0, "started": time.time(), "finished": 0.0,
            }
        remember_root(root)
        threading.Thread(target=self._run_enhance, args=(root, cell_line or None, cfg), daemon=True).start()
        return {"started": True, "error": "", "total": info["total"]}

    def _run_enhance(self, root: str, only: str | None, cfg: dict) -> None:
        out_dir = str(cfg.get("enhance_output_dir", enh.OUTPUT_DIR_NAME))
        append_job_log(f"===== ENHANCE START root={root} cell_line={only or 'ALL'} out={out_dir} =====")

        def cb(ev: dict) -> None:
            etype = ev.get("type")
            if etype == "cell_line":
                append_job_log(f"[ENHANCE CELL LINE] {ev.get('cell_line', '')} crops={ev.get('total', '')}")
            elif etype == "progress":
                if ev.get("error"):
                    append_job_log(f"[ENHANCE ERROR] {ev.get('cell_line', '')}/{ev.get('image', '')}: {ev['error']}")
                elif ev.get("skipped"):
                    return
                else:
                    append_job_log(
                        f"[ENHANCE DONE] {ev.get('cell_line', '')}/{ev.get('image', '')} "
                        f"{ev.get('bytes', 0)} B {ev.get('method', '')} {ev.get('seconds', 0)}s "
                        f"({ev.get('done', '')}/{ev.get('total', '')})"
                    )
            with self._lock:
                j = self._enh_job
                j["logs"].append(ev)
                j["log_seq"] += 1
                if len(j["logs"]) > 400:
                    j["logs"] = j["logs"][-300:]
                if etype == "cell_line":
                    j["cell_line"] = ev.get("cell_line", "")
                elif etype == "progress":
                    j["done"] = ev.get("done", j["done"])
                    j["cell_line"] = ev.get("cell_line", j["cell_line"])
                    j["image"] = ev.get("image", "")
                    j["processed"] = sum(1 for x in j["logs"] if x.get("type") == "progress" and not x.get("error") and not x.get("skipped"))
                    j["skipped"] = sum(1 for x in j["logs"] if x.get("type") == "progress" and x.get("skipped"))
                    j["errors"] = sum(1 for x in j["logs"] if x.get("type") == "progress" and x.get("error"))

        try:
            res = enh.process_root(Path(root), cfg, only_cell_line=only, progress=cb)
            with self._lock:
                self._enh_job.update({
                    "state": "done",
                    "processed": res["processed"],
                    "skipped": res["skipped"],
                    "errors": res["errors"],
                    "finished": time.time(),
                })
            append_job_log(
                f"===== ENHANCE DONE processed={res['processed']} skipped={res['skipped']} "
                f"errors={res['errors']} seconds={res['seconds']} ====="
            )
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._enh_job["state"] = "error"
                self._enh_job["error"] = f"{exc}\n{traceback.format_exc(limit=3)}"
                self._enh_job["finished"] = time.time()
            append_job_log(f"===== ENHANCE ERROR {exc} =====")
            append_job_log(traceback.format_exc(limit=5))

    def get_enhance_job(self) -> dict:
        with self._lock:
            j = dict(self._enh_job)
            j["logs"] = list(self._enh_job["logs"][-60:])
        return j

    def _enhanced_dir(self, root: str, cell_line: str) -> Path:
        name = str(cc.load_config().get("enhance_output_dir", enh.OUTPUT_DIR_NAME))
        return Path(root) / cell_line / name

    def list_enhanced(self, root: str, cell_line: str) -> list:
        d = self._enhanced_dir(root, cell_line)
        if not d.is_dir():
            return []
        items = []
        for f in sorted(d.glob("*.tif")):
            try:
                st = f.stat()
                items.append({"name": f.name, "size": st.st_size, "mtime": st.st_mtime})
            except OSError:
                continue
        return items

    def get_enhanced_image(self, root: str, cell_line: str, name: str, max_size: int = 480) -> str:
        p = self._enhanced_dir(root, cell_line) / Path(name).name
        try:
            return thumb_data_uri(p, int(max_size))
        except Exception:
            return ""

    def open_enhance_dir(self, root: str, cell_line: str) -> bool:
        try:
            d = self._enhanced_dir(root, cell_line)
            if not d.is_dir():
                d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))  # type: ignore[attr-defined]
            return True
        except Exception:
            return False

    # -- config ------------------------------------------------------------
    def get_config(self) -> dict:
        return {"config": cc.load_config(), "path": str(cc.config_path())}

    def save_config(self, raw: str) -> dict:
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(data, dict):
                return {"ok": False, "error": "配置必须是 JSON 对象"}
            # Persist only keys that differ from the embedded defaults so future
            # default updates are not shadowed by a full snapshot.
            embedded = cc.load_embedded_config()
            overrides = {
                k: v for k, v in data.items()
                if k not in embedded or embedded[k] != v
            }
            path = cc.config_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"ok": True, "error": "", "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------


def run_selftest(root: str, out_path: str) -> int:
    """Headless check for packaged exe: scan + config load."""
    result = {"ok": False, "version": VERSION, "error": ""}
    try:
        api = Api()
        cfg = cc.load_config()
        info = scan_root(root, cfg)
        result.update({
            "scan": info,
            "config": cfg,
            "config_path": str(cc.config_path()),
            "embedded_config_path": str(cc.embedded_config_path()),
            "enhance_model_ready": enh.model_path().is_file(),
            "enhance_onnx_ready": enh.onnx_model_path().is_file(),
            "enhance_gpu_available": enh.cuda_available(),
            "enhance_backend": str(cfg.get("enhance_backend", "auto")),
            "enhance_backend_label": enh.describe_backend(str(cfg.get("enhance_backend", "auto"))),
            "api_ready": api.get_bootstrap().get("version") == VERSION,
        })
        result["ok"] = bool(info.get("valid"))
        if not result["ok"]:
            result["error"] = info.get("error", "")
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{exc}\n{traceback.format_exc(limit=3)}"
    try:
        Path(out_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return 0 if result["ok"] else 1


# ---------------------------------------------------------------------------
# Local HTTP server + launcher (browser/Edge-app mode is the reliable default;
# --webview uses the pywebview shell when WebView2 is available)
# ---------------------------------------------------------------------------

WEB_DIR = RES_DIR / "web"

STATE = {"last_ping": 0.0, "started": 0.0}
API: "Api | None" = None

STATIC_FILES = {
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/icon.png": ("icon.png", "image/png"),
    "/hero.jpg": ("hero.jpg", "image/jpeg"),
    "/side_cells.png": ("side_cells.png", "image/png"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = "CellCutterApp"

    def log_message(self, fmt, *args):  # silence request logging
        pass

    def _send_bytes(self, code: int, data: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send(self, code: int, body: str, ctype: str = "application/json; charset=utf-8") -> None:
        self._send_bytes(code, body.encode("utf-8"), ctype)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
                self._send(200, html, "text/html; charset=utf-8")
            except Exception as exc:
                self._send(500, str(exc), "text/plain; charset=utf-8")
        elif path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            try:
                self._send_bytes(200, (WEB_DIR / name).read_bytes(), ctype)
            except Exception as exc:
                self._send(404, str(exc), "text/plain; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        STATE["last_ping"] = time.time()
        if self.path == "/api/ping":
            self._send(200, json.dumps({"ok": True}))
            return
        if not self.path.startswith("/api/") or API is None:
            self._send(404, json.dumps({"error": "not found"}))
            return
        method = self.path[5:]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw or b"{}")
            args = payload.get("args", [])
            fn = getattr(API, method, None)
            if not callable(fn) or method.startswith("_") or method == "quit":
                self._send(404, json.dumps({"error": "unknown method"}))
                return
            result = fn(*args)
            self._send(200, json.dumps(result, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            self._send(500, json.dumps({"error": str(exc)}, ensure_ascii=False))


def find_port(start: int = 8765) -> int:
    for port in range(start, start + 30):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    return 0


def launch_browser(url: str) -> str:
    """Open the UI in an Edge app window (no tabs/address bar) or default browser."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    profile = DATA_HOME / "edge-profile"
    for cand in candidates:
        if os.path.isfile(cand):
            try:
                subprocess.Popen(
                    [cand, f"--app={url}", f"--user-data-dir={profile}",
                     "--window-size=1440,920", "--no-first-run", "--disable-sync",
                     "--disable-background-networking", "--disable-component-update",
                     "--disable-features=msEdgeSmartScreen,msEdgeSignin,msEdgeSync,"
                     "msEdgeFirstRun,msEdgeIdentityFRE,msEdgeImplicitSignin"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return "edge-app"
            except Exception:
                pass
    webbrowser.open(url)
    return "browser"


def main() -> int:
    global API
    if "--selftest" in sys.argv:
        idx = sys.argv.index("--selftest")
        out = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else str(DATA_HOME / "selftest.json")
        root = sys.argv[idx + 2] if len(sys.argv) > idx + 2 else r"F:\test单细胞切割"
        return run_selftest(root, out)

    port = find_port()
    if not port:
        print("[ERROR] no free port for local UI server")
        return 1
    API = Api()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    STATE["started"] = time.time()
    STATE["last_ping"] = time.time()

    if "--webview" in sys.argv and webview is not None:
        window = webview.create_window(
            "CellCutter", url=url, js_api=API,
            width=1440, height=920, min_size=(1100, 720), background_color="#0f1115",
        )
        API._window = window
        webview.start(gui="edgechromium")
        return 0

    if "--headless" not in sys.argv:
        launch_browser(url)
    # Watchdog: never exit while a job is running. Only shut down after the UI
    # has been closed/idle for a long grace period (10 min), so throttled or
    # minimized browser timers can never kill a batch mid-run.
    while True:
        time.sleep(2)
        with API._lock:
            job_running = API._job["state"] == "running" or API._enh_job["state"] == "running"
        if watchdog_should_exit(time.time(), STATE["started"], STATE["last_ping"], job_running):
            break
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
