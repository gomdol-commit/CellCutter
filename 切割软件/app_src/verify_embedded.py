"""Regression check for the onedir CellCutter bundle.

Run:
    python verify_embedded.py <exe_path> <expected_config.json> <data_root>

Checks:
  1. Copy the whole CellCutter/ folder into a fresh isolated directory.
  2. Run --selftest there and assert embedded config equals expected_config.json.
  3. Assert runtime config edits target %APPDATA%\\CellCutterApp\\config.json.
  4. Verify user override layering in a subprocess with a temporary APPDATA.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: verify_embedded.py <exe> <expected_config.json> <data_root>")
        return 2
    exe = Path(sys.argv[1]).resolve()
    expected_cfg = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    data_root = str(Path(sys.argv[3]).resolve())
    failures = []

    with tempfile.TemporaryDirectory(prefix="cellcutter_iso_") as iso:
        iso_dir = Path(iso)
        isolated_dir = iso_dir / exe.parent.name
        shutil.copytree(exe.parent, isolated_dir)
        isolated_exe = isolated_dir / exe.name
        out_json = iso_dir / "selftest.json"
        isolated_appdata = iso_dir / "appdata"
        isolated_appdata.mkdir()
        env = dict(os.environ, APPDATA=str(isolated_appdata))
        proc = subprocess.run(
            [str(isolated_exe), "--selftest", str(out_json), data_root],
            cwd=str(iso_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        print(f"[isolated] exit={proc.returncode} exe={isolated_exe}")
        if not out_json.is_file():
            failures.append("--selftest did not write result JSON")
        else:
            res = json.loads(out_json.read_text(encoding="utf-8"))
            print(f"[isolated] ok={res.get('ok')} api_ready={res.get('api_ready')}")
            print(f"[isolated] config_path={res.get('config_path')}")
            print(f"[isolated] embedded_config_path={res.get('embedded_config_path')}")
            if not res.get("ok") or not res.get("api_ready"):
                failures.append(f"selftest not ok: {res.get('error')}")
            got_cfg = res.get("config")
            if got_cfg is None:
                failures.append("selftest does not report effective config")
            elif got_cfg != expected_cfg:
                diffs = [
                    f"{k}: expected={expected_cfg.get(k)!r} got={got_cfg.get(k)!r}"
                    for k in sorted(set(expected_cfg) | set(got_cfg))
                    if expected_cfg.get(k) != got_cfg.get(k)
                ]
                failures.append("embedded config mismatch: " + "; ".join(diffs))
            cp = str(res.get("config_path", "")).lower()
            if "cellcutterapp" not in cp or "config.json" not in cp:
                failures.append(f"config_path is not the APPDATA user layer: {cp}")
            ep = str(res.get("embedded_config_path", "")).lower().replace("\\", "/")
            if "/_internal/" not in ep or not ep.endswith("/config.json"):
                failures.append(f"embedded_config_path is not inside the onedir bundle: {ep}")
            scan = res.get("scan") or {}
            if not scan.get("valid"):
                failures.append(f"data root scan invalid: {scan.get('error')}")

    # Layer test against the staged source module, using an isolated APPDATA.
    stage = Path(__file__).resolve().parent / "_stage"
    stage_cfg = stage / "config.json"
    if not stage_cfg.is_file():
        failures.append("staged config.json missing")
    else:
        code = r"""
import json, os, sys
from pathlib import Path
stage = sys.argv[1]
user_dir = Path(sys.argv[2])
user_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, stage)
import cell_cropper as cc
base = cc.load_config()
user = user_dir / "config.json"
assert user == cc.config_path(), (user, cc.config_path())
override = dict(base)
override["blue_threshold"] = 99
user.write_text(json.dumps({"blue_threshold": 99}), encoding="utf-8")
after = cc.load_config()
assert after["blue_threshold"] == 99, after["blue_threshold"]
assert after["min_nucleus_area"] == base["min_nucleus_area"]
sys.frozen = True
sys._MEIPASS = sys.argv[3]
assert cc.embedded_config_path() == Path(sys.executable).with_name("config.json")
print("[layer] embedded defaults + APPDATA override + CLI fallback OK")
"""
        cv2_python = Path(r"C:\ProgramData\anaconda3\python.exe")
        layer_python = str(cv2_python) if cv2_python.is_file() else sys.executable
        with tempfile.TemporaryDirectory(prefix="cellcutter_appdata_") as fake_appdata, \
             tempfile.TemporaryDirectory(prefix="cellcutter_no_bundle_") as empty_bundle:
            env = dict(os.environ, APPDATA=fake_appdata)
            proc2 = subprocess.run(
                [layer_python, "-c", code, str(stage),
                 str(Path(fake_appdata) / "CellCutterApp"), empty_bundle],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            print(proc2.stdout.strip())
            if proc2.returncode != 0:
                failures.append("APPDATA override layer failed: " + proc2.stderr.strip()[-400:])

    if failures:
        print("\n[FAIL]")
        for f in failures:
            print(" - " + f)
        return 1
    print("\n[PASS] onedir config embedded, APPDATA layer verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
