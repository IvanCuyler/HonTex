"""Google Drive OAuth2 (PKCE) connector and local folder mirroring."""

import base64
import hashlib
import hmac
import json
import mimetypes
import platform
import secrets
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .config import DEFAULT_GOOGLE_CLIENT_ID
from .security import escape_gdrive_query, is_safe_sync_file, unprotect_secret, write_secret_json


def detect_cloud_folders():
    """Detect local Google Drive / OneDrive / Dropbox sync folders automatically."""
    found = []
    seen = set()

    def add(label, path_obj, kind):
        try:
            res = str(path_obj.resolve())
            if path_obj.is_dir() and res.lower() not in seen:
                seen.add(res.lower())
                found.append({"label": label, "path": res, "kind": kind})
        except Exception:
            pass

    home = Path.home()
    sys_name = platform.system()
    if sys_name == "Windows":
        for drv in ("G", "H", "I", "F", "E", "D"):
            for sub in ("My Drive", "Shared drives"):
                p = Path("{}:\\{}".format(drv, sub))
                if p.is_dir():
                    add("Google Drive ({}:\\{})".format(drv, sub), p, "gdrive")
        for cand_name, kind in (
            ("Google Drive", "gdrive"),
            ("My Drive", "gdrive"),
            ("OneDrive", "onedrive"),
            ("Dropbox", "dropbox"),
        ):
            add(cand_name, home / cand_name, kind)
        try:
            for child in home.iterdir():
                try:
                    if child.name.lower().startswith("onedrive") and child.is_dir():
                        add(child.name, child, "onedrive")
                except OSError:
                    pass
        except OSError:
            pass
    elif sys_name == "Darwin":
        cs = home / "Library" / "CloudStorage"
        if cs.is_dir():
            for child in sorted(cs.iterdir()):
                if child.is_dir():
                    low = child.name.lower()
                    if "google" in low:
                        my_d = child / "My Drive"
                        add("Google Drive ({})".format(child.name), my_d if my_d.is_dir() else child, "gdrive")
                    elif "onedrive" in low:
                        add(child.name, child, "onedrive")
                    elif "dropbox" in low:
                        add(child.name, child, "dropbox")
    else:
        for cand_name, kind in (("GoogleDrive", "gdrive"), ("google-drive", "gdrive"), ("Dropbox", "dropbox")):
            add(cand_name, home / cand_name, kind)
    return found


def open_in_file_manager(target_path):
    p = Path(target_path)
    sys_name = platform.system()
    if sys_name == "Windows":
        cmd = ["explorer.exe", "/select," + str(p)] if p.is_file() else ["explorer.exe", str(p)]
        subprocess.Popen(cmd)
    elif sys_name == "Darwin":
        subprocess.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent if p.is_file() else p)])


class GoogleDriveConnector:
    """Manages PKCE + CSRF-state OAuth 2.0 tokens and Drive v3 uploads for a HonTex instance."""

    OAUTH_TTL_SECONDS = 600

    def __init__(self, config_path):
        self.config_path = Path(config_path)
        self._pending_oauth = None  # {"state": str, "verifier": str, "expires_at": float}

    def load_config(self):
        default = {
            "clientId": "",
            "clientSecret": "",
            "accessToken": "",
            "refreshToken": "",
            "expiresAt": 0,
            "email": "",
            "projectFolders": {},
        }
        if self.config_path.is_file():
            try:
                default.update(json.loads(self.config_path.read_text(encoding="utf-8")))
            except Exception:
                pass
        for sk in ("clientSecret", "accessToken", "refreshToken"):
            if isinstance(default.get(sk), str) and default[sk]:
                default[sk] = unprotect_secret(default[sk])
        return default

    def _effective_client_id(self, cfg):
        return (cfg.get("clientId") or DEFAULT_GOOGLE_CLIENT_ID or "").strip()

    def save_config(self, cfg):
        write_secret_json(self.config_path, cfg)

    def status(self, pid=None):
        cfg = self.load_config()
        connected = bool(cfg.get("accessToken") or cfg.get("refreshToken"))
        folder_id = (cfg.get("projectFolders") or {}).get(pid) if pid else None
        eff_id = self._effective_client_id(cfg)
        return {
            "connected": connected,
            "email": cfg.get("email", ""),
            "hasClientId": bool(eff_id),
            "hasBuiltInClientId": bool(DEFAULT_GOOGLE_CLIENT_ID),
            "clientId": cfg.get("clientId", ""),
            "folderUrl": ("https://drive.google.com/drive/folders/" + folder_id) if folder_id else "",
            "detectedDrives": detect_cloud_folders(),
        }

    def update_config(self, updates):
        cfg = self.load_config()
        if updates.get("disconnect"):
            cfg.update({"accessToken": "", "refreshToken": "", "expiresAt": 0, "email": ""})
            self._pending_oauth = None
            self.save_config(cfg)
            return self.status()
        if "clientId" in updates and updates["clientId"] is not None:
            cfg["clientId"] = updates["clientId"].strip()
        if "clientSecret" in updates and updates["clientSecret"]:
            cfg["clientSecret"] = updates["clientSecret"].strip()
        if "accessToken" in updates and updates["accessToken"]:
            cfg["accessToken"] = updates["accessToken"].strip()
            cfg["expiresAt"] = int(time.time()) + 3500
            cfg["email"] = self._fetch_email(cfg["accessToken"])
        self.save_config(cfg)
        return self.status()

    def create_auth_url(self, host_port):
        cfg = self.load_config()
        client_id = self._effective_client_id(cfg)
        if not client_id:
            raise ValueError(
                "One-click Google Sign-In needs a Google Desktop Client ID configured once "
                "(or install Google Drive for Desktop for zero-auth folder sync)."
            )
        verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        state_tok = secrets.token_urlsafe(24)
        self._pending_oauth = {
            "state": state_tok,
            "verifier": verifier,
            "expires_at": time.time() + self.OAUTH_TTL_SECONDS,
        }
        redirect_uri = "http://{}/api/gdrive/callback".format(host_port)
        params = urllib.parse.urlencode({
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/drive.file",
            "access_type": "offline",
            "prompt": "consent",
            "state": state_tok,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + params, "redirectUri": redirect_uri, "state": state_tok}

    def exchange_code(self, code, state_param, host_port):
        pending = self._pending_oauth
        # Single-use: immediately consume pending state so replay is impossible
        self._pending_oauth = None
        if not pending or time.time() > pending["expires_at"]:
            raise ValueError("Google sign-in session expired. Please click Sign in with Google again.")
        if not state_param or not hmac.compare_digest(str(state_param), pending["state"]):
            raise ValueError("Invalid OAuth state parameter (CSRF check failed).")

        cfg = self.load_config()
        client_id = self._effective_client_id(cfg)
        redirect_uri = "http://{}/api/gdrive/callback".format(host_port)
        form = {
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": pending["verifier"],
        }
        if cfg.get("clientSecret"):
            form["client_secret"] = cfg["clientSecret"]

        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(form).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            tok = json.loads(r.read().decode("utf-8"))
        cfg["accessToken"] = tok.get("access_token", "")
        if tok.get("refresh_token"):
            cfg["refreshToken"] = tok["refresh_token"]
        cfg["expiresAt"] = int(time.time()) + int(tok.get("expires_in", 3600)) - 60
        cfg["email"] = self._fetch_email(cfg["accessToken"])
        self.save_config(cfg)
        return cfg

    def _fetch_email(self, token):
        if not token:
            return ""
        try:
            req = urllib.request.Request(
                "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress)",
                headers={"Authorization": "Bearer " + token},
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                return json.loads(r.read().decode("utf-8")).get("user", {}).get("emailAddress", "")
        except Exception:
            return ""

    def _valid_token(self):
        cfg = self.load_config()
        if cfg.get("accessToken") and time.time() < cfg.get("expiresAt", 0):
            return cfg["accessToken"], cfg
        client_id = self._effective_client_id(cfg)
        if cfg.get("refreshToken") and client_id:
            form = {
                "client_id": client_id,
                "refresh_token": cfg["refreshToken"],
                "grant_type": "refresh_token",
            }
            if cfg.get("clientSecret"):
                form["client_secret"] = cfg["clientSecret"]
            req = urllib.request.Request(
                "https://oauth2.googleapis.com/token",
                data=urllib.parse.urlencode(form).encode("utf-8"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                tok = json.loads(r.read().decode("utf-8"))
            cfg["accessToken"] = tok["access_token"]
            cfg["expiresAt"] = int(time.time()) + int(tok.get("expires_in", 3600)) - 60
            self.save_config(cfg)
            return cfg["accessToken"], cfg
        if cfg.get("accessToken"):
            return cfg["accessToken"], cfg
        raise ValueError("Google Drive is not connected yet. Click Sign in with Google in Save Location.")

    def _find_or_create_folder(self, token, name, parent_id=None):
        safe_name = escape_gdrive_query(name)
        q = "mimeType='application/vnd.google-apps.folder' and name='{}' and trashed=false".format(safe_name)
        if parent_id:
            q += " and '{}' in parents".format(escape_gdrive_query(parent_id))
        url = "https://www.googleapis.com/drive/v3/files?fields=files(id,name)&q=" + urllib.parse.quote(q)
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=15) as r:
            files = json.loads(r.read().decode("utf-8")).get("files", [])
        if files:
            return files[0]["id"]
        meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent_id:
            meta["parents"] = [parent_id]
        creq = urllib.request.Request(
            "https://www.googleapis.com/drive/v3/files?fields=id",
            data=json.dumps(meta).encode("utf-8"),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(creq, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))["id"]

    def _upsert_file(self, token, folder_id, filename, raw_bytes, mime_type):
        q = "name='{}' and '{}' in parents and trashed=false".format(
            escape_gdrive_query(filename), escape_gdrive_query(folder_id)
        )
        surl = "https://www.googleapis.com/drive/v3/files?fields=files(id)&q=" + urllib.parse.quote(q)
        sreq = urllib.request.Request(surl, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(sreq, timeout=15) as r:
            existing = json.loads(r.read().decode("utf-8")).get("files", [])

        # Cryptographically random boundary prevents multipart boundary injection
        boundary = "hontex_" + secrets.token_hex(16)
        if existing:
            fid = urllib.parse.quote(existing[0]["id"], safe="")
            meta = json.dumps({"name": filename}).encode("utf-8")
            url = "https://www.googleapis.com/upload/drive/v3/files/{}?uploadType=multipart&fields=id,webViewLink".format(fid)
            method = "PATCH"
        else:
            meta = json.dumps({"name": filename, "parents": [folder_id]}).encode("utf-8")
            url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,webViewLink"
            method = "POST"

        body = (
            ("--" + boundary + "\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n").encode("utf-8")
            + meta
            + ("\r\n--" + boundary + "\r\nContent-Type: " + mime_type + "\r\n\r\n").encode("utf-8")
            + raw_bytes
            + ("\r\n--" + boundary + "--\r\n").encode("utf-8")
        )
        ureq = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "multipart/related; boundary=" + boundary,
            },
            method=method,
        )
        with urllib.request.urlopen(ureq, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_connection(self):
        t0 = time.time()
        token, cfg = self._valid_token()
        req = urllib.request.Request(
            "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)",
            headers={"Authorization": "Bearer " + token},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            info = json.loads(r.read().decode("utf-8"))
        user = info.get("user") or {}
        email = user.get("emailAddress") or cfg.get("email") or ""
        if email and email != cfg.get("email"):
            cfg["email"] = email
            self.save_config(cfg)
        return {
            "ok": True,
            "email": email,
            "displayName": user.get("displayName", ""),
            "durationMs": int((time.time() - t0) * 1000),
        }

    def upload_project(self, pid, proj_name, project_root, scanned_files):
        token, cfg = self._valid_token()
        root_folder = self._find_or_create_folder(token, "HonTex")
        proj_folder = self._find_or_create_folder(token, proj_name, parent_id=root_folder)

        uploaded = []
        for rel, (_, size, fp) in scanned_files.items():
            if size > 25_000_000 or not is_safe_sync_file(fp, project_root):
                continue
            mime = mimetypes.guess_type(str(fp))[0] or ("application/x-tex" if fp.suffix.lower() == ".tex" else "application/octet-stream")
            fname = rel.replace("/", "_") if "/" in rel else rel
            self._upsert_file(token, proj_folder, fname, fp.read_bytes(), mime)
            uploaded.append(rel)

        cfg.setdefault("projectFolders", {})[pid] = proj_folder
        self.save_config(cfg)
        return {
            "ok": True,
            "filesUploaded": len(uploaded),
            "folderUrl": "https://drive.google.com/drive/folders/" + proj_folder,
            "timestamp": time.strftime("%H:%M:%S"),
        }


def mirror_project_files(project_root, target_dir, scanned_files):
    root_res = Path(project_root).resolve()
    dest = Path(target_dir).expanduser().resolve()
    if dest == root_res:
        raise ValueError("Mirror destination cannot be the same as the project folder.")
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for rel, (_, _, fp) in scanned_files.items():
        if not is_safe_sync_file(fp, root_res):
            continue
        out_fp = dest / rel
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(fp), str(out_fp))
        copied.append(rel)
    return {"ok": True, "destination": str(dest), "filesCopied": len(copied), "timestamp": time.strftime("%H:%M:%S")}
