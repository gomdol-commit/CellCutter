"""Single-cell cropper.

Pipeline:
  1. Read 1024x1024 RGB TIFF (R = mitochondria, B = nuclei, G = 0).
  2. Segment blue nuclei with Otsu + distance transform + watershed.
  3. Assign red mitochondria pixels to the nearest nucleus (Voronoi-like).
  4. Strict filtering: single-nucleus crops only (defect + blue component gate).
  5. Crop a fixed-size square (per cell line) around each nucleus, expanding
     only when assigned mitochondria would otherwise be cut; never overwrite.

All comments and identifiers are English.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_SIZES: Dict[str, int] = {
    "DLD（C型）": 256,
    "HCT116（B型）": 256,
    "NCM460（非肿瘤）": 384,
    "SW480（B型）": 384,
    "lovo（C型）": 384,
}

DEFAULT_CONFIG: Dict[str, object] = {
    "default_base_size": 384,
    "blue_threshold": 25,
    "blue_sure_distance": 3.0,
    "min_nucleus_area": 1500,
    "max_nucleus_area": 20000,
    "min_neighbor_distance": 125,
    "min_solidity": 0.40,
    "red_min_threshold": 30,
    "min_mito_pixels": 150,
    "min_own_mito_pixels": 500,
    "min_blue_ratio": 0.012,
    "min_blue_component_area": 300,
    "max_second_blue_ratio": 0.05,
    "min_red_blue_ratio": 0.30,
    "mito_near_dilation": 20,
    "min_mito_sectors": 8,
    "max_nucleus_area_ratio": 0.22,
    "max_defect_depth": 17.0,
    "max_defect_ratio": 0.14,
    "min_crop_solidity": 0.0,
    "cell_line_overrides": {},
    "max_mito_distance": 40,
    "crop_margin": 4,
    "border_exclusion": True,
}


APP_DATA_HOME = Path(os.environ.get("APPDATA", str(Path.home()))) / "CellCutterApp"


def embedded_config_path() -> Path:
    """Bundled default config, falling back to an exe-adjacent config.json."""
    if getattr(sys, "frozen", False):
        bundled = Path(sys._MEIPASS) / "config.json"
        if bundled.is_file():
            return bundled
        return Path(sys.executable).with_name("config.json")
    return Path(__file__).with_name("config.json")


def user_config_path() -> Path:
    """Persistent user overrides written by the settings UI."""
    return APP_DATA_HOME / "config.json"


def config_path() -> Path:
    """Path where runtime config edits are saved."""
    return user_config_path()


def normalize_cell_line(value: str) -> str:
    """Normalise full/half-width brackets and whitespace for cell-line matching."""
    table = str.maketrans({
        "（": "(", "）": ")", "［": "[", "］": "]", "，": ",",
        " ": "", "\u3000": "", "\t": "",
    })
    return (value or "").translate(table).lower()


def cell_line_contains(haystack: str, needle: str) -> bool:
    """Case- and bracket-width-insensitive substring match for cell-line names."""
    return normalize_cell_line(needle) in normalize_cell_line(haystack)


def _read_config_file(path: Path) -> Dict[str, object]:
    if path.is_file():
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    return {}


def load_embedded_config() -> Dict[str, object]:
    """Layer built-in defaults with the bundled/default config file."""
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(_read_config_file(embedded_config_path()))
    return cfg


def load_config() -> Dict[str, object]:
    """Layer embedded defaults, then persistent user overrides."""
    cfg = load_embedded_config()
    cfg.update(_read_config_file(user_config_path()))
    return cfg


@dataclass
class Box:
    """Square crop box in original-image coordinates."""

    x: int
    y: int
    size: int
    cx: float
    cy: float
    index: int = 0
    score: float = 0.0

    @property
    def iou_pair(self) -> Tuple[int, int, int, int]:
        return (self.x, self.y, self.x + self.size, self.y + self.size)


@dataclass
class Nucleus:
    label: int
    cx: float
    cy: float
    area: int
    solidity: float
    touches_border: bool


# ---------------------------------------------------------------------------
# Unicode-safe TIFF I/O
# ---------------------------------------------------------------------------


def read_rgb(path: Path) -> np.ndarray:
    """Read an RGB TIFF using PIL (handles Unicode paths on Windows)."""
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8).copy()


def save_rgb(path: Path, rgb: np.ndarray) -> None:
    """Save an uncompressed 8-bit RGB TIFF, matching the manual crop format."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb, mode="RGB").save(path, format="TIFF", compression=None)


# ---------------------------------------------------------------------------
# Segmentation
# ---------------------------------------------------------------------------


def segment_nuclei(blue: np.ndarray, cfg: Dict[str, object]) -> Tuple[np.ndarray, List[Nucleus]]:
    """Return (label map, filtered nuclei) for the blue channel."""
    blur = cv2.GaussianBlur(blue, (3, 3), 0)
    fixed = float(cfg["blue_threshold"])
    if fixed > 0:
        threshold = fixed
    else:
        threshold = float(cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[0])
    binary = np.where(blur >= threshold, 255, 0).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel, iterations=1)

    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
    if dist.max() <= 0:
        return np.zeros(blue.shape, dtype=np.int32), []
    # Absolute distance seed: avoids one unusually bright nucleus starving
    # weaker nuclei of watershed seeds.
    sure = np.where(dist >= float(cfg["blue_sure_distance"]), 255, 0).astype(np.uint8)
    sure = cv2.morphologyEx(sure, cv2.MORPH_OPEN, kernel, iterations=1)
    unknown = cv2.subtract(binary, sure)

    _, markers = cv2.connectedComponents(sure)
    markers = markers + 1
    markers[unknown == 255] = 0
    bgr = cv2.cvtColor(blue, cv2.COLOR_GRAY2BGR)
    watershed = cv2.watershed(bgr, markers.astype(np.int32))
    watershed[watershed < 0] = 0  # boundary pixels become background

    h, w = blue.shape
    nuclei: List[Nucleus] = []
    kept_labels: List[int] = []
    for lab in range(1, int(watershed.max()) + 1):
        mask = watershed == lab
        area = int(mask.sum())
        if area < int(cfg["min_nucleus_area"]) or area > int(cfg["max_nucleus_area"]):
            continue
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        solidity = float(area / max(cv2.contourArea(cv2.convexHull(contours[0])), 1.0))
        if solidity < float(cfg["min_solidity"]):
            continue
        ys, xs = np.nonzero(mask)
        touches = bool(cfg["border_exclusion"]) and (
            xs.min() <= 1 or xs.max() >= w - 2 or ys.min() <= 1 or ys.max() >= h - 2
        )
        if touches:
            continue
        keV = int(lab)
        nuclei.append(
            Nucleus(
                label=keV,
                cx=float(xs.mean()),
                cy=float(ys.mean()),
                area=area,
                solidity=solidity,
                touches_border=touches,
            )
        )
        kept_labels.append(keV)

    # Remap kept labels compactly to 1..N in (cy, cx) order and rebuild the map.
    remap = {old: new for new, old in enumerate(kept_labels, start=1)}
    remapped = np.zeros(blue.shape, dtype=np.int32)
    for old, new in remap.items():
        remapped[watershed == old] = new
    for nuc in nuclei:
        nuc.label = remap[nuc.label]
    # Manual selection only keeps isolated cells (no adjacent nuclei).
    min_iso = float(cfg.get("min_neighbor_distance", 0))
    if min_iso > 0 and len(nuclei) > 1:
        nuclei = [
            n
            for n in nuclei
            if min(
                math.hypot(o.cx - n.cx, o.cy - n.cy)
                for o in nuclei
                if o.label != n.label
            )
            >= min_iso
        ]
    nuclei.sort(key=lambda n: (n.cy, n.cx))
    label_map = np.zeros(blue.shape, dtype=np.int32)
    for idx, nuc in enumerate(nuclei, start=1):
        label_map[remapped == nuc.label] = idx
        nuc.label = idx
    return label_map, nuclei


def segment_mitochondria(red: np.ndarray, cfg: Dict[str, object]) -> np.ndarray:
    """Return a binary mask of red mitochondrial signal."""
    blur = cv2.GaussianBlur(red, (3, 3), 0)
    otsu, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    threshold = max(otsu, float(cfg["red_min_threshold"]))
    binary = np.where(blur >= threshold, 1, 0).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=1)
    return binary


def nearest_nucleus_labels(
    label_map: np.ndarray, max_distance: float
) -> Tuple[np.ndarray, np.ndarray]:
    """Return (distance, nearest nucleus label) via OpenCV EDT (no scipy)."""
    h, w = label_map.shape
    best_dist = np.full((h, w), np.inf, dtype=np.float32)
    best_label = np.zeros((h, w), dtype=np.int32)
    labels = [int(v) for v in np.unique(label_map) if v > 0]
    if not labels:
        return best_dist, best_label
    # Only pixels within max_distance of any nucleus can qualify; compute the
    # EDT inside a padded ROI around all nuclei to keep this fast.
    ys, xs = np.nonzero(label_map > 0)
    pad = int(math.ceil(max_distance)) + 2
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)
    roi = label_map[y0:y1, x0:x1]
    for lab in labels:
        # cv2.distanceTransform measures distance to the nearest zero pixel.
        d = cv2.distanceTransform((roi != lab).astype(np.uint8), cv2.DIST_L2, 5)
        closer = d < best_dist[y0:y1, x0:x1]
        best_dist[y0:y1, x0:x1][closer] = d[closer]
        best_label[y0:y1, x0:x1][closer] = lab
    return best_dist, best_label


def assign_mitochondria_map(
    mito: np.ndarray,
    label_map: np.ndarray,
    nuclei: Sequence[Nucleus],
    cfg: Dict[str, object],
) -> Tuple[Dict[int, Optional[Tuple[int, int, int, int, int]]], np.ndarray]:
    """Assign red pixels to the closest nucleus.

    Returns (per-nucleus bbox with pixel count, owner_map) where owner_map
    holds the nucleus label for each pixel that truly belongs to that cell.
    """
    result: Dict[int, Optional[Tuple[int, int, int, int, int]]] = {n.label: None for n in nuclei}
    owner_map = np.zeros(mito.shape, dtype=np.int32)
    if not nuclei:
        return result, owner_map
    distances, nearest_label = nearest_nucleus_labels(
        label_map, float(cfg["max_mito_distance"])
    )
    valid = (mito > 0) & (nearest_label > 0) & (distances <= float(cfg["max_mito_distance"]))
    if not np.any(valid):
        return result, owner_map

    owner_map[valid] = nearest_label[valid]
    ys, xs = np.nonzero(valid)
    labs = nearest_label[valid]
    for lab in np.unique(labs):
        sel = labs == lab
        result[int(lab)] = (
            int(xs[sel].min()),
            int(ys[sel].min()),
            int(xs[sel].max()),
            int(ys[sel].max()),
            int(sel.sum()),
        )
    return result, owner_map


def assign_mitochondria(
    mito: np.ndarray,
    label_map: np.ndarray,
    nuclei: Sequence[Nucleus],
    cfg: Dict[str, object],
) -> Dict[int, Optional[Tuple[int, int, int, int, int]]]:
    """Backward-compatible wrapper returning only per-nucleus bboxes."""
    bboxes, _ = assign_mitochondria_map(mito, label_map, nuclei, cfg)
    return bboxes


# ---------------------------------------------------------------------------
# Crop window construction
# ---------------------------------------------------------------------------


def build_crop_box(
    nuc: Nucleus,
    mito_bbox: Optional[Tuple[int, int, int, int, int]],
    nuclei: Sequence[Nucleus],
    base_size: int,
    img_shape: Tuple[int, int],
    cfg: Dict[str, object],
) -> Optional[Box]:
    """Build a square window covering the nucleus and its assigned mitochondria."""
    h, w = img_shape[:2]
    margin = int(cfg["crop_margin"])

    # Blend the nucleus centroid with the centre of its assigned mitochondria;
    # manual crops are centred on the whole cell (nucleus + mitochondrial ring).
    center_x, center_y = nuc.cx, nuc.cy
    required_half = 0.0
    if mito_bbox is not None:
        x0, y0, x1, y1, _ = mito_bbox
        center_x = 0.5 * nuc.cx + 0.25 * (x0 + x1)
        center_y = 0.5 * nuc.cy + 0.25 * (y0 + y1)
        required_half = max(
            abs(x0 - center_x),
            abs(x1 - center_x),
            abs(y0 - center_y),
            abs(y1 - center_y),
        ) + margin
    size = max(base_size, int(math.ceil(required_half * 2 / 2.0) * 2))
    size = min(size, min(h, w))

    # Cap expansion toward the nearest neighbour so the window does not cross
    # the midline between two cells. The base size is always preserved.
    others = [n for n in nuclei if n.label != nuc.label]
    if others:
        nearest = min(math.hypot(n.cx - nuc.cx, n.cy - nuc.cy) for n in others)
        size = min(size, max(base_size, int(nearest) + 8))

    # Try centered, then modest shifts inside the image before falling back.
    candidates: List[Tuple[int, int, int]] = []
    cx0 = int(round(center_x - size / 2.0))
    cy0 = int(round(center_y - size / 2.0))
    candidates.append((cx0, cy0, size))
    for dx in (-16, 16, -32, 32):
        for dy in (-16, 16, -32, 32):
            candidates.append((cx0 + dx, cy0 + dy, size))

    for x0, y0, s in candidates:
        if x0 < 0 or y0 < 0 or x0 + s > w or y0 + s > h:
            continue
        if mito_bbox is not None:
            mx0, my0, mx1, my1, _ = mito_bbox
            if not (x0 <= mx0 and mx1 < x0 + s and y0 <= my0 and my1 < y0 + s):
                continue
        return Box(x=x0, y=y0, size=s, cx=nuc.cx, cy=nuc.cy, index=nuc.label)

    # Fallback: fixed base window centred on the nucleus, if fully inside image.
    bx0 = int(round(center_x - base_size / 2.0))
    by0 = int(round(center_y - base_size / 2.0))
    if 0 <= bx0 and 0 <= by0 and bx0 + base_size <= w and by0 + base_size <= h:
        return Box(x=bx0, y=by0, size=base_size, cx=nuc.cx, cy=nuc.cy, index=nuc.label)
    return None


def connected_own_mito(
    own: np.ndarray, nucleus_mask: np.ndarray, near_radius: int
) -> np.ndarray:
    """Keep only mitochondrial pixels connected to the perinuclear zone."""
    size = 2 * near_radius + 1
    near = cv2.dilate(
        nucleus_mask.astype(np.uint8),
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)),
    ) > 0
    closed = cv2.morphologyEx(
        own.astype(np.uint8),
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
    )
    ncc, labels, _, _ = cv2.connectedComponentsWithStats(closed, 8)
    keep = np.zeros_like(own, dtype=bool)
    for k in range(1, ncc):
        comp = labels == k
        if (comp & near).any():
            keep |= comp & own
    return keep


def nucleus_defect_metrics(nm: np.ndarray, area: int) -> Tuple[float, float]:
    """Return (deepest convexity defect in px, defect / equivalent diameter)."""
    cnts, _ = cv2.findContours(
        nm.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    if not cnts:
        return 0.0, 0.0
    cnt = max(cnts, key=cv2.contourArea)
    hull = cv2.convexHull(cnt, returnPoints=False)
    if hull is None or len(hull) < 3:
        return 0.0, 0.0
    defects = cv2.convexityDefects(cnt, hull)
    if defects is None:
        return 0.0, 0.0
    depths = []
    for d in defects:
        arr = np.asarray(d).reshape(-1)
        if arr.size >= 4:
            depths.append(float(arr[3]) / 256.0)
    depth = max(depths) if depths else 0.0
    diameter = max(2.0 * math.sqrt(max(area, 1) / math.pi), 1.0)
    return depth, depth / diameter


def mito_sector_coverage(mito_mask: np.ndarray, cx: float, cy: float) -> int:
    """Count angular sectors (out of 12) around the nucleus containing mitochondria."""
    ys, xs = np.nonzero(mito_mask)
    if len(xs) == 0:
        return 0
    ang = (np.degrees(np.arctan2(ys - cy, xs - cx)) + 360) % 360
    return int((np.histogram(ang, bins=12, range=(0, 360))[0] > 0).sum())


def blue_nucleus_components(crop: np.ndarray, min_area: int) -> List[int]:
    """Return descending areas of distinct blue nuclei inside a crop."""
    mask = (crop[:, :, 2] > 40).astype(np.uint8)
    ncc, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    areas = [
        int(stats[i, cv2.CC_STAT_AREA])
        for i in range(1, ncc)
        if int(stats[i, cv2.CC_STAT_AREA]) >= min_area
    ]
    areas.sort(reverse=True)
    return areas


def crop_original(
    rgb: np.ndarray,
    stem: str,
    out_dir: Path,
    base_size: int,
    cfg: Dict[str, object],
) -> Tuple[List[Box], List[str]]:
    """Crop all qualifying cells from one original image; never overwrite."""
    blue = rgb[:, :, 2]
    red = rgb[:, :, 0]
    label_map, nuclei = segment_nuclei(blue, cfg)
    mito = segment_mitochondria(red, cfg)
    # Scale the mitochondrial ownership radius with the cell-line crop size.
    assign_cfg = dict(cfg)
    assign_cfg["max_mito_distance"] = float(cfg["max_mito_distance"]) * base_size / 256.0
    mito_bboxes, owner_map = assign_mitochondria_map(mito, label_map, nuclei, assign_cfg)

    boxes: List[Box] = []
    skipped: List[str] = []
    min_own = int(cfg["min_own_mito_pixels"])
    near_radius = int(cfg["mito_near_dilation"])
    min_sectors = int(cfg["min_mito_sectors"])
    max_area = float(cfg["max_nucleus_area_ratio"]) * base_size * base_size
    max_depth = float(cfg.get("max_defect_depth", 0))
    nuc_defects: Dict[int, Tuple[float, float]] = {}
    if max_depth > 0:
        # Compute on the full-image nucleus mask so window shifts cannot
        # change the defect measurement.
        for nuc in nuclei:
            nuc_defects[nuc.label] = nucleus_defect_metrics(
                label_map == nuc.label, nuc.area
            )
    for nuc in nuclei:
        if nuc.solidity < float(cfg.get("min_crop_solidity", 0)):
            skipped.append(f"cell{nuc.label}:irregular_nucleus({nuc.solidity:.2f})")
            continue
        if nuc.area > max_area:
            skipped.append(f"cell{nuc.label}:merged_or_oversized_nucleus({nuc.area})")
            continue
        bbox = mito_bboxes.get(nuc.label)
        if bbox is None or bbox[4] < int(cfg["min_mito_pixels"]):
            skipped.append(f"cell{nuc.label}:no_mitochondria")
            continue
        box = build_crop_box(
            nuc, bbox, nuclei, base_size, rgb.shape, cfg
        )
        if box is None:
            skipped.append(f"cell{nuc.label}:no_safe_window")
            continue
        x0, y0, s = box.x, box.y, box.size
        nm = label_map[y0 : y0 + s, x0 : x0 + s] == nuc.label
        om = owner_map[y0 : y0 + s, x0 : x0 + s] == nuc.label
        if max_depth > 0:
            depth, ratio = nuc_defects[nuc.label]
            if depth > max_depth and ratio > float(cfg.get("max_defect_ratio", 0)):
                skipped.append(
                    f"cell{nuc.label}:merged_multilobed_nucleus({depth:.0f},{ratio:.2f})"
                )
                continue
        own_connected = connected_own_mito(om, nm, near_radius)
        own_mito = int(own_connected.sum())
        if own_mito < min_own:
            skipped.append(f"cell{nuc.label}:too_few_mitochondria_in_crop({own_mito})")
            continue
        sectors = mito_sector_coverage(own_connected, nuc.cx - x0, nuc.cy - y0)
        if sectors < min_sectors:
            skipped.append(f"cell{nuc.label}:mito_not_surrounding({sectors}/12)")
            continue
        name = f"{stem}_cell{len(boxes) + 1}.tif"
        out_path = out_dir / name
        # Channel-level isolation: blue comes ONLY from the target nucleus
        # label, red from the target nucleus plus its connected mitochondria.
        # This prevents magenta pixels (blue+red overlap from neighbouring
        # nuclei) from leaking other cells' blue signal into the crop.
        crop = np.zeros((s, s, 3), dtype=np.uint8)
        crop[:, :, 0] = np.where(nm | own_connected, rgb[y0 : y0 + s, x0 : x0 + s, 0], 0)
        crop[:, :, 2] = np.where(nm, rgb[y0 : y0 + s, x0 : x0 + s, 2], 0)
        blue_px = int((crop[:, :, 2] > 40).sum())
        blue_ratio = blue_px / (s * s)
        if blue_ratio < float(cfg["min_blue_ratio"]):
            skipped.append(f"cell{nuc.label}:incomplete_or_missing_nucleus({blue_ratio:.3f})")
            continue
        # Hard single-nucleus gate: watershed can merge two touching nuclei into
        # one label, so a crop must contain exactly one sizeable blue component.
        blue_areas = blue_nucleus_components(crop, int(cfg.get("min_blue_component_area", 300)))
        max_second_ratio = float(cfg.get("max_second_blue_ratio", 0.05))
        if len(blue_areas) >= 2 and blue_areas[1] / max(blue_areas[0], 1) >= max_second_ratio:
            skipped.append(
                f"cell{nuc.label}:multiple_blue_nuclei({len(blue_areas)},"
                f"{blue_areas[1]}/{blue_areas[0]})"
            )
            continue
        red_px = int((crop[:, :, 0] > 40).sum())
        red_blue = red_px / max(blue_px, 1)
        if red_blue < float(cfg["min_red_blue_ratio"]):
            skipped.append(f"cell{nuc.label}:too_few_mitochondria_ratio({red_blue:.2f})")
            continue
        if out_path.exists():
            skipped.append(f"{name}:already_exists")
            boxes.append(box)
            continue
        save_rgb(out_path, crop)
        box.index = len(boxes) + 1
        boxes.append(box)
    return boxes, skipped


# ---------------------------------------------------------------------------
# Root-level orchestration
# ---------------------------------------------------------------------------


def resolve_base_size(cell_line: str, cfg: Dict[str, object]) -> int:
    for key, size in BASE_SIZES.items():
        if cell_line_contains(cell_line, key):
            return size
    return int(cfg["default_base_size"])


def process_root(
    root: Path,
    cfg: Dict[str, object],
    only_cell_line: Optional[str] = None,
    progress: Optional[Callable[[Dict[str, object]], None]] = None,
) -> List[Dict[str, object]]:
    """Process every <cell_line>\\原图 under root and write to <cell_line>\\切割."""
    summaries: List[Dict[str, object]] = []
    total_images = 0
    for cell_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        if only_cell_line and not cell_line_contains(cell_dir.name, only_cell_line):
            continue
        src_dir = cell_dir / "原图"
        if src_dir.is_dir():
            total_images += len(list(src_dir.glob("*.tif")))
    done_images = 0

    for cell_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        if only_cell_line and not cell_line_contains(cell_dir.name, only_cell_line):
            continue
        src_dir = cell_dir / "原图"
        if not src_dir.is_dir():
            continue
        out_dir = cell_dir / "切割"
        out_dir.mkdir(parents=True, exist_ok=True)
        base_size = resolve_base_size(cell_dir.name, cfg)
        cell_cfg = dict(cfg)
        for key, override in (cfg.get("cell_line_overrides") or {}).items():
            if cell_line_contains(cell_dir.name, key):
                cell_cfg.update(override)
                print(f"  [EXTRA PROFILE] {key}")
                break
        print(f"[CELL LINE] {cell_dir.name}  base_size={base_size}")
        if progress:
            progress({"type": "cell_line", "cell_line": cell_dir.name, "base_size": base_size})

        for orig_path in sorted(src_dir.glob("*.tif")):
            if progress:
                progress(
                    {
                        "type": "image_start",
                        "cell_line": cell_dir.name,
                        "image": orig_path.name,
                        "done": done_images,
                        "total": total_images,
                    }
                )
            err = ""
            try:
                orig = read_rgb(orig_path)
                stem = orig_path.stem
                auto_boxes, skipped = crop_original(orig, stem, out_dir, base_size, cell_cfg)
                row: Dict[str, object] = {
                    "cell_line": cell_dir.name,
                    "image": orig_path.name,
                    "auto_crops": len(auto_boxes),
                    "skipped": ";".join(skipped),
                    "error": "",
                }
                print(f"  {stem}: auto={row['auto_crops']} skipped={len(skipped)}")
            except Exception as exc:  # noqa: BLE001 - keep the batch running
                err = f"{type(exc).__name__}: {exc}"
                row = {
                    "cell_line": cell_dir.name,
                    "image": orig_path.name,
                    "auto_crops": 0,
                    "skipped": "",
                    "error": err,
                }
                print(f"  [ERROR] {orig_path.name}: {err}")
            summaries.append(row)
            done_images += 1
            if progress:
                progress(
                    {
                        "type": "progress",
                        "cell_line": cell_dir.name,
                        "image": orig_path.name,
                        "done": done_images,
                        "total": total_images,
                        "auto": row["auto_crops"],
                        "skipped": len(row["skipped"].split(";")) if row["skipped"] else 0,
                        "error": err,
                    }
                )

    if progress:
        progress({"type": "finished", "rows": len(summaries)})
    return summaries


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Automatic single-cell cropping.")
    parser.add_argument("root", nargs="?", help="Root directory containing cell line folders")
    parser.add_argument("--cell-line", default=None, help="Only process a matching cell line name")
    args = parser.parse_args(argv)
    if not args.root:
        parser.print_help()
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"[ERROR] Root not found: {root}")
        return 1
    cfg = load_config()
    process_root(root, cfg, only_cell_line=args.cell_line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
