"""GPU acceleration check to run on the RTX A5000 workstation.

Usage:
    python verify_gpu_a5000.py [CellCutter.exe] [sample_crop.tif]

Verifies:
  * embedded ONNX model and CUDA runtime load from the onedir bundle
  * actual backend is GPU (CUDA)
  * one 256x256 crop enhancement finishes in <= 2.0 s and produces > 5 MB TIFF
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_enhance import MIN_BYTES, find_server, post_json  # noqa: E402


def main() -> int:
    here = Path(__file__).resolve().parent
    exe = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (here.parent / "CellCutter" / "CellCutter.exe").resolve()
    sample = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else (Path.cwd() / "1_cell2.tif").resolve()
    if not exe.is_file() or not sample.is_file():
        print("[ERROR] exe or sample not found:", exe, sample)
        print("        usage: verify_gpu_a5000.py [CellCutter.exe] [sample_crop.tif]")
        return 2

    iso = Path(tempfile.mkdtemp(prefix="cellcutter_gpu_verify_"))
    isolated_dir = iso / exe.parent.name
    shutil.copytree(exe.parent, isolated_dir)
    isolated = isolated_dir / exe.name
    appdata = iso / "appdata"
    (appdata / "CellCutterApp").mkdir(parents=True, exist_ok=True)
    (appdata / "CellCutterApp" / "config.json").write_text("{}", encoding="utf-8")
    env = dict(os.environ, APPDATA=str(appdata))

    report = {"exe": str(exe), "gpu_available": False, "backend": "", "seconds": 0.0,
              "bytes": 0, "under_2s": False, "ok": False, "error": ""}
    selftest_path = iso / "selftest.json"
    proc = subprocess.run(
        [str(isolated), "--selftest", str(selftest_path), str(sample.parent.parent)],
        cwd=str(iso), env=env, capture_output=True, text=True, timeout=300,
    )
    st = json.loads(selftest_path.read_text(encoding="utf-8")) if selftest_path.is_file() else {}
    report["gpu_available"] = bool(st.get("enhance_gpu_available"))
    report["backend"] = str(st.get("enhance_backend_label", ""))
    print(f"[selftest] exit={proc.returncode} ok={st.get('ok')} gpu={report['gpu_available']} backend={report['backend']}")

    work = iso / "work"
    cut = work / "DLD(C)" / "切割"
    cut.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sample, cut / sample.name)
    out = work / "DLD(C)" / "高清切割" / sample.name
    log_path = iso / "headless.log"
    log_fh = log_path.open("wb")
    srv = subprocess.Popen(
        [str(isolated), "--headless"], cwd=str(iso), env=env,
        stdout=log_fh, stderr=subprocess.STDOUT,
    )
    try:
        port = find_server(timeout=240)
        if not port:
            report["error"] = "headless API server did not start"
        else:
            boot = post_json(port, "get_bootstrap", [])
            report["backend"] = str(boot.get("enhance_backend_label", report["backend"]))
            started = post_json(port, "start_enhance", [str(work), "", {"enhance_backend": "gpu"}])
            if not started.get("started"):
                report["error"] = str(started.get("error"))
            else:
                deadline = time.time() + 180
                job = {}
                while time.time() < deadline:
                    job = post_json(port, "get_enhance_job", [])
                    if job.get("state") != "running":
                        break
                    time.sleep(0.25)
                logs = [x for x in job.get("logs", []) if x.get("type") == "progress"]
                last = logs[-1] if logs else {}
                method = str(last.get("method", ""))
                report["seconds"] = float(job.get("finished", 0) - job.get("started", 0))
                report["bytes"] = out.stat().st_size if out.is_file() else 0
                report["method"] = method
                report["under_2s"] = 0 < report["seconds"] <= 2.0
                report["ok"] = (
                    job.get("state") == "done"
                    and "GPU (CUDA)" in method
                    and report["bytes"] >= MIN_BYTES
                    and report["under_2s"]
                )
                if not report["ok"]:
                    report["error"] = "GPU check failed; see method/seconds/bytes above"
                print("[job]", method, f"{report['seconds']:.2f} s", f"{report['bytes']} B")
    finally:
        subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        log_fh.close()

    out_json = here.parent / "verify_gpu_a5000.json"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[report]", out_json)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
