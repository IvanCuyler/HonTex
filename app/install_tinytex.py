#!/usr/bin/env python3
"""
Portable TinyTeX bootstrapper for HonTex.
Downloads TinyTeX-1 (no admin rights required) into ../tinytex/ and installs
common CV & academic LaTeX packages so HonTex works out of the box.
"""

import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TARGET_DIR = ROOT_DIR / "tinytex"

ASSETS = {
    ("Windows", "AMD64"): "TinyTeX-1-windows.exe",
    ("Windows", "x86_64"): "TinyTeX-1-windows.exe",
    ("Darwin", "arm64"): "TinyTeX-1-darwin.tar.xz",
    ("Darwin", "x86_64"): "TinyTeX-1-darwin.tar.xz",
    ("Linux", "x86_64"): "TinyTeX-1-linux-x86_64.tar.xz",
    ("Linux", "aarch64"): "TinyTeX-1-linux-arm64.tar.xz",
}

STARTER_PACKAGES = [
    "preprint",
    "titlesec",
    "enumitem",
    "babel-english",
    "booktabs",
    "microtype",
    "multirow",
]


def main():
    if TARGET_DIR.is_dir() and any(TARGET_DIR.rglob("pdflatex*")):
        print("Portable TinyTeX is already installed in:", TARGET_DIR)
        return

    key = (platform.system(), platform.machine())
    asset = ASSETS.get(key)
    if not asset:
        print("Unsupported OS/architecture:", key)
        print("Install TeX Live or MiKTeX manually and HonTex will auto-detect it.")
        sys.exit(1)

    url = "https://github.com/rstudio/tinytex-releases/releases/download/daily/" + asset
    archive = ROOT_DIR / asset
    print("Downloading {} ...".format(url))
    urllib.request.urlretrieve(url, str(archive))

    tmp_extract = ROOT_DIR / "_tinytex_tmp"
    if tmp_extract.exists():
        shutil.rmtree(str(tmp_extract))
    tmp_extract.mkdir(parents=True)

    print("Extracting archive...")
    subprocess.run(["tar", "-xf", str(archive), "-C", str(tmp_extract)], check=True)
    archive.unlink()

    extracted_inner = tmp_extract / "TinyTeX"
    if not extracted_inner.is_dir():
        extracted_inner = next(tmp_extract.iterdir())
    if TARGET_DIR.exists():
        shutil.rmtree(str(TARGET_DIR))
    shutil.move(str(extracted_inner), str(TARGET_DIR))
    shutil.rmtree(str(tmp_extract), ignore_errors=True)

    tlmgr_candidates = list(TARGET_DIR.rglob("tlmgr.bat" if platform.system() == "Windows" else "tlmgr"))
    if tlmgr_candidates:
        tlmgr = str(tlmgr_candidates[0])
        print("Installing starter LaTeX packages:", ", ".join(STARTER_PACKAGES))
        subprocess.run([tlmgr, "install"] + STARTER_PACKAGES, check=False)

    print("Done! Portable TinyTeX is ready in:", TARGET_DIR)


if __name__ == "__main__":
    main()
