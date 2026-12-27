"""Regression check for the HD-enhancement build of CellCutter.exe.

Run:
    python verify_enhance.py <exe_path> <expected_config.json> <data_root> <sample_crop.tif>

Checks:
  1. Isolated onedir folder --selftest: embedded config equality + model ready.
  2. Isolated headless API: real enhancement produces >5 MB TIFF in 高清切割.
  3. Rerun skips existing output without touching its mtime.
  4. UI nav order: 高清增强 sits between 结果浏览 and 参数设置.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

MIN_BYTES = 5 * 1024 * 1024


def post_json(port: int, method: str, args: list) -> dict:
    data = json.dumps({"args": args}).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/{method}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def find_server(timeout: float = 150.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        for port in range(8765, 8795):
            try:
                post_json(port, "ping", [])
                return port
            except Exception:
                continue
        time.sleep(1.0)
    return 0


def main() -> int:
    if len(sys.argv) < 5:
        print("usage: verify_enhance.py <exe> <expected_config.json> <data_root> <sample_crop.tif>")
        return 2
    exe = Path(sys.argv[1]).resolve()
    expected_cfg = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    data_root = str(Path(sys.argv[3]).resolve())
    sample = Path(sys.argv[4]).resolve()
    failures = []

    # Fresh directory per run: avoids stale 0-byte placeholder outputs.
    iso_dir = Path(tempfile.mkdtemp(prefix="cellcutter_verify_enh_"))
    isolated_dir = iso_dir / exe.parent.name
    shutil.copytree(exe.parent, isolated_dir)
    isolated_exe = isolated_dir / exe.name
    appdata = iso_dir / "appdata"
    (appdata / "CellCutterApp").mkdir(parents=True, exist_ok=True)
    (appdata / "CellCutterApp" / "config.json").write_text("{}", encoding="utf-8")
    env = dict(os.environ, APPDATA=str(appdata))
    with contextlib.nullcontext():

        # 1. Isolated selftest
        out_json = iso_dir / "selftest.json"
        proc = subprocess.run(
            [str(isolated_exe), "--selftest", str(out_json), data_root],
            cwd=str(iso_dir), env=env, capture_output=True, text=True, timeout=180,
        )
        res = json.loads(out_json.read_text(encoding="utf-8")) if out_json.is_file() else {}
        print(f"[selftest] exit={proc.returncode} ok={res.get('ok')} model={res.get('enhance_model_ready')}")
        if not res.get("ok") or not res.get("api_ready") or not res.get("enhance_model_ready"):
            failures.append("isolated selftest failed: " + str(res.get("error")))
        if res.get("config") != expected_cfg:
            diffs = [k for k in set(expected_cfg) | set(res.get("config") or {})
                     if expected_cfg.get(k) != (res.get("config") or {}).get(k)]
            failures.append("embedded config mismatch on keys: " + ", ".join(sorted(diffs)))

        # 2. Real headless enhancement run
        work = iso_dir / "work"
        cut = work / "DLD(C)" / "切割"
        cut.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sample, cut / sample.name)
        log_path = iso_dir / "headless.log"
        log_fh = log_path.open("wb")
        srv = subprocess.Popen(
            [str(isolated_exe), "--headless"],
            cwd=str(iso_dir), env=env, stdout=log_fh, stderr=subprocess.STDOUT,
        )
        try:
            port = find_server()
            if not port:
                log_fh.flush()
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
                print("[api] server log tail:", tail)
                failures.append("headless API server did not start")
            else:
                print(f"[api] server on 127.0.0.1:{port}")
                started = post_json(port, "start_enhance", [str(work), "", {}])
                print("[api] start:", started)
                if not started.get("started"):
                    failures.append("start_enhance failed: " + str(started.get("error")))
                else:
                    deadline = time.time() + 180
                    job = {}
                    while time.time() < deadline:
                        job = post_json(port, "get_enhance_job", [])
                        if job.get("state") != "running":
                            break
                        time.sleep(1)
                    print("[api] job:", {k: job.get(k) for k in ("state", "processed", "skipped", "errors")})
                    out = work / "DLD(C)" / "高清切割" / sample.name
                    size = out.stat().st_size if out.is_file() else 0
                    print(f"[api] output={out.name} bytes={size}")
                    if job.get("state") != "done" or job.get("processed") != 1:
                        failures.append("enhance job not completed: " + str(job.get("error")))
                    if size < MIN_BYTES:
                        failures.append(f"output {size} B is below 5 MB")
                    listed = post_json(port, "list_enhanced", [str(work), "DLD(C)"])
                    if not listed:
                        failures.append("list_enhanced returned no output")
                    mtime = out.stat().st_mtime if out.is_file() else 0
                    post_json(port, "start_enhance", [str(work), "", {}])
                    deadline = time.time() + 30
                    while time.time() < deadline:
                        job2 = post_json(port, "get_enhance_job", [])
                        if job2.get("state") != "running":
                            break
                        time.sleep(0.3)
                    print("[api] rerun:", {k: job2.get(k) for k in ("state", "processed", "skipped", "errors")})
                    if job2.get("skipped") != 1 or job2.get("processed") != 0:
                        failures.append("rerun did not skip existing output")
                    if out.is_file() and out.stat().st_mtime != mtime:
                        failures.append("existing output was modified")
        finally:
            subprocess.run(["taskkill", "/PID", str(srv.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                srv.wait(timeout=10)
            except subprocess.TimeoutExpired:
                srv.kill()
            log_fh.close()

    # 3. UI navigation order
    html = (Path(__file__).resolve().parent / "web" / "index.html").read_text(encoding="utf-8")
    order = [html.find('data-page="gallery"'), html.find('data-page="enhance"'), html.find('data-page="config"')]
    if -1 in order or not (order[0] < order[1] < order[2]):
        failures.append("nav order wrong: expected gallery < enhance < config")
    else:
        print("[ui] nav order: 结果浏览 < 高清增强 < 参数设置")

    if failures:
        print("\n[FAIL]")
        for f in failures:
            print(" - " + f)
        return 1
    print("\n[PASS] HD enhancement embedded, >5 MB output, no overwrite, UI order verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
