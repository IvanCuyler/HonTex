#!/usr/bin/env python3
"""
Creates a clean, ready-to-share HonTex-Share.zip without personal configs,
API keys, project paths, build outputs, or the bulky tinytex/ folder.
"""

import os
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT_ZIP = ROOT / "HonTex-Share.zip"

EXCLUDE_DIRS = {"tinytex", "projects", "crash_reports", "dist", "staging", "bin", "obj", "_app_backup", "__pycache__", ".git"}
EXCLUDE_FILES = {
    "config.json",
    "local_ai_config.json",
    "local_gdrive_config.json",
    ".hontex_state.json",
    ".hontex_request.json",
    ".installed",
    "HonTex.lnk",
    "Launch HonTex.lnk",
    "HonTex-Share.zip",
}


def main():
    count = 0
    with zipfile.ZipFile(str(OUT_ZIP), "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(str(ROOT)):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".hontex"))
            for fname in sorted(filenames):
                if fname in EXCLUDE_FILES or fname.endswith((".pyc", ".lnk")):
                    continue
                fp = Path(dirpath) / fname
                rel = Path("HonTex") / fp.relative_to(ROOT)
                zf.write(str(fp), arcname=rel.as_posix())
                count += 1
    print("Created {} ({} files, {:.1f} KB)".format(OUT_ZIP, count, OUT_ZIP.stat().st_size / 1024.0))


if __name__ == "__main__":
    main()
