"""Interactive / CLI entry point for the single-cell cropper."""

from __future__ import annotations

import sys
from pathlib import Path

from cell_cropper import main


def interactive() -> int:
    print("=" * 60)
    print("Single-cell cropper")
    print("Drag the root folder (containing cell-line folders) here,")
    print("or paste its path, then press Enter.")
    print("Example: D:\\data\\cells  (one subfolder per cell line, each with its own source-image subfolder)")
    print("=" * 60)
    raw = input("Root folder: ").strip().strip('"').strip("'")
    if not raw:
        print("[ERROR] No folder provided.")
        return 2
    return main([raw])


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(main(sys.argv[1:]))
    try:
        raise SystemExit(interactive())
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        raise SystemExit(130)
