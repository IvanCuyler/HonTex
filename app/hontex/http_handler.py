"""HTTP/1.1 request handler with CSRF/Origin checks, Range PDF serving, and SSE."""

import base64
import hashlib
import html
import io
import json
import mimetypes
import os
import platform
import queue
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from . import ai as ai_mod
from . import gdrive as gdrive_mod
from .config import (
    APP_DIR,
    ASSETS_DIR,
    BUILD_DIR_NAME,
    GITHUB_REPO,
    ISSUES_NEW_URL,
    MAX_JSON_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    MAX_UPLOAD_DECODED_BYTES,
    ROOT_DIR,
    TEMPLATES,
    VERSION,
    WEB_DIR,
)
from .security import (
    apply_security_headers,
    is_relative_to,
    is_valid_local_host_header,
    is_valid_local_origin,
    safe_resolve,
    sanitize_diagnostic_text,
    slugify,
)


def compute_backend_code_hash():
    """Fingerprint backend modules so launchers automatically replace stale running instances."""
    h = hashlib.sha256()
    pkg_dir = APP_DIR / "hontex"
    files = sorted(pkg_dir.glob("*.py"), key=lambda p: p.name) if pkg_dir.is_dir() else []
    files.append(APP_DIR / "server.py")
    for fp in files:
        try:
            h.update(fp.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:16]


SERVER_CODE_HASH = compute_backend_code_hash()


def make_handler(app):
    class HonTexHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            if os.environ.get("HONTEX_DEBUG"):
                super().log_message(fmt, *args)

        def _check_local_host(self):
            if not is_valid_local_host_header(self.headers.get("Host")):
                self._send_json({"error": "Localhost access only"}, 403)
                return False
            return True

        def _check_mutation_security(self):
            """Block cross-site CSRF & cross-origin writes on POST/PUT/PATCH/DELETE."""
            if not self._check_local_host():
                return False
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site in ("cross-site", "same-site"):
                self._send_json({"error": "Cross-site requests are blocked"}, 403)
                return False
            origin = self.headers.get("Origin")
            if origin and not is_valid_local_origin(origin):
                self._send_json({"error": "Untrusted Origin header"}, 403)
                return False
            referer = self.headers.get("Referer")
            if referer and not is_valid_local_origin(referer):
                self._send_json({"error": "Untrusted Referer header"}, 403)
                return False
            # Custom header prevents simple cross-origin form/fetch CSRF from any third-party tab
            if self.headers.get("X-HonTex-Requested-With") != "1":
                self._send_json({"error": "Missing anti-CSRF header (X-HonTex-Requested-With)"}, 403)
                return False
            return True

        def _send_json(self, obj, status=200):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            apply_security_headers(self)
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, data, content_type, filename=None, inline=False, cache="no-store", head_only=False):
            total = len(data)
            is_pdf = content_type.startswith("application/pdf")
            safe_fname = re.sub(r'["\\\r\n]', "_", filename) if filename else None
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                m = re.match(r"bytes=(\d*)-(\d*)", range_hdr)
                if m:
                    start = int(m.group(1)) if m.group(1) else 0
                    end = min(int(m.group(2)) if m.group(2) else total - 1, total - 1)
                    if start <= end < total:
                        chunk = data[start:end + 1]
                        self.send_response(206)
                        self.send_header("Content-Type", content_type)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", "bytes {}-{}/{}".format(start, end, total))
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Cache-Control", cache)
                        apply_security_headers(self, allow_inline_pdf=is_pdf)
                        if safe_fname:
                            disp = "inline" if inline else "attachment"
                            self.send_header("Content-Disposition", '{}; filename="{}"'.format(disp, safe_fname))
                        self.end_headers()
                        if not head_only:
                            self.wfile.write(chunk)
                        return

            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(total))
            self.send_header("Cache-Control", cache)
            apply_security_headers(self, allow_inline_pdf=is_pdf)
            if safe_fname:
                disp = "inline" if inline else "attachment"
                self.send_header("Content-Disposition", '{}; filename="{}"'.format(disp, safe_fname))
            self.end_headers()
            if not head_only:
                self.wfile.write(data)

        def _read_json_body(self, max_bytes=MAX_JSON_BODY_BYTES):
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0 or length > max_bytes:
                raise ValueError("Request payload exceeds limit ({} MB)".format(max_bytes // 1048576))
            if length == 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _serve_pdf(self, pid, qs, head_only=False):
            if pid not in app.projects:
                return self._send_json({"error": "Project not found"}, 404)
            proj = app.projects[pid]
            root = Path(proj["path"])
            main_stem = Path(proj.get("mainFile", "main.tex")).stem
            pdf_path = root / BUILD_DIR_NAME / (main_stem + ".pdf")
            if not pdf_path.is_file():
                pdf_path = root / (main_stem + ".pdf")
            if not pdf_path.is_file():
                return self._send_json({"error": "PDF not yet compiled"}, 404)
            dl = qs.get("download", ["0"])[0] == "1"
            return self._send_bytes(
                pdf_path.read_bytes(), "application/pdf",
                filename=main_stem + ".pdf", inline=not dl, head_only=head_only,
            )

        def do_HEAD(self):
            if not self._check_local_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            m = re.match(r"^/api/projects/([^/]+)/pdf$", parsed.path)
            if m:
                return self._serve_pdf(urllib.parse.unquote(m.group(1)), qs, head_only=True)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            apply_security_headers(self)
            self.end_headers()

        def do_GET(self):
            if not self._check_local_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/health", "/healthz", "/api/health"):
                return self._send_json({
                    "status": "ok", "app": "hontex", "version": VERSION,
                    "codeHash": SERVER_CODE_HASH, "activeProjectId": app.active_project_id,
                })

            if path == "/favicon.ico":
                ico = ASSETS_DIR / "hontex.ico"
                if ico.is_file():
                    return self._send_bytes(ico.read_bytes(), "image/x-icon", cache="no-cache")
            if path in ("/logo.png", "/logo-256.png", "/logo-192.png", "/logo-64.png", "/logo-48.png", "/logo-32.png"):
                fname = "hontex-256.png" if path == "/logo.png" else path.lstrip("/").replace("logo-", "hontex-")
                png = ASSETS_DIR / fname
                if not png.is_file():
                    png = ASSETS_DIR / "hontex-256.png"
                if png.is_file():
                    return self._send_bytes(png.read_bytes(), "image/png", cache="no-cache")
            if path == "/manifest.json":
                return self._send_json({
                    "name": "HonTex — Local LaTeX Studio", "short_name": "HonTex",
                    "start_url": "/", "display": "standalone",
                    "background_color": "#111112", "theme_color": "#161618",
                    "icons": [
                        {"src": "/logo-32.png?v=10", "sizes": "32x32", "type": "image/png"},
                        {"src": "/logo-48.png?v=10", "sizes": "48x48", "type": "image/png"},
                        {"src": "/logo-192.png?v=10", "sizes": "192x192", "type": "image/png"},
                        {"src": "/logo-256.png?v=9", "sizes": "256x256", "type": "image/png"},
                    ],
                })

            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                apply_security_headers(self)
                self.end_headers()
                q = queue.Queue(maxsize=64)
                with app.sse_lock:
                    app.sse_clients.append(q)
                try:
                    self.wfile.write(b'data: {"type":"connected"}\n\n')
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with app.sse_lock:
                        if q in app.sse_clients:
                            app.sse_clients.remove(q)
                return

            if path == "/api/env":
                return self._send_json({
                    "version": VERSION, "githubRepo": GITHUB_REPO, "issuesNewUrl": ISSUES_NEW_URL,
                    "platform": platform.system(), "python": platform.python_version(),
                    "tools": {k: bool(v) for k, v in app.tools.items()}, "toolPaths": app.tools,
                    "templates": [{"id": tid, "label": t["label"], "description": t["description"]} for tid, t in TEMPLATES.items()],
                    "activeProjectId": app.active_project_id,
                    "honTexDir": str(ROOT_DIR), "dataDir": str(app.paths["data_dir"]),
                    "ai": app.get_public_ai_config(),
                    "texInstall": app.maintenance.get_tex_install_status(),
                    "updatePrefs": app.get_update_prefs(),
                })

            if path == "/api/setup/status":
                return self._send_json(app.maintenance.get_tex_install_status())
            if path == "/api/updates/prefs":
                return self._send_json(app.get_update_prefs())
            if path == "/api/updates/check":
                res = app.maintenance.check_for_updates(force=(qs.get("force", ["0"])[0] == "1"))
                res["prefs"] = app.get_update_prefs()
                return self._send_json(res)
            if path == "/api/reports":
                return self._send_json({"reports": app.maintenance.list_reports(), "issuesNewUrl": ISSUES_NEW_URL})
            if path == "/api/ai/config":
                return self._send_json(app.get_public_ai_config(refresh_live=(qs.get("refresh", ["0"])[0] == "1")))
            if path == "/api/storage/drives":
                pid = qs.get("projectId", [app.active_project_id or ""])[0]
                return self._send_json(app.gdrive.status(pid))

            if path == "/api/gdrive/auth-url":
                host_port = self.headers.get("Host") or "127.0.0.1:8787"
                try:
                    return self._send_json(app.gdrive.create_auth_url(host_port))
                except Exception as exc:
                    return self._send_json({"error": str(exc)}, 400)

            if path == "/api/gdrive/callback":
                code = qs.get("code", [""])[0]
                state_param = qs.get("state", [""])[0]
                err = qs.get("error", [""])[0]
                if err or not code:
                    safe_err = html.escape(err or "Missing authorization code", quote=True)
                    page = "<!DOCTYPE html><html><body style='font-family:sans-serif;background:#17202d;color:#eef3fa;padding:40px;'><h2>Google Drive sign-in cancelled</h2><p>{}</p><p>You can close this tab.</p></body></html>".format(safe_err)
                    return self._send_bytes(page.encode("utf-8"), "text/html; charset=utf-8")
                try:
                    host_port = self.headers.get("Host") or "127.0.0.1:8787"
                    cfg = app.gdrive.exchange_code(code, state_param, host_port)
                    safe_email = html.escape(cfg.get("email") or "ready", quote=True)
                    page = "<!DOCTYPE html><html><body style='font-family:sans-serif;background:#17202d;color:#eef3fa;padding:40px;'><h2>Connected Google Drive ({})</h2><p>You can close this tab and return to HonTex.</p></body></html>".format(safe_email)
                    return self._send_bytes(page.encode("utf-8"), "text/html; charset=utf-8")
                except Exception as exc:
                    safe_exc = html.escape(sanitize_diagnostic_text(str(exc), 400), quote=True)
                    page = "<!DOCTYPE html><html><body style='font-family:sans-serif;background:#17202d;color:#ff5c54;padding:40px;'><h2>Google Drive Connection Error</h2><pre>{}</pre></body></html>".format(safe_exc)
                    return self._send_bytes(page.encode("utf-8"), "text/html; charset=utf-8")

            if path == "/api/ai/activity":
                pid = qs.get("projectId", [""])[0]
                return self._send_json({"activity": [a for a in app.ai_activity if not pid or a["projectId"] == pid]})

            if path == "/api/projects":
                return self._send_json({"projects": app.list_projects(), "activeProjectId": app.active_project_id})

            m = re.match(r"^/api/projects/([^/]+)/(.*)$", path)
            if m:
                pid = urllib.parse.unquote(m.group(1))
                sub = m.group(2)
                if pid not in app.projects:
                    return self._send_json({"error": "Project not found"}, 404)
                proj = app.projects[pid]
                root = Path(proj["path"])
                try:
                    if sub == "files":
                        return self._send_json(app.get_file_tree(pid))
                    if sub == "file":
                        rel = qs.get("path", [""])[0]
                        if qs.get("raw", ["0"])[0] == "1":
                            fp = safe_resolve(root, rel)
                            if not fp.is_file():
                                return self._send_json({"error": "File not found"}, 404)
                            mime = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
                            return self._send_bytes(fp.read_bytes(), mime)
                        return self._send_json(app.read_project_file(pid, rel))
                    if sub == "status":
                        return self._send_json({"project": proj, "build": app.build_states.get(pid)})
                    if sub == "pdf":
                        return self._serve_pdf(pid, qs, head_only=False)
                    if sub == "pages/text-layer.json":
                        tl_path = root / BUILD_DIR_NAME / "pages" / "text_layer.json"
                        if not tl_path.is_file():
                            return self._send_json({"pages": {}})
                        return self._send_bytes(tl_path.read_bytes(), "application/json; charset=utf-8")
                    m_pg = re.match(r"^pages/(\d+)\.png$", sub)
                    if m_pg:
                        img_path = root / BUILD_DIR_NAME / "pages" / "page_{}.png".format(int(m_pg.group(1)))
                        if not img_path.is_file():
                            return self._send_json({"error": "Page image not found"}, 404)
                        return self._send_bytes(img_path.read_bytes(), "image/png")
                    if sub == "synctex/forward":
                        return self._send_json(app.synctex_forward(pid, qs.get("file", [proj.get("mainFile", "main.tex")])[0], int(qs.get("line", ["1"])[0])))
                    if sub == "synctex/reverse":
                        return self._send_json(app.synctex_reverse(pid, int(qs.get("page", ["1"])[0]), float(qs.get("xRatio", ["0.5"])[0]), float(qs.get("yRatio", ["0.5"])[0])))
                    if sub == "snapshots":
                        return self._send_json({"snapshots": app.list_snapshots(pid)})
                    m_diff = re.match(r"^snapshots/([^/]+)/diff$", sub)
                    if m_diff:
                        return self._send_json(app.diff_snapshot(pid, m_diff.group(1), qs.get("path", [proj.get("mainFile", "main.tex")])[0]))
                    if sub == "export-zip":
                        buf = io.BytesIO()
                        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                            for rel, (_, _, fp) in app._scan_project_files(root).items():
                                zf.write(str(fp), arcname=rel)
                        return self._send_bytes(buf.getvalue(), "application/zip", filename=slugify(proj["name"]) + ".zip")
                except Exception as exc:
                    return self._send_json({"error": str(exc)}, 400)

            rel_web = "index.html" if path in ("", "/") else urllib.parse.unquote(path).lstrip("/")
            try:
                asset = safe_resolve(WEB_DIR, rel_web)
            except ValueError:
                return self._send_json({"error": "Forbidden"}, 403)
            if is_relative_to(asset, WEB_DIR) and asset.is_file():
                mime = mimetypes.guess_type(str(asset))[0] or "application/octet-stream"
                if asset.suffix.lower() == ".js":
                    mime = "application/javascript; charset=utf-8"
                elif mime.startswith("text/"):
                    mime += "; charset=utf-8"
                return self._send_bytes(asset.read_bytes(), mime)

            self._send_json({"error": "Not found"}, 404)

        def do_POST(self):
            if not self._check_mutation_security():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            max_len = MAX_UPLOAD_BODY_BYTES if (path.endswith("/files/upload") or path == "/api/projects/import-zip") else MAX_JSON_BODY_BYTES
            try:
                body = self._read_json_body(max_bytes=max_len)
            except Exception as exc:
                return self._send_json({"error": "Invalid request body: {}".format(exc)}, 400)

            try:
                if path == "/api/shutdown":
                    self._send_json({"ok": True, "message": "Shutting down HonTex server..."})
                    if app.server_ref:
                        threading.Thread(target=app.server_ref.shutdown, daemon=True).start()
                    return
                if path == "/api/projects":
                    if body.get("mode", "template") == "existing":
                        proj = app.add_existing_project(body.get("name", ""), body.get("path", ""))
                    else:
                        proj = app.create_project_from_template(body.get("name", "Untitled"), body.get("template", "starter"))
                    return self._send_json({"project": proj}, 201)
                if path == "/api/projects/import-zip":
                    b64 = body.get("base64", "")
                    if not b64:
                        return self._send_json({"error": "Missing zip archive data"}, 400)
                    raw_zip = base64.b64decode(b64)
                    proj, file_count = app.import_project_from_zip(
                        body.get("name", ""),
                        raw_zip,
                        filename=body.get("filename", "project.zip"),
                    )
                    return self._send_json({"project": proj, "fileCount": file_count}, 201)
                if path == "/api/tex/install-package":
                    res = app.install_tex_package(body.get("package", ""))
                    return self._send_json(res, 200 if res.get("success") else 500)
                if path == "/api/ai/config":
                    return self._send_json(app.save_ai_config(body))
                if path == "/api/ai/warmup":
                    return self._send_json(app.ai_warmup(
                        pid=body.get("projectId"),
                        chat_session_id=body.get("chatSessionId", ""),
                        force_models=bool(body.get("forceModels", False)),
                        provider=body.get("provider"),
                    ))
                if path == "/api/ai/reset-session":
                    return self._send_json(app.ai_reset_session(
                        pid=body.get("projectId"),
                        chat_session_id=body.get("chatSessionId", ""),
                        provider=body.get("provider"),
                    ))
                if path == "/api/ai/refresh-models":
                    return self._send_json(app.get_public_ai_config(refresh_live=True))
                if path == "/api/ai/test":
                    return self._send_json(app.ai_test(body.get("provider"), model=body.get("model")))
                if path == "/api/ai/connect":
                    return self._send_json(app.start_ai_connect(body.get("provider", ""), allow_install=bool(body.get("allowInstall", False))))
                if path == "/api/ai/connect/code":
                    return self._send_json(app.submit_ai_connect_code(body.get("provider", ""), body.get("code", "")))
                if path == "/api/ai/connect/cancel":
                    return self._send_json(app.cancel_ai_connect(body.get("provider", "")))
                if path == "/api/ai/disconnect":
                    return self._send_json(app.disconnect_ai_account(body.get("provider", ""), clear_api_key=bool(body.get("clearApiKey", False))))
                if path == "/api/ai/cli/install":
                    return self._send_json(app.install_ai_cli(body.get("provider", "")))
                if path == "/api/ai/cli/login":
                    return self._send_json(app.launch_ai_cli_login(body.get("provider", "")))
                if path == "/api/gdrive/config":
                    return self._send_json(app.gdrive.update_config(body))
                if path == "/api/gdrive/test":
                    return self._send_json(app.gdrive.test_connection())
                if path == "/api/setup/install-tex":
                    return self._send_json(app.maintenance.start_tex_install())
                if path == "/api/updates/prefs":
                    return self._send_json(app.save_update_prefs(body))
                if path == "/api/updates/apply":
                    return self._send_json(app.maintenance.apply_update(body.get("downloadUrl", ""), body.get("sha256", "")))
                if path == "/api/reports/create":
                    rec = app.maintenance.record_report(
                        body.get("kind", "bug-report"), body.get("title", "User diagnostic report"),
                        body.get("detail", ""), context=body.get("context"),
                    )
                    return self._send_json({"report": rec}, 201)

                if path == "/api/ai/chat-stream":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    apply_security_headers(self)
                    self.end_headers()

                    def _emit(evt_obj):
                        try:
                            self.wfile.write(("data: " + json.dumps(evt_obj) + "\n\n").encode("utf-8"))
                            self.wfile.flush()
                        except Exception:
                            pass

                    try:
                        res = app.ai_chat_stream(
                            body["projectId"], body["file"], body.get("prompt", ""),
                            on_delta=lambda txt: _emit({"type": "delta", "text": txt}),
                            selection=body.get("selection", ""),
                            include_errors=body.get("includeErrors", True),
                            history=body.get("history", []),
                            auto_apply=body.get("autoApply"),
                            app_mode=body.get("appMode"),
                            effort=body.get("effort"),
                            model=body.get("model"),
                            chat_session_id=body.get("chatSessionId", ""),
                        )
                        _emit({"type": "done", "result": res})
                    except ai_mod.AIProviderError as pe:
                        _emit({
                            "type": "error",
                            "error": str(pe),
                            "errorKind": pe.kind,
                            "authRequired": pe.auth_required,
                        })
                    except urllib.error.HTTPError as he:
                        _emit({"type": "error", "error": "HTTP {}: {}".format(he.code, ai_mod.extract_http_error_message(he)[:360])})
                    except Exception as exc:
                        _emit({"type": "error", "error": sanitize_diagnostic_text(str(exc) or exc.__class__.__name__, 360)})
                    return

                if path == "/api/ai/chat":
                    res = app.ai_chat(
                        body["projectId"], body["file"], body.get("prompt", ""),
                        selection=body.get("selection", ""), include_errors=body.get("includeErrors", True),
                        history=body.get("history", []), auto_apply=body.get("autoApply"),
                        app_mode=body.get("appMode"), effort=body.get("effort"),
                        model=body.get("model"), chat_session_id=body.get("chatSessionId", ""),
                    )
                    return self._send_json(res)
                if path == "/api/ai/handoff":
                    res = app.ai_handoff(
                        body["projectId"], body["file"], body.get("prompt", ""),
                        selection=body.get("selection", ""), cursor_line=int(body.get("cursorLine", 1)),
                    )
                    return self._send_json(res)
                if path == "/api/ai/apply":
                    pid, rel, new_content = body["projectId"], body["file"], body["content"]
                    snap = app.create_snapshot(pid, label="Before AI apply ({})".format(rel), source="auto-ai")
                    app.write_project_file(pid, rel, new_content)
                    comp = app.compile_project(pid)
                    app.ai_activity.insert(0, {
                        "timestamp": time.strftime("%H:%M:%S"), "projectId": pid, "path": rel,
                        "snapshotId": snap["id"], "linesChanged": 0, "source": "Built-in AI",
                    })
                    return self._send_json({"ok": True, "snapshot": snap, "build": comp})

                m = re.match(r"^/api/projects/([^/]+)/(.*)$", path)
                if m:
                    pid, sub = urllib.parse.unquote(m.group(1)), m.group(2)
                    if pid not in app.projects:
                        return self._send_json({"error": "Project not found"}, 404)
                    proj = app.projects[pid]
                    root = Path(proj["path"])

                    if sub == "compile":
                        return self._send_json(app.compile_project(pid, engine=body.get("engine"), main_file=body.get("mainFile"), clean=bool(body.get("clean"))))
                    if sub == "open-folder":
                        rel = body.get("file", "")
                        target = safe_resolve(root, rel) if rel else root
                        gdrive_mod.open_in_file_manager(target)
                        return self._send_json({"ok": True, "path": str(target)})
                    if sub == "mirror":
                        target_dir = (body.get("syncPath") or proj.get("syncPath") or "").strip()
                        if not target_dir:
                            return self._send_json({"error": "Enter a destination folder path first."}, 400)
                        if "autoSync" in body or "syncPath" in body:
                            app.update_project(pid, {"syncPath": target_dir, "autoSync": bool(body.get("autoSync", proj.get("autoSync", False)))})
                        return self._send_json(app.mirror_project(pid, target_dir))
                    if sub == "gdrive/upload":
                        if "gdriveAutoSync" in body:
                            app.update_project(pid, {"gdriveAutoSync": bool(body["gdriveAutoSync"])})
                        return self._send_json(app.gdrive_upload_project(pid))
                    if sub == "files/create":
                        rel, ftype = body.get("path", "").strip(), body.get("type", "file")
                        fp = safe_resolve(root, rel)
                        if ftype == "dir":
                            fp.mkdir(parents=True, exist_ok=True)
                        else:
                            fp.parent.mkdir(parents=True, exist_ok=True)
                            if not fp.exists():
                                fp.write_text(body.get("content", ""), encoding="utf-8")
                        return self._send_json({"ok": True, "path": rel}, 201)
                    if sub == "files/rename":
                        old_p, new_p = safe_resolve(root, body.get("oldPath", "")), safe_resolve(root, body.get("newPath", ""))
                        if not old_p.exists():
                            return self._send_json({"error": "Source path not found"}, 404)
                        new_p.parent.mkdir(parents=True, exist_ok=True)
                        old_p.rename(new_p)
                        if proj.get("mainFile") == body.get("oldPath"):
                            app.update_project(pid, {"mainFile": body.get("newPath")})
                        return self._send_json({"ok": True})
                    if sub == "files/upload":
                        rel = body.get("path", "").strip()
                        decoded = base64.b64decode(body.get("base64", ""), validate=True)
                        if len(decoded) > MAX_UPLOAD_DECODED_BYTES:
                            return self._send_json({"error": "Uploaded file exceeds 25 MB limit"}, 413)
                        fp = safe_resolve(root, rel)
                        fp.parent.mkdir(parents=True, exist_ok=True)
                        fp.write_bytes(decoded)
                        return self._send_json({"ok": True, "path": rel}, 201)
                    if sub == "snapshots":
                        return self._send_json({"snapshot": app.create_snapshot(pid, label=body.get("label", "Manual snapshot"))}, 201)
                    m_res = re.match(r"^snapshots/([^/]+)/restore$", sub)
                    if m_res:
                        return self._send_json(app.restore_snapshot(pid, m_res.group(1), rel_path=body.get("path")))

            except ai_mod.AIProviderError as pe:
                st = pe.status_code if pe.status_code in (401, 403, 404, 429, 503, 504) else 400
                return self._send_json({
                    "error": str(pe),
                    "errorKind": pe.kind,
                    "authRequired": pe.auth_required,
                }, st)
            except urllib.error.HTTPError as he:
                return self._send_json({"error": "HTTP {}: {}".format(he.code, ai_mod.extract_http_error_message(he)[:420])}, 502)
            except urllib.error.URLError as ue:
                return self._send_json({"error": "Could not reach API server: {}".format(sanitize_diagnostic_text(str(ue.reason), 240))}, 502)
            except TimeoutError:
                return self._send_json({"error": "Connection timed out while contacting the remote API."}, 504)
            except Exception as exc:
                return self._send_json({"error": sanitize_diagnostic_text(str(exc) or exc.__class__.__name__, 400)}, 400)

            self._send_json({"error": "Not found"}, 404)

        def do_PUT(self):
            if not self._check_mutation_security():
                return
            parsed = urllib.parse.urlparse(self.path)
            m = re.match(r"^/api/projects/([^/]+)/file$", parsed.path)
            if not m:
                return self._send_json({"error": "Not found"}, 404)
            pid = urllib.parse.unquote(m.group(1))
            if pid not in app.projects:
                return self._send_json({"error": "Project not found"}, 404)
            try:
                body = self._read_json_body()
                return self._send_json(app.write_project_file(pid, body["path"], body.get("content", "")))
            except Exception as exc:
                return self._send_json({"error": str(exc)}, 400)

        def do_PATCH(self):
            if not self._check_mutation_security():
                return
            parsed = urllib.parse.urlparse(self.path)
            m = re.match(r"^/api/projects/([^/]+)$", parsed.path)
            if not m:
                return self._send_json({"error": "Not found"}, 404)
            pid = urllib.parse.unquote(m.group(1))
            try:
                body = self._read_json_body()
                return self._send_json({"project": app.update_project(pid, body)})
            except Exception as exc:
                return self._send_json({"error": str(exc)}, 400)

        def do_DELETE(self):
            if not self._check_mutation_security():
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            m_proj = re.match(r"^/api/projects/([^/]+)$", parsed.path)
            if m_proj:
                try:
                    app.remove_project(urllib.parse.unquote(m_proj.group(1)))
                    return self._send_json({"ok": True})
                except Exception as exc:
                    return self._send_json({"error": str(exc)}, 400)

            m_file = re.match(r"^/api/projects/([^/]+)/file$", parsed.path)
            if m_file:
                pid = urllib.parse.unquote(m_file.group(1))
                if pid not in app.projects:
                    return self._send_json({"error": "Project not found"}, 404)
                try:
                    root = Path(app.projects[pid]["path"])
                    fp = safe_resolve(root, qs.get("path", [""])[0])
                    if fp == root.resolve():
                        raise ValueError("Cannot delete project root")
                    if fp.is_dir():
                        shutil.rmtree(str(fp))
                    elif fp.is_file():
                        fp.unlink()
                    return self._send_json({"ok": True})
                except Exception as exc:
                    return self._send_json({"error": str(exc)}, 400)

            self._send_json({"error": "Not found"}, 404)

    return HonTexHandler
