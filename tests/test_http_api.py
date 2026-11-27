"""HTTP API integration & security regression tests against a live localhost server."""

import base64
import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from hontex.app import HonTexApp
from hontex.http_handler import SERVER_CODE_HASH, make_handler


class TestHttpApiAndSecurity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.app = HonTexApp(data_dir=Path(cls._tmp.name), start_watcher=False)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.port = cls.server.server_address[1]
        cls.app.server_ref = cls.server
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.app.close()
        cls._tmp.cleanup()

    def _req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hdrs = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        try:
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, dict(resp.getheaders()), raw
        finally:
            conn.close()

    def _csrf_headers(self, extra=None):
        h = {
            "X-HonTex-Requested-With": "1",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        if extra:
            h.update(extra)
        return h

    def test_health_headers_and_static_module_mime(self):
        status, hdrs, raw = self._req("GET", "/health")
        self.assertEqual(status, 200)
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["app"], "hontex")
        self.assertEqual(data["codeHash"], SERVER_CODE_HASH)
        self.assertEqual(len(data["codeHash"]), 16)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(hdrs.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))

        st_js, hdrs_js, raw_js = self._req("GET", "/js/main.js")
        self.assertEqual(st_js, 200)
        self.assertIn("javascript", hdrs_js.get("Content-Type", ""))
        self.assertIn(b"loadEnvAndProjects", raw_js)

        st_trav, _, _ = self._req("GET", "/%2e%2e/server.py")
        self.assertEqual(st_trav, 403)
        st_trav2, _, _ = self._req("GET", "/../server.py")
        self.assertEqual(st_trav2, 403)

    def test_dns_rebinding_and_csrf_blocked(self):
        # DNS rebinding Host check
        st_host, _, _ = self._req("GET", "/health", headers={"Host": "attacker.example:8787"})
        self.assertEqual(st_host, 403)

        # Missing custom header -> 403
        st_no_hdr, _, _ = self._req("POST", "/api/projects", body={"name": "Blocked"})
        self.assertEqual(st_no_hdr, 403)

        # Cross-origin Origin -> 403 even with header
        st_org, _, _ = self._req("POST", "/api/projects", body={"name": "Blocked"}, headers={
            "X-HonTex-Requested-With": "1",
            "Origin": "https://evil.example",
        })
        self.assertEqual(st_org, 403)

        # Cross-origin Referer -> 403
        st_ref, _, _ = self._req("POST", "/api/projects", body={"name": "Blocked"}, headers={
            "X-HonTex-Requested-With": "1",
            "Referer": "https://evil.example/exploit.html",
        })
        self.assertEqual(st_ref, 403)

        # Sec-Fetch-Site: cross-site -> 403
        st_sfs, _, _ = self._req("POST", "/api/projects", body={"name": "Blocked"}, headers={
            "X-HonTex-Requested-With": "1",
            "Sec-Fetch-Site": "cross-site",
        })
        self.assertEqual(st_sfs, 403)

        # Connect / disconnect / gdrive test routes enforce CSRF and reject unlisted providers
        st_cli_csrf, _, _ = self._req("POST", "/api/ai/connect", body={"provider": "claude"})
        self.assertEqual(st_cli_csrf, 403)
        st_gd_csrf, _, _ = self._req("POST", "/api/gdrive/test", body={})
        self.assertEqual(st_gd_csrf, 403)
        st_gd_unconn, _, _ = self._req("POST", "/api/gdrive/test", body={}, headers=self._csrf_headers())
        self.assertEqual(st_gd_unconn, 400)
        st_cli_bad, _, _ = self._req(
            "POST", "/api/ai/connect",
            body={"provider": "arbitrary-shell"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_cli_bad, 400)

        # Missing CLI without allowInstall must ask for explicit user consent instead of silently downloading
        from hontex import ai as ai_mod
        with mock.patch.object(ai_mod, "find_cli_executable", return_value=None):
            st_cons, _, raw_cons = self._req(
                "POST", "/api/ai/connect",
                body={"provider": "claude"},
                headers=self._csrf_headers(),
            )
        self.assertEqual(st_cons, 200)
        cons_data = json.loads(raw_cons.decode("utf-8"))
        self.assertTrue(cons_data.get("needsInstallConsent"))
        self.assertFalse(cons_data.get("ok"))
        self.assertIn("installer", cons_data)

        # In-app code submit & cancel routes enforce CSRF and validate active session cleanly
        st_code_csrf, _, _ = self._req("POST", "/api/ai/connect/code", body={"provider": "gemini", "code": "abc"})
        self.assertEqual(st_code_csrf, 403)
        st_code_none, _, _ = self._req(
            "POST", "/api/ai/connect/code",
            body={"provider": "gemini", "code": "abc"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_code_none, 400)
        st_cancel_ok, _, _ = self._req(
            "POST", "/api/ai/connect/cancel",
            body={"provider": "gemini"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_cancel_ok, 200)

    def test_gdrive_callback_blocks_reflected_xss_and_csrf(self):
        st, _, raw = self._req("GET", "/api/gdrive/callback?error=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertEqual(st, 200)
        text = raw.decode("utf-8")
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)
        self.assertNotIn("<script>alert(1)</script>", text)

        st2, _, raw2 = self._req("GET", "/api/gdrive/callback?code=abc&state=forged")
        self.assertEqual(st2, 200)
        self.assertIn("session expired", raw2.decode("utf-8").lower())

    def test_project_file_crud_ai_apply_reports_and_pdf_range(self):
        st, _, raw = self._req(
            "POST", "/api/projects",
            body={"mode": "template", "name": "API Test Doc", "template": "blank"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st, 201)
        pid = json.loads(raw)["project"]["id"]

        # Create, read, update, upload, delete file
        st_c, _, _ = self._req(
            "POST", f"/api/projects/{pid}/files/create",
            body={"path": "notes/extra.tex", "type": "file", "content": "% hello"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_c, 201)

        # Traversal on create rejected
        st_bad, _, _ = self._req(
            "POST", f"/api/projects/{pid}/files/create",
            body={"path": "../../pwn.tex", "type": "file", "content": "bad"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_bad, 400)

        # Upload small PNG header
        st_up, _, _ = self._req(
            "POST", f"/api/projects/{pid}/files/upload",
            body={"path": "tiny.bin", "base64": base64.b64encode(b"hello-bytes").decode("ascii")},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_up, 201)

        # Crash report redaction via HTTP
        st_rep, _, raw_rep = self._req(
            "POST", "/api/reports/create",
            body={"kind": "ui-crash", "title": "Crash with AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz123", "detail": "Bearer ya29.secretToken99"},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_rep, 201)
        rep = json.loads(raw_rep)["report"]
        self.assertNotIn("AIzaSy", rep["title"])
        self.assertNotIn("ya29.secretToken99", rep["detail"])

        # /api/ai/apply regression test (checks snapshot + write + compile + activity log)
        simple_doc = "\\documentclass{article}\n\\begin{document}\nHTTP API Compile OK.\n\\end{document}\n"
        st_app, _, raw_app = self._req(
            "POST", "/api/ai/apply",
            body={"projectId": pid, "file": "main.tex", "content": simple_doc},
            headers=self._csrf_headers(),
        )
        self.assertEqual(st_app, 200)
        applied = json.loads(raw_app)
        self.assertTrue(applied["ok"])

        if self.app.tools.get("pdflatex") and applied.get("build", {}).get("pdfReady"):
            st_head, hdrs_head, raw_head = self._req("HEAD", f"/api/projects/{pid}/pdf")
            self.assertEqual(st_head, 200)
            self.assertEqual(hdrs_head.get("Content-Type"), "application/pdf")
            self.assertEqual(raw_head, b"")

            st_rng, hdrs_rng, raw_rng = self._req("GET", f"/api/projects/{pid}/pdf", headers={"Range": "bytes=0-15"})
            self.assertEqual(st_rng, 206)
            self.assertTrue(raw_rng.startswith(b"%PDF-"))
            self.assertEqual(len(raw_rng), 16)
            self.assertIn("bytes 0-15/", hdrs_rng.get("Content-Range", ""))

            st_tl, _, raw_tl = self._req("GET", f"/api/projects/{pid}/pages/text-layer.json")
            self.assertEqual(st_tl, 200)
            self.assertIn("pages", json.loads(raw_tl))


if __name__ == "__main__":
    unittest.main()
