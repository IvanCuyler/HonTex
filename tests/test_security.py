"""Security unit tests: path traversal, SSRF, TeX flag injection, Zip Slip, OAuth CSRF & redaction."""

import io
import os
import stat
import sys
import tempfile
import time
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from hontex.gdrive import GoogleDriveConnector
from hontex.maintenance import MaintenanceService
from hontex.security import (
    escape_gdrive_query,
    is_safe_sync_file,
    is_valid_local_host_header,
    is_valid_local_origin,
    safe_extract_zip,
    safe_resolve,
    sanitize_diagnostic_text,
    validate_model_id,
    validate_provider_base_url,
    validate_tex_engine,
    validate_tex_main_file,
    validate_tex_package_name,
    validate_update_download_url,
)
from hontex.tex import build_tex_command


class TestPathAndSyncSecurity(unittest.TestCase):
    def test_safe_resolve_allows_nested_relative_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            resolved = safe_resolve(root, "chapters/intro.tex")
            self.assertEqual(resolved, (root / "chapters" / "intro.tex").resolve())

    def test_safe_resolve_blocks_traversal_absolute_null_and_reserved_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_paths = [
                "../outside.tex",
                "chapters/../../outside.tex",
                r"chapters\..\..\outside.tex",
                "/etc/passwd",
                r"C:\Windows\win.ini",
                "main.tex\x00.png",
                "CON",
                "NUL.tex",
                "sub/COM1.txt",
            ]
            for bad in bad_paths:
                with self.subTest(path=bad):
                    with self.assertRaises(ValueError):
                        safe_resolve(root, bad)

    def test_is_safe_sync_file_blocks_secrets_and_outside_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            root.mkdir()
            outside = Path(td) / "secret.tex"
            outside.write_text("secret", encoding="utf-8")

            good = root / "main.tex"
            good.write_text("\\documentclass{article}", encoding="utf-8")
            self.assertTrue(is_safe_sync_file(good, root))
            self.assertFalse(is_safe_sync_file(outside, root))

            for bad_name in (".env", ".env.local", "private.key", "cert.pem", "local_ai_config.json", "local_gdrive_config.json"):
                fp = root / bad_name
                fp.write_text("dummy", encoding="utf-8")
                self.assertFalse(is_safe_sync_file(fp, root), f"Should block {bad_name}")


class TestUrlModelAndTexSecurity(unittest.TestCase):
    def test_validate_provider_base_url_blocks_ssrf_and_cleartext(self):
        bad_urls = [
            ("openai", "file:///etc/passwd"),
            ("openai", "javascript:alert(1)"),
            ("openai", "http://169.254.169.254/latest/meta-data/"),
            ("openai", "https://169.254.169.254/latest/meta-data/"),
            ("openai", "https://metadata.google.internal/computeMetadata/v1"),
            ("openai", "http://api.openai.com/v1"),  # cleartext remote key leak
            ("openai", "https://user:secret@api.openai.com/v1"),
            ("ollama", "http://10.0.0.5:11434"),  # non-loopback plain HTTP
        ]
        for prov, url in bad_urls:
            with self.subTest(provider=prov, url=url):
                with self.assertRaises(ValueError):
                    validate_provider_base_url(prov, url)

        self.assertEqual(validate_provider_base_url("openai", "https://api.openai.com/v1/"), "https://api.openai.com/v1")
        self.assertEqual(validate_provider_base_url("ollama", "http://127.0.0.1:11434/"), "http://127.0.0.1:11434")
        self.assertEqual(validate_provider_base_url("openai", "http://localhost:1234/v1"), "http://localhost:1234/v1")

    def test_validate_model_id(self):
        self.assertEqual(validate_model_id("gemini-3.8-flash"), "gemini-3.8-flash")
        self.assertEqual(validate_model_id("qwen2.5-coder:7b"), "qwen2.5-coder:7b")
        for bad in ("../evil", "gemini?key=1", "model#frag", "model;rm -rf /", "-leading"):
            with self.subTest(model=bad):
                with self.assertRaises(ValueError):
                    validate_model_id(bad)

    def test_tex_engine_main_file_and_package_validation(self):
        self.assertEqual(validate_tex_engine("pdflatex"), "pdflatex")
        self.assertEqual(validate_tex_engine("XeLaTeX"), "xelatex")
        with self.assertRaises(ValueError):
            validate_tex_engine("bash")

        with self.assertRaises(ValueError):
            validate_tex_main_file("-shell-escape")
        with self.assertRaises(ValueError):
            validate_tex_main_file("../escape.tex")

        self.assertEqual(validate_tex_package_name("titlesec"), "titlesec")
        with self.assertRaises(ValueError):
            validate_tex_package_name("--repository=http://evil.com")

        cmd = build_tex_command("/usr/bin/pdflatex", Path("/tmp/build"), "main.tex")
        self.assertIn("-no-shell-escape", cmd)
        self.assertEqual(cmd[-2:], ["--", "main.tex"])


class TestUpdaterAndZipSecurity(unittest.TestCase):
    def test_validate_update_download_url(self):
        ok = "https://github.com/IvanCuyler/HonTex/releases/download/v1.0.1/hontex-app-v1.0.1.zip"
        self.assertEqual(validate_update_download_url(ok), ok)
        for bad in (
            "http://github.com/IvanCuyler/HonTex/releases/download/v1.0.1/app.zip",
            "https://evil.example/hontex-app.zip",
            "https://github.com/OtherUser/HonTex/releases/download/v1.0.1/app.zip",
            "https://github.com/IvanCuyler/HonTex/releases/download/v1/../../../evil.zip",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    validate_update_download_url(bad)

    def test_safe_extract_zip_blocks_zip_slip_symlinks_and_zip_bombs(self):
        # 1. Zip Slip traversal
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../evil.py", "print('pwned')")
        buf.seek(0)
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(buf, "r") as zf:
            with self.assertRaises(ValueError):
                safe_extract_zip(zf, Path(td))

        # 2. Symlink entry inside zip
        buf_sym = io.BytesIO()
        with zipfile.ZipFile(buf_sym, "w") as zf:
            zi = zipfile.ZipInfo("app/link.py")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
        buf_sym.seek(0)
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(buf_sym, "r") as zf:
            with self.assertRaises(ValueError):
                safe_extract_zip(zf, Path(td))

        # 3. Uncompressed size cap (zip bomb protection)
        buf_big = io.BytesIO()
        with zipfile.ZipFile(buf_big, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("app/big.txt", "A" * 4096)
        buf_big.seek(0)
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(buf_big, "r") as zf:
            with self.assertRaises(ValueError):
                safe_extract_zip(zf, Path(td), max_bytes=1024)

        # 4. Valid zip extracts cleanly
        buf_ok = io.BytesIO()
        with zipfile.ZipFile(buf_ok, "w") as zf:
            zf.writestr("app/hello.txt", "clean")
        buf_ok.seek(0)
        with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(buf_ok, "r") as zf:
            safe_extract_zip(zf, Path(td), max_bytes=1024)
            self.assertEqual((Path(td) / "app" / "hello.txt").read_text(encoding="utf-8"), "clean")

    def test_apply_update_rejects_spoofed_client_url(self):
        with tempfile.TemporaryDirectory() as td:
            svc = MaintenanceService(
                paths={"crashes": Path(td) / "crashes", "tinytex": Path(td) / "tinytex"},
                get_tools_fn=lambda: {},
                refresh_tools_fn=lambda: ({}, []),
                broadcast_fn=lambda _: None,
                get_server_fn=lambda: None,
            )
            fake_manifest = {
                "downloadUrl": "https://github.com/IvanCuyler/HonTex/releases/download/v1.0.1/hontex-app-v1.0.1.zip",
                "sha256": "abc123",
            }
            with mock.patch.object(svc, "check_for_updates", return_value=fake_manifest):
                with self.assertRaises(ValueError) as ctx:
                    svc.apply_update(download_url="https://evil.example/backdoor.zip")
                self.assertIn("mismatch", str(ctx.exception).lower())

                # Missing or malformed SHA-256 must also be refused even for a valid URL
                with self.assertRaises(ValueError) as ctx2:
                    svc.apply_update(download_url=fake_manifest["downloadUrl"])
                self.assertIn("sha-256", str(ctx2.exception).lower())

    def test_dpapi_secret_protection_and_auth_url_host_allowlist(self):
        import json
        import platform
        from hontex.pty_auth import extract_auth_url
        from hontex.security import DPAPI_PREFIX, protect_secret, unprotect_secret, write_secret_json

        # Strict OAuth hostname allowlist rejects spoofed domains containing "oauth" or "login"
        self.assertEqual(extract_auth_url("Open https://evil.example/oauth/login?next=claude.ai"), "")
        self.assertEqual(
            extract_auth_url("Please visit https://accounts.google.com/o/oauth2/auth?client_id=123"),
            "https://accounts.google.com/o/oauth2/auth?client_id=123",
        )
        self.assertEqual(
            extract_auth_url("Sign in: https://auth.openai.com/authorize?scope=openid"),
            "https://auth.openai.com/authorize?scope=openid",
        )

        # DPAPI round-trip & legacy plaintext compatibility
        self.assertEqual(unprotect_secret("sk-legacy-plaintext"), "sk-legacy-plaintext")
        protected = protect_secret("sk-super-secret-12345")
        if platform.system() == "Windows":
            self.assertTrue(protected.startswith(DPAPI_PREFIX))
            self.assertNotIn("sk-super-secret-12345", protected)
        self.assertEqual(unprotect_secret(protected), "sk-super-secret-12345")

        with tempfile.TemporaryDirectory() as td:
            cfg_file = Path(td) / "ai_config.json"
            write_secret_json(cfg_file, {"keys": {"chatgpt": "sk-test-key-999"}, "accessToken": "ya29.tok"})
            raw_disk = json.loads(cfg_file.read_text(encoding="utf-8"))
            if platform.system() == "Windows":
                self.assertTrue(raw_disk["keys"]["chatgpt"].startswith(DPAPI_PREFIX))
                self.assertTrue(raw_disk["accessToken"].startswith(DPAPI_PREFIX))
            self.assertEqual(unprotect_secret(raw_disk["keys"]["chatgpt"]), "sk-test-key-999")
            self.assertEqual(unprotect_secret(raw_disk["accessToken"]), "ya29.tok")


class TestGDriveAndHeaderSecurity(unittest.TestCase):
    def test_escape_gdrive_query(self):
        self.assertEqual(escape_gdrive_query(r"O'Brien\CV's"), r"O\'Brien\\CV\'s")

    def test_gdrive_oauth_pkce_and_single_use_csrf_state(self):
        with tempfile.TemporaryDirectory() as td:
            conn = GoogleDriveConnector(Path(td) / "gdrive.json")
            conn.update_config({"clientId": "12345.apps.googleusercontent.com"})
            auth = conn.create_auth_url("127.0.0.1:8787")
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth["url"]).query)
            self.assertEqual(qs["code_challenge_method"], ["S256"])
            self.assertTrue(len(qs["code_challenge"][0]) >= 40)
            self.assertEqual(qs["state"][0], auth["state"])

            # Wrong state must fail and consume the pending session
            with self.assertRaises(ValueError) as ctx:
                conn.exchange_code("fake-code", "tampered-state", "127.0.0.1:8787")
            self.assertIn("CSRF", str(ctx.exception))

            # Replay with the previously valid state must now also fail (single-use)
            with self.assertRaises(ValueError) as ctx2:
                conn.exchange_code("fake-code", auth["state"], "127.0.0.1:8787")
            self.assertIn("expired", str(ctx2.exception).lower())

            # Expired state fails even if token matches
            auth2 = conn.create_auth_url("127.0.0.1:8787")
            conn._pending_oauth["expires_at"] = time.time() - 5
            with self.assertRaises(ValueError):
                conn.exchange_code("fake-code", auth2["state"], "127.0.0.1:8787")

    def test_sanitize_diagnostic_text_scrubs_secrets_and_home(self):
        home = str(Path.home())
        dirty = (
            f"Error at {home}\\secret.tex calling https://api.example?key=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123 "
            "Authorization: Bearer ya29.a0AfH6SMFakeToken12345 "
            "openai=sk-proj-abcdef1234567890abcd gcs=GOCSPX-secret123456789"
        )
        clean = sanitize_diagnostic_text(dirty)
        self.assertNotIn("AIzaSy", clean)
        self.assertNotIn("ya29.", clean)
        self.assertNotIn("sk-proj-", clean)
        self.assertNotIn("GOCSPX-", clean)
        self.assertNotIn(home, clean)
        self.assertIn("[REDACTED", clean)

    def test_host_and_origin_validation(self):
        self.assertTrue(is_valid_local_host_header("127.0.0.1:8787"))
        self.assertTrue(is_valid_local_host_header("localhost:8787"))
        self.assertTrue(is_valid_local_host_header("[::1]:8787"))
        self.assertFalse(is_valid_local_host_header("evil.example:8787"))
        self.assertFalse(is_valid_local_host_header("127.0.0.1.evil.com:8787"))

        self.assertTrue(is_valid_local_origin("http://127.0.0.1:8787"))
        self.assertTrue(is_valid_local_origin("http://localhost:8787/page"))
        self.assertFalse(is_valid_local_origin("https://evil.example"))
        self.assertFalse(is_valid_local_origin("file:///C:/evil.html"))


if __name__ == "__main__":
    unittest.main()
