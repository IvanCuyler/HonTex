"""Regression tests for LaTeX log parsing, subscription CLI streaming, smart context, fail-fast APIs & HonTexApp."""

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from hontex import ai as ai_mod
from hontex.app import HonTexApp
from hontex.tex import parse_latex_log


class _MockHTTPResponse:
    def __init__(self, body_bytes):
        self._buf = io.BytesIO(body_bytes)

    def read(self):
        return self._buf.read()

    def __iter__(self):
        return iter(self._buf.getvalue().splitlines(keepends=True))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _MockPopen:
    def __init__(self, stdout_lines, stderr_text="", returncode=0):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("\n".join(stdout_lines) + ("\n" if stdout_lines else ""))
        self.stderr = io.StringIO(stderr_text)
        self._rc = returncode
        self.killed = False

    def wait(self, timeout=None):
        return self._rc

    def kill(self):
        self.killed = True


class TestLatexLogAndPatching(unittest.TestCase):
    def test_parse_latex_log_extracts_errors_warnings_missing_and_pages(self):
        log = (
            "./main.tex:14: Undefined control sequence.\n"
            "l.14 \\badcmd\n"
            "! LaTeX Error: File `titlesec.sty' not found.\n"
            "l.3 \\usepackage{titlesec}\n"
            "Overfull \\hbox (12.4pt too wide) in paragraph at lines 22--24\n"
            "LaTeX Warning: Reference `fig:missing' on page 1 undefined on input line 30.\n"
            "Output written on main.pdf (2 pages, 18421 bytes).\n"
        )
        parsed = parse_latex_log(log, default_file="main.tex")
        self.assertEqual(parsed["pageCount"], 2)
        self.assertEqual(len(parsed["errors"]), 2)
        self.assertEqual(parsed["errors"][0]["line"], 14)
        self.assertEqual(parsed["missingFiles"][0]["file"], "titlesec.sty")
        self.assertEqual(parsed["missingFiles"][0]["suggestedPackage"], "titlesec")
        self.assertEqual(len(parsed["warnings"]), 2)

    def test_apply_latex_proposal_surgical_patch_and_crlf(self):
        src = "\\section{Summary}  \r\nOld line one.\r\nKeep me.\r\nOld line two.\r\n"
        reply = (
            "Tightened both lines.\n"
            "```latex-patch\n"
            "<<<<<<< SEARCH\n"
            "\\section{Summary}\n"
            "Old line one.\n"
            "=======\n"
            "\\section{Profile}\n"
            "Sharp line one.\n"
            ">>>>>>> REPLACE\n"
            "<<<<<<< SEARCH\n"
            "Old line two.\n"
            "=======\n"
            "Sharp line two.\n"
            ">>>>>>> REPLACE\n"
            "```\n"
        )
        updated, diff, clean = ai_mod.apply_latex_proposal(src, reply)
        self.assertIsNotNone(updated)
        self.assertIn("\\section{Profile}", updated)
        self.assertIn("Sharp line two.", updated)
        self.assertIn("\r\n", updated)
        self.assertIn("-Old line two.", diff)
        self.assertIn("+Sharp line two.", diff)
        self.assertEqual(clean, "Tightened both lines.")

    def test_apply_latex_proposal_full_replace_and_prose_only(self):
        src = "\\section{A}\n"
        updated, diff, clean = ai_mod.apply_latex_proposal(src, "Just answering your question.")
        self.assertIsNone(updated)
        self.assertEqual(diff, "")
        self.assertEqual(clean, "Just answering your question.")

        updated2, diff2, clean2 = ai_mod.apply_latex_proposal(src, "Rewrote.\n```latex-replace\n\\section{B}\n```")
        self.assertEqual(updated2, "\\section{B}\n")
        self.assertIn("+\\section{B}", diff2)
        self.assertEqual(clean2, "Rewrote.")


class TestSubscriptionClisAndSmartContext(unittest.TestCase):
    def test_smart_context_windows_large_files_and_compacts_history(self):
        lines = [f"% Line {i} filler text for a long thesis chapter." for i in range(1, 160)]
        lines[79] = "TARGET_SENTENCE_TO_POLISH"
        big_doc = "\n".join(lines)

        old_hist = [
            {"role": "user", "content": "turn 1"},
            {"role": "assistant", "content": "Updated.\n```latex-replace\n" + ("X" * 2000) + "\n```"},
        ]
        msgs = ai_mod.build_ai_messages(
            "main.tex", big_doc, "Polish wording of this line",
            selection="TARGET_SENTENCE_TO_POLISH",
            errors=[{"line": 80, "message": "Overfull hbox"}],
            history=old_hist,
        )
        # Old giant fenced dump stripped from history
        self.assertIn("[previous LaTeX edit omitted]", msgs[1]["content"])
        # Final user turn uses focused excerpt instead of all 160 lines
        last_msg = msgs[-1]["content"]
        self.assertIn("Relevant file excerpt", last_msg)
        self.assertIn("TARGET_SENTENCE_TO_POLISH", last_msg)
        self.assertNotIn("Line 1 filler", last_msg)
        self.assertNotIn("Line 158 filler", last_msg)

        # Whole-document requests still send full content
        msgs_full = ai_mod.build_ai_messages(
            "main.tex", big_doc, "Tighten this to fit on 1 page",
            selection="TARGET_SENTENCE_TO_POLISH",
        )
        self.assertIn("Current LaTeX content:", msgs_full[-1]["content"])
        self.assertIn("Line 1 filler", msgs_full[-1]["content"])

    def test_cli_stream_parsers_across_all_three_vendors(self):
        # 1. Google Gemini (agy.exe real stream-json schema)
        st_g = {"streamed": False, "last_full": "", "model": ""}
        g0 = ai_mod.parse_cli_stream_line("gemini", json.dumps({"event": "init", "conversation_id": "abc"}), st_g)
        g1 = ai_mod.parse_cli_stream_line("gemini", json.dumps({
            "event": "step_update",
            "step_update": {"step_type": "agent_response", "state": "ACTIVE", "text_delta": "Hi "},
        }), st_g)
        g2 = ai_mod.parse_cli_stream_line("gemini", json.dumps({
            "event": "step_update",
            "step_update": {"step_type": "agent_response", "state": "ACTIVE", "text_delta": "Gemini!"},
        }), st_g)
        g3 = ai_mod.parse_cli_stream_line("gemini", json.dumps({
            "event": "result",
            "result": {"status": "SUCCESS", "response": "Hi Gemini!"},
        }), st_g)
        self.assertEqual((g0, g1, g2, g3), ("", "Hi ", "Gemini!", ""))

        # 2. Claude Code stream-json
        st_c = {"streamed": False, "last_full": "", "model": ""}
        c1 = ai_mod.parse_cli_stream_line("claude", json.dumps({
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hello "}},
        }), st_c)
        c2 = ai_mod.parse_cli_stream_line("claude", json.dumps({
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude!"}},
        }), st_c)
        c3 = ai_mod.parse_cli_stream_line("claude", json.dumps({
            "type": "assistant", "message": {"model": "claude-sonnet-4", "content": [{"type": "text", "text": "Hello Claude!"}]},
        }), st_c)
        self.assertEqual((c1, c2, c3), ("Hello ", "Claude!", ""))
        self.assertEqual(st_c["model"], "claude-sonnet-4")

        # 3. OpenAI Codex exec --json (incremental item.updated -> item.completed)
        st_o = {"streamed": False, "last_full": "", "model": ""}
        o1 = ai_mod.parse_cli_stream_line("chatgpt", json.dumps({"type": "item.updated", "item": {"type": "agent_message", "text": "Fixed "}}), st_o)
        o2 = ai_mod.parse_cli_stream_line("chatgpt", json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Fixed table."}}), st_o)
        self.assertEqual((o1, o2), ("Fixed ", "table."))

    def test_stream_cli_provider_handles_agy_and_auth_errors(self):
        fake_proc = _MockPopen([
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Updated "}}),
            json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "CV."}}),
            json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Updated CV."}}),
        ], returncode=0)
        deltas = []
        meta = {}
        with mock.patch.object(ai_mod, "find_cli_executable", return_value=r"C:\Users\me\AppData\Local\agy\bin\agy.exe"), \
             mock.patch("subprocess.Popen", return_value=fake_proc):
            out = ai_mod.stream_cli_provider(
                "gemini", "", [{"role": "user", "content": "Tighten spacing"}],
                "System rules", on_delta=lambda t: deltas.append(t), meta_out=meta,
            )
        self.assertEqual(deltas, ["Updated ", "CV."])
        self.assertEqual(out, "Updated CV.")
        self.assertEqual(meta["authMode"], "subscription")

        # Auth failure triggers auth_required=True cleanly
        auth_proc = _MockPopen([], stderr_text="Error: Not logged in. Please sign in first.", returncode=1)
        with mock.patch.object(ai_mod, "find_cli_executable", return_value="/usr/local/bin/claude"), \
             mock.patch("subprocess.Popen", return_value=auth_proc):
            with self.assertRaises(ai_mod.AIProviderError) as ctx:
                ai_mod.stream_cli_provider("claude", "", [{"role": "user", "content": "hi"}], "sys", on_delta=None)
            self.assertTrue(ctx.exception.auth_required)
            self.assertEqual(ctx.exception.kind, "auth")

    def test_cli_install_and_login_reject_untrusted_provider(self):
        with self.assertRaises(ValueError):
            ai_mod.install_ai_cli("bash; rm -rf /")
        with self.assertRaises(ValueError):
            ai_mod.launch_cli_login("evil-provider")

    def test_connect_and_disconnect_account_flow(self):
        class _FakePty:
            def __init__(self, cmd, env=None, cols=1000, rows=40):
                self.cmd = cmd
                self.closed = False
                self._exited = False
                self._chunks = [b"Opening browser... https://claude.ai/oauth/authorize?code=1\nLogged in\n"]

            def read_available(self, timeout=0.05):
                if self._chunks:
                    return self._chunks.pop(0)
                self._exited = True
                return b""

            def write(self, data):
                return True

            def poll(self):
                return 0 if self._exited else None

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "ai.json"
            stages = []
            fake_done = mock.Mock(returncode=0, stdout="Logged out")
            with mock.patch.object(ai_mod, "find_cli_executable", return_value="/usr/local/bin/claude"), \
                 mock.patch.object(ai_mod.pty_auth_mod, "HiddenPtyProcess", _FakePty), \
                 mock.patch("webbrowser.open"):
                res = ai_mod.connect_account_flow("claude", cfg_p, on_progress=lambda s: stages.append(s))
            self.assertTrue(res["connected"])
            self.assertTrue(stages[-1]["connected"])
            loaded = ai_mod.load_ai_config(cfg_p)
            self.assertTrue(loaded["connectedAccounts"]["claude"])

            with mock.patch.object(ai_mod, "find_cli_executable", return_value="/usr/local/bin/claude"), \
                 mock.patch("subprocess.run", return_value=fake_done):
                ai_mod.disconnect_account("claude", cfg_p)
            self.assertFalse(ai_mod.load_ai_config(cfg_p)["connectedAccounts"]["claude"])

            # Verify zero CLI jargon in user-facing connect card copy
            for p, spec in ai_mod.CLI_SPECS.items():
                self.assertNotIn("cli", spec["buttonLabel"].lower())
                self.assertNotIn("cli", spec["headline"].lower())
                self.assertNotIn("cli", spec["description"].lower())

    def test_first_time_install_streams_progress_and_in_app_code_auth(self):
        class _FakeInstallProc:
            def __init__(self, chunks):
                self._buf = io.BytesIO(b"".join(chunks))
                self.stdout = self._buf
                self._done = False

            def poll(self):
                if self._buf.tell() >= len(self._buf.getvalue()):
                    self._done = True
                    return 0
                return None

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self._done = True

        # 1. install_ai_cli parses % transfer + extract + finish milestones cleanly
        events = []
        fake_inst = _FakeInstallProc([
            b"Downloading archive...\n",
            b"### 50%\r### 100%\n",
            b"Extracting files...\n",
            b"Installation complete!\n",
        ])
        with mock.patch("subprocess.Popen", return_value=fake_inst), \
             mock.patch.object(ai_mod, "find_cli_executable", return_value="/usr/local/bin/agy"):
            res = ai_mod.install_ai_cli("gemini", on_progress=events.append)
        self.assertTrue(res["installed"])
        pcts = [e["percent"] for e in events]
        self.assertTrue(len(pcts) >= 3)
        self.assertEqual(pcts, sorted(pcts))
        self.assertGreaterEqual(pcts[-1], 80)
        self.assertTrue(all(e["downloading"] for e in events))

        # 2. connect_account_flow refuses silent install without consent, then runs 100% in-app PTY OAuth code flow
        class _FakeAgyOAuthPty:
            def __init__(self, cmd, env=None, cols=1000, rows=40):
                self.cmd = cmd
                self.env = env or {}
                self.written = []
                self.closed = False
                self._stage = 0
                self._q = [b"Welcome to the Antigravity CLI.\nSelect login method:\n > 1. Google OAuth\n"]

            def read_available(self, timeout=0.05):
                if self._q:
                    return self._q.pop(0)
                return b""

            def write(self, data):
                txt = data.decode("utf-8") if isinstance(data, bytes) else data
                self.written.append(txt)
                if self._stage == 0 and txt == "\r":
                    self._stage = 1
                    self._q.append(
                        b"Open the URL below in your browser:\n"
                        b"https://accounts.google.com/o/oauth2/auth?client_id=test&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback\n"
                        b"After authenticating, copy the code displayed in the browser and paste it below:\n"
                        b"authorization code...\n"
                    )
                elif self._stage == 1 and "GOOD_CODE_999" in txt:
                    self._stage = 2
                    self._q.append(b"Signing in...\nWelcome to Antigravity CLI!\nChoose your color scheme:\n")
                return True

            def poll(self):
                return None

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "ai.json"
            with mock.patch.object(ai_mod, "find_cli_executable", return_value=None), \
                 mock.patch.object(ai_mod, "install_ai_cli") as blocked_inst:
                with self.assertRaises(ai_mod.AIProviderError) as ctx:
                    ai_mod.connect_account_flow("gemini", cfg_p, allow_install=False)
                self.assertEqual(ctx.exception.kind, "install_consent_required")
                blocked_inst.assert_not_called()

            flow_events = []
            sess_holder = {}
            opened_urls = []

            def _on_prog(ev):
                flow_events.append(ev)
                if ev.get("awaitingCode") and "submitted" not in sess_holder:
                    sess_holder["submitted"] = True
                    sess_holder["sess"].submit_code("GOOD_CODE_999")

            with mock.patch.object(ai_mod, "find_cli_executable", side_effect=[None, "/usr/local/bin/agy"]), \
                 mock.patch.object(ai_mod, "install_ai_cli", return_value={"ok": True, "installed": True, "cliPath": "/usr/local/bin/agy"}), \
                 mock.patch.object(ai_mod, "has_local_account_credentials", return_value=False), \
                 mock.patch.object(ai_mod, "get_account_identity", return_value={"email": "", "name": "", "plan": "", "method": ""}), \
                 mock.patch.object(ai_mod.pty_auth_mod, "HiddenPtyProcess", _FakeAgyOAuthPty), \
                 mock.patch("webbrowser.open", side_effect=opened_urls.append), \
                 mock.patch("subprocess.run") as sub_run_mock:
                out = ai_mod.connect_account_flow(
                    "gemini", cfg_p,
                    on_progress=_on_prog,
                    allow_install=True,
                    on_session_created=lambda s: sess_holder.__setitem__("sess", s),
                )
            self.assertTrue(out["connected"])
            sub_run_mock.assert_not_called()  # Skipped redundant auth probe AND never opened PowerShell/Terminal!
            self.assertTrue(opened_urls and opened_urls[0].startswith("https://accounts.google.com/o/oauth2/auth"))
            self.assertTrue(any(e.get("awaitingCode") for e in flow_events))
            self.assertEqual(flow_events[-1]["percent"], 100)


class TestApiFailFastAndConfigMigration(unittest.TestCase):
    def test_gemini_429_fails_fast_without_multi_model_retry_storm(self):
        call_count = {"n": 0}

        def fake_urlopen(req, timeout=30):
            call_count["n"] += 1
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {},
                io.BytesIO(b'{"error":{"message":"You exceeded your current quota"}}'),
            )

        cfg = {
            "provider": "gemini",
            "fastMode": True,
            "authModes": {"gemini": "apikey"},
            "models": {"gemini": "gemini-3.8-flash"},
            "keys": {"gemini": "AIzaSySyntheticTestKey000000000000000"},
            "baseUrls": {},
        }
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with self.assertRaises(ai_mod.AIProviderError) as ctx:
                ai_mod.call_llm_provider(cfg, [{"role": "user", "content": "hi"}], "sys")
        self.assertEqual(call_count["n"], 1, "429 must fail fast with ZERO retry storm")
        self.assertEqual(ctx.exception.kind, "quota")
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("quota", str(ctx.exception).lower())

    def test_gemini_sse_stream_emits_deltas_and_stops_on_stop(self):
        sse_payload = (
            b'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n'
            b'data: {"candidates":[{"content":{"parts":[{"text":"LaTeX!"}]},"finishReason":"STOP"}]}\n\n'
            b'data: {"candidates":[{"content":{"parts":[{"text":"IGNORED_AFTER_STOP"}]}}]}\n\n'
        )
        cfg = {
            "provider": "gemini",
            "fastMode": True,
            "authModes": {"gemini": "apikey"},
            "models": {"gemini": "gemini-3.8-flash"},
            "keys": {"gemini": "AIzaSySyntheticTestKey000000000000000"},
            "baseUrls": {},
        }
        deltas = []
        meta = {}
        with mock.patch("urllib.request.urlopen", return_value=_MockHTTPResponse(sse_payload)):
            full = ai_mod.stream_llm_provider(
                cfg, [{"role": "user", "content": "hi"}], "sys",
                on_delta=lambda chunk: deltas.append(chunk), meta_out=meta,
            )
        self.assertEqual(deltas, ["Hello ", "LaTeX!"])
        self.assertEqual(full, "Hello LaTeX!")
        self.assertEqual(meta["model"], "gemini-3.8-flash")
        self.assertEqual(meta["authMode"], "apikey")

    def test_save_and_migrate_legacy_ai_config(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "ai.json"
            # Legacy config with "agy-cli": "default" MUST NOT overwrite gemini model with "default"!
            cfg_p.write_text(json.dumps({
                "provider": "gemini",
                "authModes": {"gemini": "apikey"},
                "keys": {"gemini": "AIzaSyFakeLegacyKey1234567890"},
                "models": {
                    "gemini": "gemini-3.8-flash",
                    "agy-cli": "default",
                    "gemini-cli": "default",
                },
            }), encoding="utf-8")
            loaded_gem = ai_mod.load_ai_config(cfg_p)
            self.assertEqual(loaded_gem["models"]["gemini"], "gemini-3.8-flash")
            self.assertNotEqual(loaded_gem["models"]["gemini"], "default")

            # Even if models["gemini"] is explicitly "default", _call_gemini_api never hits models/default
            seen_urls = []
            def fake_ok(req, timeout=30):
                seen_urls.append(req.full_url)
                return _MockHTTPResponse(json.dumps({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}).encode("utf-8"))
            loaded_gem["models"]["gemini"] = "default"
            with mock.patch("urllib.request.urlopen", side_effect=fake_ok):
                ai_mod.call_llm_provider(loaded_gem, [{"role": "user", "content": "hi"}], "sys")
            self.assertTrue(seen_urls and "models/default" not in seen_urls[0])
            self.assertIn("models/gemini-3.8-flash", seen_urls[0])

            # Removing saved API key resets authMode cleanly back to subscription
            ai_mod.disconnect_account("gemini", cfg_p, clear_api_key=True)
            cleared = ai_mod.load_ai_config(cfg_p)
            self.assertEqual(cleared["keys"]["gemini"], "")
            self.assertEqual(cleared["authModes"]["gemini"], "subscription")

            # Legacy config with "anthropic" migrates cleanly to "claude"
            cfg_p.write_text(json.dumps({
                "provider": "anthropic",
                "keys": {"anthropic": "sk-ant-legacy123456"},
                "models": {"anthropic": "claude-sonnet-4-20250514", "claude-cli": "default"},
            }), encoding="utf-8")
            loaded = ai_mod.load_ai_config(cfg_p)
            self.assertEqual(loaded["provider"], "claude")
            self.assertEqual(loaded["keys"]["claude"], "sk-ant-legacy123456")
            self.assertEqual(loaded["models"]["claude"], "claude-sonnet-4-20250514")
            self.assertEqual(loaded["authModes"]["claude"], "apikey")

            with self.assertRaises(ValueError):
                ai_mod.save_ai_config(cfg_p, {"provider": "unknown-llm"})
            with self.assertRaises(ValueError):
                ai_mod.save_ai_config(cfg_p, {"provider": "chatgpt", "baseUrl": "http://169.254.169.254"})
            saved = ai_mod.save_ai_config(cfg_p, {"provider": "claude", "authMode": "subscription", "model": ""})
            self.assertEqual(saved["provider"], "claude")
            self.assertEqual(saved["authModes"]["claude"], "subscription")

    def test_get_account_identity_reads_non_secret_metadata(self):
        import base64
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            appdata = Path(td) / "appdata"
            (appdata / "Antigravity").mkdir(parents=True)
            (appdata / "Antigravity" / "app_storage.json").write_text(
                json.dumps({"agy.onboarding.lastLoginUsername": "alice@gmail.com"}),
                encoding="utf-8",
            )
            gem = ai_mod.get_account_identity("gemini", home_dir=home, appdata_dir=appdata)
            self.assertEqual(gem["email"], "alice@gmail.com")
            self.assertIn("Google", gem["method"])

            home.mkdir(parents=True, exist_ok=True)
            (home / ".claude.json").write_text(
                json.dumps({
                    "oauthAccount": {
                        "emailAddress": "bob@example.com",
                        "displayName": "Bob",
                        "organizationType": "claude_pro",
                    }
                }),
                encoding="utf-8",
            )
            cl = ai_mod.get_account_identity("claude", home_dir=home, appdata_dir=appdata)
            self.assertEqual(cl["email"], "bob@example.com")
            self.assertEqual(cl["name"], "Bob")
            self.assertEqual(cl["plan"], "Claude Pro")

            (home / ".codex").mkdir(parents=True)
            payload = base64.urlsafe_b64encode(json.dumps({
                "email": "carol@example.com",
                "name": "Carol",
                "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"},
            }).encode("utf-8")).rstrip(b"=").decode("ascii")
            fake_jwt = "eyJhbGciOiJub25lIn0." + payload + ".sig"
            (home / ".codex" / "auth.json").write_text(
                json.dumps({"tokens": {"id_token": fake_jwt}}),
                encoding="utf-8",
            )
            cg = ai_mod.get_account_identity("chatgpt", home_dir=home, appdata_dir=appdata)
            self.assertEqual(cg["email"], "carol@example.com")
            self.assertEqual(cg["name"], "Carol")
            self.assertEqual(cg["plan"], "ChatGPT Plus")

    def test_incremental_context_unchanged_and_diff_and_effort_modes(self):
        doc_v1 = "\\documentclass{article}\n\\begin{document}\n" + ("Line of LaTeX text.\n" * 60) + "\\end{document}\n"
        doc_v2 = doc_v1.replace("Line of LaTeX text.\n", "Updated first line.\n", 1)
        history = [{"role": "user", "content": "Review this"}, {"role": "assistant", "content": "Looks good."}]

        # 1. First turn (no prev_content): sends full file
        m1 = {}
        msgs1 = ai_mod.build_ai_messages("main.tex", doc_v1, "Check spacing", history=[], prev_content=None, context_meta=m1)
        self.assertEqual(m1["contextMode"], "full")
        self.assertIn("Current LaTeX content:", msgs1[-1]["content"])

        # 2. Follow-up with unchanged file: sends zero .tex content
        m2 = {}
        msgs2 = ai_mod.build_ai_messages("main.tex", doc_v1, "Why did you say that?", history=history, prev_content=doc_v1, context_meta=m2)
        self.assertEqual(m2["contextMode"], "unchanged")
        self.assertNotIn("Line of LaTeX text.", msgs2[-1]["content"])
        self.assertIn("unchanged since your previous turn", msgs2[-1]["content"])

        # 3. Follow-up after small edit: sends compact unified diff only
        m3 = {}
        msgs3 = ai_mod.build_ai_messages("main.tex", doc_v2, "Check my edit", history=history, prev_content=doc_v1, context_meta=m3)
        self.assertEqual(m3["contextMode"], "diff")
        self.assertIn("```diff", msgs3[-1]["content"])
        self.assertIn("+Updated first line.", msgs3[-1]["content"])
        self.assertLess(len(msgs3[-1]["content"]), len(doc_v2) // 2)

        # 4. Effort & appMode persistence + CLI flag wiring
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "ai.json"
            saved = ai_mod.save_ai_config(cfg_p, {"provider": "gemini", "appMode": "ask", "effort": "high"})
            self.assertEqual(saved["appMode"], "ask")
            self.assertEqual(saved["effort"], "high")
            self.assertFalse(saved["autoApply"])
            saved_auto = ai_mod.save_ai_config(cfg_p, {"provider": "gemini", "appMode": "auto"})
            self.assertTrue(saved_auto["autoApply"])

        cmd, _ = ai_mod.build_cli_invocation("gemini", "agy", model="gemini-4-neon-medium", prompt_text="hi", effort="high")
        self.assertIn("--effort", cmd)
        self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon-medium")

    def test_parse_agy_models_and_correlated_efforts(self):
        raw = (
            "Fetching available models...\n"
            "gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)\n"
            "gemini-4-neon-low\tGemini 4 Neon (Low)\n"
            "gemini-4-neon-medium\tGemini 4 Neon (Medium)\n"
            "gemini-4-argon-high\tGemini 4 Argon (High)\n"
            "gemini-4-argon-low\tGemini 4 Argon (Low)\n"
            "gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n"
        )
        catalog, flat = ai_mod.parse_agy_models_output(raw)
        self.assertEqual(len(catalog), 3)
        self.assertEqual(catalog[0]["family"], "Gemini 4 Neon")
        self.assertEqual([e["key"] for e in catalog[0]["efforts"]], ["low", "medium", "xhigh"])
        self.assertEqual(catalog[0]["efforts"][2]["modelId"], "gemini-4-neon-xhigh")
        self.assertEqual(catalog[1]["family"], "Gemini 4 Argon")
        self.assertEqual([e["key"] for e in catalog[1]["efforts"]], ["low", "high"])
        self.assertEqual(len(flat), 6)

    def test_persistent_agy_session_warmup_and_multi_turn(self):
        class _FakeProc:
            def __init__(self):
                self.written = []
                self.closed = False
                self._out = iter([
                    json.dumps({"event": "init", "init": {"model": "gemini-4-argon-low"}}) + "\n",
                    json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Hello "}}) + "\n",
                    json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "LaTeX"}}) + "\n",
                    json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Hello LaTeX"}}) + "\n",
                    json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Turn 2"}}) + "\n",
                    json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Turn 2"}}) + "\n",
                ])
                self.stdin = self
                self.stdout = self
                self.stderr = None

            def poll(self):
                return 0 if self.closed else None

            def write(self, s):
                self.written.append(s)

            def flush(self):
                pass

            def close(self):
                self.closed = True

            def terminate(self):
                self.closed = True

            def wait(self, timeout=None):
                return 0

            def readline(self):
                try:
                    return next(self._out)
                except StopIteration:
                    return ""

        fake = _FakeProc()
        sess = ai_mod.PersistentAgySession()
        with mock.patch.object(ai_mod, "find_cli_executable", return_value="agy.exe"), \
             mock.patch("subprocess.Popen", return_value=fake) as popen_mock:
            w1 = sess.warmup(model="gemini-4-argon-low", chat_session_id="s1")
            self.assertTrue(w1["warm"])
            self.assertFalse(w1["reused"])
            w2 = sess.warmup(model="gemini-4-argon-low", chat_session_id="s1")
            self.assertTrue(w2["reused"])
            self.assertEqual(popen_mock.call_count, 1)

            deltas = []
            meta = {}
            r1 = sess.send_turn("Hi", model="gemini-4-argon-low", chat_session_id="s1", on_delta=deltas.append, meta_out=meta)
            self.assertEqual(r1, "Hello LaTeX")
            self.assertEqual(deltas, ["Hello ", "LaTeX"])
            self.assertTrue(sess.has_prior_turns(model="gemini-4-argon-low", chat_session_id="s1"))

            r2 = sess.send_turn("Followup", model="gemini-4-argon-low", chat_session_id="s1")
            self.assertEqual(r2, "Turn 2")
            self.assertEqual(popen_mock.call_count, 1)  # Still the exact same warm process!
            self.assertEqual(json.loads(fake.written[0])["event"], "user")
            sess.close()

    def test_universal_warmup_and_sessions_for_claude_chatgpt_and_ollama(self):
        # 1. Claude persistent stream-json session + --effort flag
        class _FakeClaudeProc:
            def __init__(self):
                self.written = []
                self.closed = False
                self._out = iter([
                    json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi from Claude"}}}) + "\n",
                    json.dumps({"type": "result", "result": "Hi from Claude"}) + "\n",
                ])
                self.stdin = self
                self.stdout = self
                self.stderr = None

            def poll(self):
                return 0 if self.closed else None

            def write(self, s):
                self.written.append(s)

            def flush(self):
                pass

            def close(self):
                self.closed = True

            def terminate(self):
                self.closed = True

            def wait(self, timeout=None):
                return 0

            def readline(self):
                return next(self._out, "")

        mgr = ai_mod.WarmSessionManager()
        fake_cl = _FakeClaudeProc()
        with mock.patch.object(ai_mod, "find_cli_executable", return_value="claude.exe"), \
             mock.patch("subprocess.Popen", return_value=fake_cl) as popen_mock:
            cfg = {"authModes": {"claude": "subscription"}, "models": {"claude": "claude-sonnet-4-20250514"}, "effort": "high"}
            w = mgr.warmup_provider("claude", cfg, chat_session_id="c1")
            self.assertTrue(w["warm"])
            self.assertTrue(mgr.is_warm("claude"))
            spawned_cmd = popen_mock.call_args[0][0]
            self.assertIn("--input-format", spawned_cmd)
            self.assertIn("--effort", spawned_cmd)
            self.assertEqual(spawned_cmd[spawned_cmd.index("--effort") + 1], "high")
            reply = mgr.send_turn("Hello", provider="claude", model="claude-sonnet-4-20250514", effort="high", chat_session_id="c1")
            self.assertEqual(reply, "Hi from Claude")
            self.assertEqual(json.loads(fake_cl.written[0])["type"], "user")
            self.assertTrue(mgr.has_prior_turns("claude", model="claude-sonnet-4-20250514", effort="high", chat_session_id="c1"))

        # 2. ChatGPT Codex warmup + automatic thread_id resume on Turn 2 + reasoning effort override
        seen_cmds = []

        def fake_oneshot(provider, cmd, uses_stdin, payload, cwd, timeout, on_delta, parser_state):
            seen_cmds.append(cmd)
            if len(seen_cmds) == 1:
                parser_state["thread_id"] = "thr_abc123"
                return "First reply"
            return "Resumed reply"

        with mock.patch.object(ai_mod, "find_cli_executable", return_value="codex.cmd"), \
             mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout="codex 1.0")), \
             mock.patch.object(ai_mod, "_run_oneshot_cli", side_effect=fake_oneshot):
            cfg_cg = {"authModes": {"chatgpt": "subscription"}, "models": {"chatgpt": "gpt-4.1"}, "effort": "high"}
            w_cg = mgr.warmup_provider("chatgpt", cfg_cg, chat_session_id="x1")
            self.assertTrue(w_cg["warm"])
            r1 = mgr.send_turn("Turn 1", provider="chatgpt", model="gpt-4.1", effort="high", chat_session_id="x1")
            self.assertEqual(r1, "First reply")
            self.assertTrue(mgr.has_prior_turns("chatgpt", model="gpt-4.1", effort="high", chat_session_id="x1"))
            r2 = mgr.send_turn("Turn 2", provider="chatgpt", model="gpt-4.1", effort="high", chat_session_id="x1")
            self.assertEqual(r2, "Resumed reply")
            self.assertIn("resume", seen_cmds[1])
            self.assertIn("thr_abc123", seen_cmds[1])
            self.assertIn("model_reasoning_effort=high", seen_cmds[1])

        # 3. Ollama warmup pre-loads local model via keep_alive
        with mock.patch.object(ai_mod, "probe_ollama_models", return_value=["qwen2.5-coder:7b"]), \
             mock.patch.object(ai_mod, "prewarm_ollama_model", return_value=True) as pre_mock:
            cfg_ol = {"authModes": {}, "models": {"ollama": "qwen2.5-coder:7b"}, "baseUrls": {"ollama": "http://127.0.0.1:11434"}}
            w_ol = mgr.warmup_provider("ollama", cfg_ol)
            self.assertTrue(w_ol["warm"])
            self.assertTrue(w_ol["preloaded"])
            pre_mock.assert_called_once()
        mgr.close()


class TestHonTexAppLifecycle(unittest.TestCase):
    def test_projects_files_snapshots_mirror_and_compile(self):
        with tempfile.TemporaryDirectory() as td:
            app = HonTexApp(data_dir=Path(td), start_watcher=False)
            try:
                self.assertEqual(len(app.projects), 1)
                default_proj = next(iter(app.projects.values()))
                self.assertEqual(default_proj["name"], "Starter Document")
                starter_src = app.read_project_file(default_proj["id"], "main.tex")["content"]
                self.assertIn("\\begin{itemize}", starter_src)
                self.assertIn("\\begin{tabular}", starter_src)
                self.assertIn("\\begin{equation}", starter_src)
                if app.tools.get("pdflatex"):
                    starter_build = app.compile_project(default_proj["id"], clean=True)
                    self.assertTrue(starter_build["success"], f"Starter compile failed: {starter_build.get('log', '')[:400]}")
                    self.assertEqual(starter_build["errors"], [])

                proj = app.create_project_from_template("Regression Paper", "article")
                pid = proj["id"]

                orig = app.read_project_file(pid, "main.tex")
                self.assertFalse(orig["isBinary"])
                self.assertIn("\\documentclass", orig["content"])

                snap = app.create_snapshot(pid, label="Before edit")
                edited = orig["content"] + "\n% Updated Regression Marker\n"
                app.write_project_file(pid, "main.tex", edited)

                diff_res = app.diff_snapshot(pid, snap["id"], "main.tex")
                self.assertIn("+% Updated Regression Marker", diff_res["diff"])

                (Path(proj["path"]) / ".env").write_text("SECRET=123", encoding="utf-8")
                mirror_dir = Path(td) / "mirror_out"
                mres = app.mirror_project(pid, str(mirror_dir))
                self.assertTrue((mirror_dir / "main.tex").is_file())
                self.assertFalse((mirror_dir / ".env").exists())
                self.assertGreaterEqual(mres["filesCopied"], 1)

                app.restore_snapshot(pid, snap["id"], rel_path="main.tex")
                restored = app.read_project_file(pid, "main.tex")
                self.assertNotIn("Updated Regression Marker", restored["content"])

                if app.tools.get("pdflatex"):
                    simple_tex = (
                        "\\documentclass{article}\n"
                        "\\begin{document}\n"
                        "HonTex Regression Verification 2026.\n"
                        "\\end{document}\n"
                    )
                    app.write_project_file(pid, "main.tex", simple_tex)
                    build = app.compile_project(pid, clean=True)
                    self.assertTrue(build["success"], f"Compile failed: {build.get('log', '')[:400]}")
                    self.assertTrue(build["pdfReady"])
                    self.assertEqual(build["pageCount"], 1)
                    if build["hasPageImages"] and build["hasTextLayer"]:
                        tl = json.loads((Path(proj["path"]) / ".hontex_build" / "pages" / "text_layer.json").read_text(encoding="utf-8"))
                        joined = " ".join(s["t"] for s in tl["pages"]["1"]["spans"])
                        self.assertIn("HonTex", joined)
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main()
