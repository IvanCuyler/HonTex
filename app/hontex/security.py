"""Centralized security primitives: path/symlink guards, SSRF/URL validation, CSRF, redaction, safe zip."""

import base64
import copy
import ctypes
import ctypes.wintypes
import hashlib
import ipaddress
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import urllib.parse
from pathlib import Path

from .config import (
    ALLOWED_TEX_ENGINES,
    GITHUB_REPO,
    MAX_UPDATE_ZIP_BYTES,
    SENSITIVE_SYNC_FILENAMES,
    TEXT_EXTENSIONS,
)

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}

MODEL_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$")
TEX_PKG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}$")

# Strict CSP: blocks inline scripts & untrusted remote hosts while allowing local UI & inline PDF object
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "object-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'self'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def hidden_subprocess_kwargs():
    """Return Windows subprocess kwargs that strictly suppress any console window flash."""
    if platform.system() != "Windows":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {"creationflags": 0x08000000, "startupinfo": si}  # CREATE_NO_WINDOW + SW_HIDE


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def slugify(text):
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (text or "").strip().lower()).strip("-")
    return slug[:64] or "project"


def is_relative_to(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_resolve(project_root, rel_path):
    """Resolve a relative project path strictly inside project_root, blocking traversal & device names."""
    root_resolved = Path(project_root).resolve()
    if not rel_path:
        return root_resolved
    if "\x00" in rel_path:
        raise ValueError("Invalid null byte in file path")
    normalized = rel_path.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[a-zA-Z]:", normalized):
        raise ValueError("Absolute file paths are not allowed inside a project")

    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    for seg in parts:
        if seg == "..":
            raise ValueError("Path traversal ('..') is not allowed")
        stem_upper = seg.split(".")[0].upper()
        if stem_upper in WINDOWS_RESERVED_NAMES:
            raise ValueError("Reserved filename is not allowed: {}".format(seg))

    candidate = root_resolved.joinpath(*parts)
    # Check intermediate symlinks don't escape root
    resolved = candidate.resolve()
    if not is_relative_to(resolved, root_resolved):
        raise ValueError("Path escapes project directory")
    return resolved


def is_safe_sync_file(path_obj, project_root):
    """Return True if a project file is safe to mirror or upload to Google Drive."""
    if path_obj.is_symlink():
        return False
    if not is_relative_to(path_obj, project_root):
        return False
    low = path_obj.name.lower()
    if low in SENSITIVE_SYNC_FILENAMES or low.startswith(".env.") or low.endswith((".key", ".pem", ".pfx")):
        return False
    return True


def is_text_file(path):
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return True
    try:
        sample = path.read_bytes()[:4096]
        if b"\x00" in sample:
            return False
        sample.decode("utf-8")
        return True
    except Exception:
        return False


def validate_tex_engine(engine):
    eng = (engine or "pdflatex").strip().lower()
    if eng not in ALLOWED_TEX_ENGINES:
        raise ValueError("Unsupported TeX engine '{}'. Allowed: {}".format(eng, ", ".join(ALLOWED_TEX_ENGINES)))
    return eng


def validate_tex_main_file(rel_file):
    if not rel_file or "\x00" in rel_file:
        raise ValueError("Invalid main TeX file")
    clean = rel_file.replace("\\", "/").strip()
    if clean.startswith("-") or clean.startswith("/"):
        raise ValueError("Main TeX filename cannot start with '-' or '/'")
    if ".." in clean.split("/"):
        raise ValueError("Invalid main TeX path")
    return clean


def validate_tex_package_name(pkg):
    clean = (pkg or "").strip()
    if not clean or clean.startswith("-") or not TEX_PKG_RE.match(clean):
        raise ValueError("Invalid TeX package name: {}".format(pkg))
    return clean


def validate_model_id(model_id):
    clean = (model_id or "").strip()
    if not clean:
        return ""
    if ".." in clean or "?" in clean or "#" in clean or not MODEL_ID_RE.match(clean):
        raise ValueError("Invalid model identifier: {}".format(clean[:60]))
    return clean


def _is_loopback_host(hostname):
    h = (hostname or "").strip().lower().strip("[]")
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _is_blocked_metadata_or_link_local(hostname):
    h = (hostname or "").strip().lower().strip("[]")
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_link_local or ip.is_multicast or ip.is_unspecified
    except ValueError:
        return h in ("metadata.google.internal", "metadata")


def validate_provider_base_url(provider, url):
    """Prevent SSRF & cleartext API-key leaks on user-configurable LLM base URLs."""
    clean = (url or "").strip().rstrip("/")
    if not clean:
        return ""
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Base URL must use https:// (or http://localhost for local models).")
    if not parsed.hostname:
        raise ValueError("Base URL is missing a hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Base URL must not embed credentials.")
    if _is_blocked_metadata_or_link_local(parsed.hostname):
        raise ValueError("Base URL points to a blocked network address.")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise ValueError(
            "Plain http:// is only allowed for localhost/127.0.0.1. Use https:// for remote {} endpoints.".format(provider)
        )
    if provider == "ollama" and not _is_loopback_host(parsed.hostname) and parsed.scheme != "https":
        raise ValueError("Remote Ollama servers must use https://.")
    return clean


def validate_update_download_url(url, repo=GITHUB_REPO):
    """Restrict in-app updater downloads strictly to official GitHub Release assets for this repo."""
    clean = (url or "").strip()
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Update URL must be HTTPS.")
    host = parsed.hostname.lower()
    allowed_prefix = "/{}/releases/download/".format(repo)
    if host == "github.com" and parsed.path.startswith(allowed_prefix) and ".." not in parsed.path.split("/"):
        return clean
    raise ValueError("Refused untrusted update download host or path: {}".format(host))


def safe_extract_zip(zf, dest_dir, max_bytes=MAX_UPDATE_ZIP_BYTES):
    """Extract a ZipFile safely, preventing Zip Slip path traversal, symlinks, and zip bombs."""
    dest_root = Path(dest_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    total_written = 0

    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        # Block symlinks inside zip archives (Unix mode 0o120000)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise ValueError("Refused symlink entry in archive: {}".format(name))
        target = safe_resolve(dest_root, name)
        target.parent.mkdir(parents=True, exist_ok=True)

        with zf.open(info, "r") as src, open(str(target), "wb") as dst:
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise ValueError("Archive exceeds maximum safe uncompressed size ({} MB)".format(max_bytes // 1048576))
                dst.write(chunk)


def escape_gdrive_query(value):
    """Escape backslashes and single quotes for Google Drive v3 query strings."""
    return str(value or "").replace("\\", "\\\\").replace("'", "\\'")


DPAPI_PREFIX = "dpapi:"
_SECRET_TOP_KEYS = ("clientSecret", "accessToken", "refreshToken")


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def protect_secret(value):
    """Encrypt a secret string for the current Windows user via DPAPI (no-op on POSIX, which uses 0600 files)."""
    s = str(value or "")
    if not s or s.startswith(DPAPI_PREFIX) or platform.system() != "Windows":
        return s
    try:
        raw = s.encode("utf-8")
        in_buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), in_buf)
        blob_out = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if not crypt32.CryptProtectData(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
            return s
        try:
            enc = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return s


def unprotect_secret(value):
    """Decrypt a DPAPI-protected secret string (passes through legacy plaintext values cleanly)."""
    s = str(value or "")
    if not s.startswith(DPAPI_PREFIX):
        return s
    if platform.system() != "Windows":
        return ""
    try:
        enc = base64.b64decode(s[len(DPAPI_PREFIX):])
        in_buf = ctypes.create_string_buffer(enc, len(enc))
        blob_in = _DATA_BLOB(len(enc), in_buf)
        blob_out = _DATA_BLOB()
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
            return ""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return ""


def _protect_secret_obj(obj):
    """Return a copy of obj with known secret fields encrypted via Windows DPAPI."""
    if not isinstance(obj, dict) or platform.system() != "Windows":
        return obj
    out = copy.deepcopy(obj)
    for k in _SECRET_TOP_KEYS:
        if isinstance(out.get(k), str) and out[k]:
            out[k] = protect_secret(out[k])
    if isinstance(out.get("keys"), dict):
        for pk, pv in list(out["keys"].items()):
            if isinstance(pv, str) and pv:
                out["keys"][pk] = protect_secret(pv)
    return out


def write_secret_json(path, obj):
    """Atomically write secret JSON config (DPAPI-encrypted fields on Windows, 0600 owner-only on POSIX)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    raw = json.dumps(_protect_secret_obj(obj), indent=2).encode("utf-8")
    if platform.system() != "Windows":
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        try:
            os.chmod(str(tmp), 0o600)
        except OSError:
            pass
    else:
        tmp.write_bytes(raw)
    shutil.move(str(tmp), str(p))


def sanitize_diagnostic_text(text, max_len=6000):
    """Scrub API keys, OAuth tokens, query keys, and home paths before saving or reporting logs."""
    s = str(text or "")
    s = re.sub(
        r"(AIza[0-9A-Za-z\-_]{20,}|sk-[a-zA-Z0-9\-_]{16,}|GOCSPX-[0-9A-Za-z\-_]{12,}|ya29\.[0-9A-Za-z\-_.]+)",
        "[REDACTED_KEY]",
        s,
    )
    s = re.sub(r"([?&](?:key|access_token|refresh_token|client_secret)=)[^&\s\"']+", r"\1[REDACTED]", s, flags=re.I)
    s = re.sub(r"(Bearer\s+)[0-9A-Za-z\-_.]+", r"\1[REDACTED]", s, flags=re.I)
    home_str = str(Path.home())
    if home_str:
        s = s.replace(home_str, "~").replace(home_str.replace("\\", "/"), "~")
    return s[:max_len]


def is_valid_local_host_header(host_header):
    """Block DNS rebinding by allowing only loopback Host headers."""
    raw = (host_header or "").strip().lower()
    if not raw:
        return True
    if raw.startswith("[::1]"):
        return True
    host = raw.split(":")[0]
    return host in LOCAL_HOSTS


def is_valid_local_origin(origin_or_referer):
    """Verify Origin/Referer matches localhost/127.0.0.1 to prevent cross-site CSRF attacks."""
    val = (origin_or_referer or "").strip()
    if not val:
        return True
    parsed = urllib.parse.urlparse(val)
    if parsed.scheme not in ("http", "https"):
        return False
    return _is_loopback_host(parsed.hostname)


def apply_security_headers(handler, allow_inline_pdf=False):
    """Attach baseline browser security headers to HTTP responses."""
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("X-Frame-Options", "SAMEORIGIN")
    if not allow_inline_pdf:
        handler.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
