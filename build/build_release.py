#!/usr/bin/env python3
"""
Builds clean cross-platform release artifacts for HonTex:
- dist/hontex-app-v<VERSION>.zip  (lightweight in-app self-update bundle for Windows/macOS/Linux)
- dist/latest.json                (update manifest with SHA-256 checksum for the in-app updater)
- dist/HonTex-v<VERSION>-macOS.zip (drag-to-Applications HonTex.app bundle)
- dist/HonTex-v<VERSION>-Linux.tar.gz (1-click Linux bundle with .desktop launcher)
"""

import hashlib
import json
import os
import stat
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
DIST = ROOT / "dist"

import sys
sys.path.insert(0, str(APP_DIR))
from version import VERSION, GITHUB_REPO  # noqa: E402

EXCLUDE_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}


def iter_app_files():
    for dirpath, dirnames, filenames in os.walk(str(APP_DIR)):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_NAMES)
        for fn in sorted(filenames):
            if fn.endswith(".pyc") or fn in EXCLUDE_NAMES:
                continue
            fp = Path(dirpath) / fn
            yield fp, fp.relative_to(ROOT).as_posix()


def sha256_file(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_app_update_zip():
    out = DIST / "hontex-app-v{}.zip".format(VERSION)
    with zipfile.ZipFile(str(out), "w", zipfile.ZIP_DEFLATED) as zf:
        for fp, rel in iter_app_files():
            zf.write(str(fp), arcname=rel)
    return out


def build_macos_bundle():
    out = DIST / "HonTex-v{}-macOS.zip".format(VERSION)
    plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>HonTex</string>
  <key>CFBundleDisplayName</key><string>HonTex</string>
  <key>CFBundleIdentifier</key><string>com.ivancuyler.hontex</string>
  <key>CFBundleVersion</key><string>{ver}</string>
  <key>CFBundleShortVersionString</key><string>{ver}</string>
  <key>CFBundleExecutable</key><string>HonTex</string>
  <key>CFBundlePackageType</key><string>APPL</string>
</dict>
</plist>
""".format(ver=VERSION)
    launcher = """#!/usr/bin/env bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"
RES_DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
  osascript -e 'display alert "Python 3 Required" message "Install Python 3 from python.org or brew install python3 to run HonTex."'
  exit 1
fi
exec "$PY" "$RES_DIR/app/server.py" --app-window
""".replace("\r\n", "\n")
    with zipfile.ZipFile(str(out), "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("HonTex.app/Contents/Info.plist", plist.replace("\r\n", "\n"))
        zi = zipfile.ZipInfo("HonTex.app/Contents/MacOS/HonTex")
        zi.create_system = 3  # Unix permissions preserved when built on Windows CI
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = (stat.S_IFREG | stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH) << 16
        zf.writestr(zi, launcher.encode("utf-8"))
        zf.writestr("HonTex.app/Contents/Resources/.installed", "1\n")
        for fp, rel in iter_app_files():
            zf.write(str(fp), arcname="HonTex.app/Contents/Resources/" + rel)
    return out


def build_linux_bundle():
    out = DIST / "HonTex-v{}-Linux.tar.gz".format(VERSION)
    launcher = """#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$DIR/app/server.py" --app-window "$@"
"""
    desktop = """[Desktop Entry]
Type=Application
Name=HonTex
Comment=Zero-Limit Local LaTeX Studio
Exec=sh -c '"$HOME/.local/share/HonTex/hontex"'
Icon=hontex
Terminal=false
Categories=Office;Education;Development;
"""
    with tarfile.open(str(out), "w:gz") as tf:
        for fp, rel in iter_app_files():
            tf.add(str(fp), arcname="HonTex/" + rel)
        for name, content, mode in [
            ("HonTex/hontex", launcher, 0o755),
            ("HonTex/hontex.desktop", desktop, 0o644),
            ("HonTex/.installed", "1\n", 0o644),
        ]:
            raw = content.encode("utf-8")
            ti = tarfile.TarInfo(name=name)
            ti.size = len(raw)
            ti.mode = mode
            import io
            tf.addfile(ti, io.BytesIO(raw))
    return out


def main():
    DIST.mkdir(parents=True, exist_ok=True)
    app_zip = build_app_update_zip()
    mac_zip = build_macos_bundle()
    lin_tgz = build_linux_bundle()

    app_sha = sha256_file(app_zip)
    base_dl = "https://github.com/{}/releases/download/v{}".format(GITHUB_REPO, VERSION)
    manifest = {
        "version": VERSION,
        "repo": GITHUB_REPO,
        "appBundleUrl": "{}/{}".format(base_dl, app_zip.name),
        "sha256": app_sha,
        "windowsInstallerUrl": "{}/HonTex-Setup-v{}-Windows.exe".format(base_dl, VERSION),
        "macOSBundleUrl": "{}/{}".format(base_dl, mac_zip.name),
        "linuxBundleUrl": "{}/{}".format(base_dl, lin_tgz.name),
    }
    manifest_path = DIST / "latest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("Built release artifacts in {}:".format(DIST))
    for p in (app_zip, mac_zip, lin_tgz, manifest_path):
        print(" - {} ({:.1f} KB)".format(p.name, p.stat().st_size / 1024.0))


if __name__ == "__main__":
    main()
