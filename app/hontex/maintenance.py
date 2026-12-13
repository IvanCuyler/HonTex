"""In-app cross-platform TinyTeX installer, verified self-updater, and sanitized crash reporter."""

import hashlib
import json
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .config import APP_DIR, GITHUB_REPO, ISSUES_NEW_URL, RELEASES_API_URL, ROOT_DIR, VERSION
from .security import (
    safe_extract_zip,
    sanitize_diagnostic_text,
    validate_update_download_url,
)
from .tex import build_subprocess_env, detect_toolchain

TINYTEX_ASSETS = {
    ("Windows", "AMD64"): "TinyTeX-1-windows.exe",
    ("Windows", "x86_64"): "TinyTeX-1-windows.exe",
    ("Darwin", "arm64"): "TinyTeX-1-darwin.tar.xz",
    ("Darwin", "x86_64"): "TinyTeX-1-darwin.tar.xz",
    ("Linux", "x86_64"): "TinyTeX-1-linux-x86_64.tar.xz",
    ("Linux", "aarch64"): "TinyTeX-1-linux-arm64.tar.xz",
}

STARTER_TEX_PACKAGES = [
    "preprint", "titlesec", "enumitem", "babel-english", "booktabs", "microtype", "multirow",
]


def parse_semver(ver_str):
    nums = [int(x) for x in re.findall(r"\d+", str(ver_str or "0"))]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


class MaintenanceService:
    """Handles sanitized crash reports, first-run TinyTeX install, and verified in-app updates."""

    def __init__(self, paths, get_tools_fn, refresh_tools_fn, broadcast_fn, get_server_fn):
        self.paths = paths
        self._get_tools = get_tools_fn
        self._refresh_tools = refresh_tools_fn
        self._broadcast = broadcast_fn
        self._get_server = get_server_fn
        self._tex_install_state = None
        self._update_cache = None

    # --- Sanitized Crash & Install Failure Reporting ---

    def record_report(self, kind, title, detail, context=None):
        crash_dir = self.paths["crashes"]
        crash_dir.mkdir(parents=True, exist_ok=True)
        rid = "{}-{}".format(time.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
        clean_title = sanitize_diagnostic_text(title, 140)
        clean_detail = sanitize_diagnostic_text(detail, 5000)
        tools = self._get_tools() or {}

        meta = {
            "id": rid,
            "kind": str(kind or "bug-report")[:40],
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "version": VERSION,
            "os": platform.system(),
            "osRelease": platform.release(),
            "arch": platform.machine(),
            "python": platform.python_version(),
            "texInstalled": bool(tools.get("pdflatex")),
            "context": context or {},
        }
        md_body = (
            "<!-- hontex-auto-report -->\n"
            "### Report Summary\n"
            "- **Type:** `{kind}`\n"
            "- **HonTex Version:** `{version}`\n"
            "- **OS / Arch:** `{os} {osRelease} ({arch})`\n"
            "- **Python:** `{python}`\n"
            "- **TeX Detected:** `{texInstalled}`\n"
            "- **Timestamp (UTC):** `{timestamp}`\n\n"
            "### Diagnostic Details\n"
            "```text\n{detail}\n```\n\n"
            "### Structured Metadata (for automated triage)\n"
            "```json\n{meta_json}\n```\n"
        ).format(
            kind=meta["kind"],
            version=meta["version"],
            os=meta["os"],
            osRelease=meta["osRelease"],
            arch=meta["arch"],
            python=meta["python"],
            texInstalled=meta["texInstalled"],
            timestamp=meta["timestamp"],
            detail=clean_detail[:2500],
            meta_json=json.dumps(meta, indent=2),
        )
        label = "install-failure" if meta["kind"] == "install-failure" else "crash-report"
        issue_url = "{}?{}".format(
            ISSUES_NEW_URL,
            urllib.parse.urlencode({
                "labels": "bug,{}".format(label),
                "title": "[{}] {}".format(meta["kind"], clean_title),
                "body": md_body,
            }),
        )
        rec = dict(meta)
        rec["title"] = clean_title
        rec["detail"] = clean_detail
        rec["issueUrl"] = issue_url
        try:
            (crash_dir / (rid + ".json")).write_text(json.dumps(rec, indent=2), encoding="utf-8")
        except Exception:
            pass
        return rec

    def list_reports(self):
        crash_dir = self.paths["crashes"]
        if not crash_dir.is_dir():
            return []
        out = []
        for fp in sorted(crash_dir.glob("*.json"), reverse=True)[:20]:
            try:
                out.append(json.loads(fp.read_text(encoding="utf-8")))
            except Exception:
                pass
        return out

    # --- In-App First-Run Cross-Platform TinyTeX Installer ---

    def get_tex_install_status(self):
        if self._tex_install_state is not None:
            return dict(self._tex_install_state)
        has_tex = bool((self._get_tools() or {}).get("pdflatex"))
        return {
            "running": False,
            "done": has_tex,
            "percent": 100 if has_tex else 0,
            "stage": "Ready" if has_tex else "Not installed",
            "error": "",
            "report": None,
        }

    def start_tex_install(self):
        st = self.get_tex_install_status()
        if st.get("running"):
            return st

        def _emit(pct, stage, running=True, done=False, err="", report=None):
            self._tex_install_state = {
                "running": running, "done": done, "percent": pct,
                "stage": stage, "error": err, "report": report,
            }
            self._broadcast({"type": "tex-install-progress", **self._tex_install_state})

        _emit(5, "Preparing portable TinyTeX download...")

        def _worker():
            tmp_dir = None
            try:
                key = (platform.system(), platform.machine())
                asset = TINYTEX_ASSETS.get(key)
                if not asset:
                    raise RuntimeError("Unsupported OS/architecture for auto-install: {}".format(key))
                target_dir = self.paths["tinytex"]
                url = "https://github.com/rstudio/tinytex-releases/releases/download/daily/" + asset
                tmp_dir = Path(tempfile.mkdtemp(prefix="hontex_tex_"))
                archive = tmp_dir / asset

                _emit(10, "Downloading {}...".format(asset))
                req = urllib.request.Request(url, headers={"User-Agent": "HonTex/{}".format(VERSION)})
                with urllib.request.urlopen(req, timeout=180) as resp:
                    total = int(resp.headers.get("Content-Length") or 0)
                    got = 0
                    with open(str(archive), "wb") as fh:
                        while True:
                            chunk = resp.read(131072)
                            if not chunk:
                                break
                            fh.write(chunk)
                            got += len(chunk)
                            if total > 0:
                                pct = 10 + int((got / total) * 55)
                                _emit(min(65, pct), "Downloading LaTeX engine ({:.1f} / {:.1f} MB)...".format(got / 1048576.0, total / 1048576.0))

                _emit(68, "Extracting portable TinyTeX...")
                ext_dir = tmp_dir / "extracted"
                ext_dir.mkdir(parents=True, exist_ok=True)
                sub_kwargs = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
                proc = subprocess.run(
                    ["tar", "-xf", str(archive), "-C", str(ext_dir)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    encoding="utf-8", errors="replace", timeout=180, **sub_kwargs
                )
                if proc.returncode != 0:
                    raise RuntimeError("Archive extraction failed: {}".format((proc.stdout or "")[:300]))

                inner = ext_dir / "TinyTeX"
                if not inner.is_dir():
                    inner = next(ext_dir.iterdir())
                if target_dir.exists():
                    shutil.rmtree(str(target_dir), ignore_errors=True)
                shutil.move(str(inner), str(target_dir))

                _emit(82, "Installing starter LaTeX packages (titlesec, enumitem, booktabs)...")
                tools, bin_dirs = self._refresh_tools()
                tlmgr = tools.get("tlmgr")
                if tlmgr:
                    subprocess.run(
                        [tlmgr, "install"] + STARTER_TEX_PACKAGES,
                        env=build_subprocess_env(bin_dirs),
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240, **sub_kwargs
                    )

                tools, _ = self._refresh_tools()
                if not tools.get("pdflatex"):
                    raise RuntimeError("TinyTeX extracted but pdflatex binary was not found.")
                _emit(100, "LaTeX engine installed and ready!", running=False, done=True)
            except Exception as exc:
                rep = self.record_report("install-failure", "TinyTeX auto-install failed: {}".format(exc), traceback.format_exc())
                _emit(0, "Installation failed", running=False, done=False, err=str(exc), report=rep)
            finally:
                if tmp_dir and tmp_dir.exists():
                    shutil.rmtree(str(tmp_dir), ignore_errors=True)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_tex_install_status()

    # --- Verified In-App Self-Updater ---

    def check_for_updates(self, force=False):
        if self._update_cache and not force and (time.time() - self._update_cache.get("_ts", 0)) < 1800:
            return {k: v for k, v in self._update_cache.items() if not k.startswith("_")}

        res = {
            "currentVersion": VERSION,
            "latestVersion": VERSION,
            "updateAvailable": False,
            "releaseNotes": "",
            "releaseUrl": "https://github.com/{}/releases".format(GITHUB_REPO),
            "downloadUrl": "",
            "sha256": "",
            "repo": GITHUB_REPO,
            "checkedAt": time.strftime("%H:%M:%S"),
        }
        try:
            req = urllib.request.Request(
                RELEASES_API_URL,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "HonTex/{}".format(VERSION)},
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                rel = json.loads(resp.read().decode("utf-8", errors="replace"))
            tag = (rel.get("tag_name") or "").lstrip("vV")
            if tag:
                res["latestVersion"] = tag
                res["releaseNotes"] = (rel.get("body") or "").strip()[:1500]
                res["releaseUrl"] = rel.get("html_url") or res["releaseUrl"]
                res["updateAvailable"] = parse_semver(tag) > parse_semver(VERSION)
            assets = rel.get("assets") or []
            manifest_asset = next((a for a in assets if a.get("name") == "latest.json"), None)
            if manifest_asset and manifest_asset.get("browser_download_url"):
                m_url = validate_update_download_url(manifest_asset["browser_download_url"])
                mreq = urllib.request.Request(m_url, headers={"User-Agent": "HonTex/{}".format(VERSION)})
                with urllib.request.urlopen(mreq, timeout=6) as mresp:
                    mdata = json.loads(mresp.read().decode("utf-8", errors="replace"))
                if mdata.get("version"):
                    res["latestVersion"] = str(mdata["version"]).lstrip("vV")
                    res["updateAvailable"] = parse_semver(res["latestVersion"]) > parse_semver(VERSION)
                res["downloadUrl"] = mdata.get("appBundleUrl") or mdata.get("downloadUrl") or ""
                res["sha256"] = mdata.get("sha256") or ""
            if not res["downloadUrl"]:
                zip_asset = next((a for a in assets if re.match(r"hontex-(app|update).*\.zip$", a.get("name") or "", re.I)), None)
                if zip_asset:
                    res["downloadUrl"] = zip_asset.get("browser_download_url") or ""
        except Exception as exc:
            res["checkError"] = sanitize_diagnostic_text(str(exc), 200)
        self._update_cache = dict(res, _ts=time.time())
        return res

    def apply_update(self, download_url="", expected_sha256=""):
        # Always verify against the official GitHub Release manifest so clients cannot inject arbitrary URLs or hashes
        info = self.check_for_updates(force=True)
        chosen_url = (info.get("downloadUrl") or "").strip()
        chosen_sha = (info.get("sha256") or "").strip()
        if not chosen_url:
            raise ValueError("No official HonTex update bundle is available to install.")
        if download_url and download_url.strip() != chosen_url:
            raise ValueError("Refused update URL mismatch against official GitHub Release manifest.")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", chosen_sha):
            raise ValueError("Refused update without a valid SHA-256 checksum in the official release manifest.")
        safe_url = validate_update_download_url(chosen_url)

        tmp_dir = Path(tempfile.mkdtemp(prefix="hontex_upd_"))
        pkg_zip = tmp_dir / "update.zip"
        try:
            req = urllib.request.Request(safe_url, headers={"User-Agent": "HonTex/{}".format(VERSION)})
            with urllib.request.urlopen(req, timeout=90) as resp:
                raw = resp.read()
            actual = hashlib.sha256(raw).hexdigest().lower()
            if actual != chosen_sha.lower():
                raise ValueError("Update checksum verification failed (SHA-256 mismatch). Update aborted safely.")
            pkg_zip.write_bytes(raw)

            stage_dir = tmp_dir / "stage"
            with zipfile.ZipFile(str(pkg_zip), "r") as zf:
                safe_extract_zip(zf, stage_dir)

            new_app = stage_dir / "app"
            if not new_app.is_dir():
                matches = list(stage_dir.glob("*/app"))
                new_app = matches[0] if matches else None
            if not new_app or not (new_app / "server.py").is_file():
                raise ValueError("Update archive missing app/server.py")

            backup_dir = ROOT_DIR / "_app_backup"
            if backup_dir.exists():
                shutil.rmtree(str(backup_dir), ignore_errors=True)
            shutil.copytree(str(APP_DIR), str(backup_dir))
            try:
                for src in new_app.rglob("*"):
                    if src.is_dir():
                        continue
                    rel = src.relative_to(new_app)
                    dst = APP_DIR / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(src), str(dst))
            except Exception:
                for src in backup_dir.rglob("*"):
                    if src.is_file():
                        dst = APP_DIR / src.relative_to(backup_dir)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(str(src), str(dst))
                raise

            def _relaunch():
                time.sleep(0.6)
                try:
                    sub_kwargs = {"creationflags": 0x08000000 | 0x00000008} if platform.system() == "Windows" else {}
                    args = [sys.executable, str(APP_DIR / "server.py")] + [a for a in sys.argv[1:] if a not in ("--open", "--app-window")]
                    subprocess.Popen(args, cwd=str(ROOT_DIR), **sub_kwargs)
                except Exception:
                    pass
                srv = self._get_server()
                if srv:
                    srv.shutdown()

            threading.Thread(target=_relaunch, daemon=True).start()
            return {"ok": True, "restarting": True, "message": "Update installed! Restarting HonTex..."}
        except Exception as exc:
            self.record_report("update-failure", "In-app update failed: {}".format(exc), traceback.format_exc())
            raise
        finally:
            shutil.rmtree(str(tmp_dir), ignore_errors=True)
