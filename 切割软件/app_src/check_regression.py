"""Regression checks for CellCutter fixes (run with the project venv python).

Run:
  .venv\\Scripts\\python.exe 切割软件\\app_src\\check_regression.py [cut_output_dir]

  cut_output_dir is the optional cutting output folder (e.g. the `<cell line>\\切割`
  directory) scanned for multi-blue crops; when omitted, check 1 is skipped.

Checks:
  1. multi-blue crops in the cutting output
  2. UI log feed uses monotonic log_seq despite capped tail
  3. cell-line name normalisation for DLD(C型) vs DLD（C型）
  4. progress bar total matches log total when only_cell_line is selected
  5. global strict profile (17 / 0.14) applies to every cell line
  6. comparison-report feature is fully removed
  7. watchdog never exits while a job is running
  8. bad original image is skipped with logging and the batch completes
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

APP = Path(__file__).resolve().parent
ROOT = APP.parent.parent
SRC = ROOT / "切割脚本"
CUT_DIR = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(APP))

import cell_cropper as cc  # noqa: E402
import main as app  # noqa: E402


def find_multiblue(cut_dir: Path, min_area: int = 300, min_ratio: float = 0.05) -> list:
    bad = []
    for p in sorted(cut_dir.glob("*.tif")):
        a = np.asarray(Image.open(p).convert("RGB"))
        m = (a[:, :, 2] > 40).astype(np.uint8)
        n, _, st, _ = cv2.connectedComponentsWithStats(m, 8)
        areas = sorted(
            [int(st[i, cv2.CC_STAT_AREA]) for i in range(1, n) if st[i, cv2.CC_STAT_AREA] >= min_area],
            reverse=True,
        )
        if len(areas) >= 2 and areas[1] / max(areas[0], 1) >= min_ratio:
            bad.append((p.name, areas))
    return bad


def check_log_freeze() -> str:
    api = app.Api()
    events = [{"type": "progress", "done": i, "total": 299} for i in range(1, 71)]
    for ev in events:
        api._job["logs"].append(ev)
        api._job["log_seq"] += 1
        if len(api._job["logs"]) > 400:
            api._job["logs"] = api._job["logs"][-300:]
    snap = api.get_job()
    if snap.get("log_seq") != len(events) or len(snap["logs"]) != 60:
        return f"FAIL: 70 events, log_seq={snap.get('log_seq')}, tail={len(snap['logs'])}"
    return "PASS: monotonic log_seq drives re-render despite capped 60-entry tail"


def check_base_size() -> str:
    cfg = cc.load_config()
    got = cc.resolve_base_size("DLD(C型)", cfg)
    if got != 256:
        return f"FAIL: DLD(C型) resolves to {got}px instead of 256px"
    return f"PASS: DLD(C型) resolves to {got}px (global default stays {cfg['default_base_size']})"


def check_progress_total() -> str:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for name in ["DLD(C型)", "HCT116（B型）"]:
            (root / name / "原图").mkdir(parents=True)
            for i in range(1, 4):
                Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(
                    root / name / "原图" / f"{i}.tif", format="TIFF"
                )
        cfg = cc.load_config()
        scan_total = app.scan_root(str(root), cfg, only_cell_line="DLD(C型)")["total_images"]
        seen = []
        cc.process_root(
            root,
            cfg,
            only_cell_line="DLD(C型)",
            progress=lambda ev: seen.append(ev) if ev.get("type") == "progress" else None,
        )
        log_total = seen[-1]["total"] if seen else -1
        if scan_total != log_total:
            return f"FAIL: progress bar uses total={scan_total} but log emits /{log_total}"
    return "PASS: progress bar and log totals agree"


def check_global_strict() -> str:
    cfg = cc.load_config()
    problems = []
    if float(cfg["max_defect_depth"]) != 17.0 or float(cfg["max_defect_ratio"]) != 0.14:
        problems.append(f"defaults={cfg['max_defect_depth']}/{cfg['max_defect_ratio']}")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        names = ["DLD(C型)", "HCT116（B型）", "lovo（C型）", "NCM460（非肿瘤）", "SW480（B型）", "NEWCELL"]
        for name in names:
            (root / name / "原图").mkdir(parents=True)
        info = app.scan_root(str(root), cfg)
        for line in info["cell_lines"]:
            if not any(tag.startswith("全局 17/0.14") for tag in line["strict"]):
                problems.append(f"{line['name']} tags={line['strict']}")
        by_name = {l["name"]: l["strict"] for l in info["cell_lines"]}
        if "HCT116" not in by_name.get("HCT116（B型）", []):
            problems.append("HCT116 extra tag missing")
        if "SW480" not in by_name.get("SW480（B型）", []):
            problems.append("SW480 extra tag missing")
    if problems:
        return "FAIL: " + "; ".join(problems)
    return "PASS: all cell lines (incl. unknown/new) inherit strict 17/0.14"


def check_report_removed() -> str:
    cfg = cc.load_config()
    banned_cfg = ["reference_root", "report_dir", "overlap_iou_match", "manual_match_corr"]
    left_cfg = [k for k in banned_cfg if k in cfg]
    banned_api = ["get_report"]
    left_api = [k for k in banned_api if hasattr(app.Api, k)]
    banned_fn = ["recover_manual_boxes", "match_boxes", "draw_figure", "iou", "resolve_report_dir"]
    left_fn = [k for k in banned_fn if hasattr(cc, k)]
    boot = app.Api().get_bootstrap()
    left_boot = [k for k in ("report_dir", "reference_root") if k in boot]
    html = (APP / "web" / "index.html").read_text(encoding="utf-8")
    left_html = [k for k in ("对比报告", "get_report", "reportTable", "loadReport", "overlap_iou_match") if k in html]
    if left_cfg or left_api or left_fn or left_boot or left_html:
        return f"FAIL: cfg={left_cfg} api={left_api} fn={left_fn} boot={left_boot} html={left_html}"
    return "PASS: comparison/report feature removed from core, API and UI"


def check_watchdog() -> str:
    if app.watchdog_should_exit(now=1000.0, started=0.0, last_ping=0.0, job_running=True):
        return "FAIL: watchdog would exit while a job is running"
    if not app.watchdog_should_exit(now=1000.0, started=0.0, last_ping=0.0, job_running=False):
        return "FAIL: watchdog would never exit after a long idle gap"
    if app.watchdog_should_exit(now=1000.0, started=0.0, last_ping=990.0, job_running=False):
        return "FAIL: watchdog exits while the UI is still pinging"
    return "PASS: running jobs are never killed; idle exit only after 10 min without heartbeat"


def check_bad_image_continue() -> str:
    old_log = app.JOB_LOG_FILE
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "root"
        cell = root / "DLD(C型)" / "原图"
        cell.mkdir(parents=True)
        (cell / "1.tif").write_bytes(b"not-a-tiff")
        Image.fromarray(np.zeros((16, 16, 3), dtype=np.uint8)).save(cell / "2.tif", format="TIFF")
        log_path = Path(td) / "job.log"
        app.JOB_LOG_FILE = log_path
        try:
            api = app.Api()
            api._run_job(str(root), None)
            job = api.get_job()
            log_text = log_path.read_text(encoding="utf-8")
        finally:
            app.JOB_LOG_FILE = old_log
        problems = []
        if job["state"] != "done" or job["rows"] != 2:
            problems.append(f"state={job['state']} rows={job['rows']}")
        for token in ("JOB START", "[START]", "[ERROR]", "JOB DONE"):
            if token not in log_text:
                problems.append(f"missing {token}")
        app.JOB_LOG_FILE = log_path
        try:
            app.append_job_log("SECOND-RUN-MARKER")
        finally:
            app.JOB_LOG_FILE = old_log
        log2 = log_path.read_text(encoding="utf-8")
        if "JOB START" not in log2 or "SECOND-RUN-MARKER" not in log2:
            problems.append("job.log was truncated instead of appended")
        if problems:
            return "FAIL: " + "; ".join(problems)
    return "PASS: bad image skipped with error logged; batch finishes; job.log appends"


def main() -> int:
    if CUT_DIR is not None and CUT_DIR.is_dir():
        bad = find_multiblue(CUT_DIR)
        print(f"[1] multi-blue crops: {len(bad)} {bad[:6]}")
    else:
        bad = []
        print("[1] multi-blue crops: skipped (pass an existing cut_output_dir as argv[1])")
    results = [
        ("[2] UI log feed", check_log_freeze()),
        ("[3] DLD base size", check_base_size()),
        ("[4] progress total", check_progress_total()),
        ("[5] global strict", check_global_strict()),
        ("[6] report removed", check_report_removed()),
        ("[7] watchdog", check_watchdog()),
        ("[8] bad image continue", check_bad_image_continue()),
    ]
    for label, msg in results:
        print(f"{label}: {msg}")
    return 1 if bad or any(m.startswith("FAIL") for _, m in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
