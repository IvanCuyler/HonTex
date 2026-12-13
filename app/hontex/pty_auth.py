"""Cross-platform hidden PTY runner & in-app interactive OAuth sign-in helper.

Runs vendor sign-in flows (Google Antigravity `agy`, Anthropic `claude`, OpenAI `codex`)
completely hidden in the background — zero PowerShell or Terminal windows ever open —
while surfacing OAuth URLs, device codes, and in-app verification code prompts cleanly to HonTex UI.
"""

import os
import platform
import re
import subprocess
import threading
import time
import urllib.parse
import webbrowser

ANSI_ESCAPE_RE = re.compile(
    r"\x1b\[[0-9;?<>!=]*[a-zA-Z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]"
)
AUTH_URL_RE = re.compile(r"https://[^\s\"'<>|]+")
DEVICE_CODE_RE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4,5})\b")
ALLOWED_AUTH_HOSTS = (
    "accounts.google.com",
    "antigravity.google",
    "claude.ai",
    "console.anthropic.com",
    "anthropic.com",
    "auth.openai.com",
    "openai.com",
    "chatgpt.com",
)


def _is_allowed_auth_host(hostname):
    h = (hostname or "").strip().lower()
    return any(h == dom or h.endswith("." + dom) for dom in ALLOWED_AUTH_HOSTS)


def strip_ansi(text):
    if not text:
        return ""
    cleaned = ANSI_ESCAPE_RE.sub("", text)
    # Normalize backspace echo sequences (e.g. "x \x08") so parsed text stays readable
    cleaned = cleaned.replace("\x08", "")
    return cleaned


def extract_auth_url(text):
    """Extract the cleanest HTTPS OAuth/login URL from PTY output (strict host allowlist)."""
    if not text:
        return ""
    for m in AUTH_URL_RE.finditer(text):
        url = m.group(0).rstrip(".,);:]")
        try:
            parsed = urllib.parse.urlparse(url)
        except Exception:
            continue
        if parsed.scheme == "https" and _is_allowed_auth_host(parsed.hostname):
            return url
    return ""


def extract_device_code(text):
    """Extract a short device-flow code (e.g. ABCD-1234) when a provider uses device auth."""
    if not text:
        return ""
    low = text.lower()
    if "device" not in low and "enter this code" not in low and "one-time code" not in low:
        return ""
    m = DEVICE_CODE_RE.search(text)
    return m.group(1) if m else ""


class HiddenPtyProcess:
    """Zero-dependency cross-platform hidden pseudo-terminal (Windows ConPTY / POSIX pty)."""

    def __init__(self, cmd, env=None, cwd=None, cols=1000, rows=40):
        self.cmd = list(cmd)
        self.env = dict(env) if env is not None else os.environ.copy()
        self.cwd = str(cwd) if cwd else None
        self.cols = int(cols)
        self.rows = int(rows)
        self._closed = False
        self._lock = threading.Lock()
        self._is_win = platform.system() == "Windows"

        # Windows handles
        self._k32 = None
        self._hpc = None
        self._in_w = None
        self._out_r = None
        self._h_proc = None
        self._h_thread = None
        self._attr_buf = None

        # POSIX handles
        self._master_fd = None
        self._proc = None

        if self._is_win:
            self._start_windows()
        else:
            self._start_posix()

    def _start_windows(self):
        import ctypes
        import ctypes.wintypes as wt

        k32 = ctypes.windll.kernel32
        self._k32 = k32

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
                ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD), ("dwFlags", wt.DWORD),
                ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
            ]

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD),
            ]

        k32.CreatePipe.argtypes = [ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE), ctypes.c_void_p, wt.DWORD]
        k32.CreatePipe.restype = wt.BOOL
        k32.CreatePseudoConsole.argtypes = [COORD, wt.HANDLE, wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        k32.CreatePseudoConsole.restype = ctypes.c_long
        k32.ClosePseudoConsole.argtypes = [wt.HANDLE]
        k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)]
        k32.InitializeProcThreadAttributeList.restype = wt.BOOL
        k32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
        ]
        k32.UpdateProcThreadAttribute.restype = wt.BOOL
        k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        k32.CreateProcessW.argtypes = [
            wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
            wt.DWORD, ctypes.c_void_p, wt.LPCWSTR,
            ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION),
        ]
        k32.CreateProcessW.restype = wt.BOOL
        k32.PeekNamedPipe.argtypes = [
            wt.HANDLE, ctypes.c_void_p, wt.DWORD,
            ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
        ]
        k32.PeekNamedPipe.restype = wt.BOOL
        k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k32.ReadFile.restype = wt.BOOL
        k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k32.WriteFile.restype = wt.BOOL
        k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k32.GetExitCodeProcess.restype = wt.BOOL
        k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
        k32.CloseHandle.argtypes = [wt.HANDLE]

        in_r, in_w, out_r, out_w = wt.HANDLE(), wt.HANDLE(), wt.HANDLE(), wt.HANDLE()
        if not k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0):
            raise OSError("CreatePipe(in) failed")
        if not k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0):
            k32.CloseHandle(in_r)
            k32.CloseHandle(in_w)
            raise OSError("CreatePipe(out) failed")

        hpc = wt.HANDLE()
        hr = k32.CreatePseudoConsole(COORD(self.cols, self.rows), in_r, out_w, 0, ctypes.byref(hpc))
        k32.CloseHandle(in_r)
        k32.CloseHandle(out_w)
        if hr != 0:
            k32.CloseHandle(in_w)
            k32.CloseHandle(out_r)
            raise OSError("CreatePseudoConsole failed (HRESULT={})".format(hr))

        sz = ctypes.c_size_t(0)
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(sz))
        attr_buf = ctypes.create_string_buffer(sz.value)
        if not k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(sz)):
            k32.ClosePseudoConsole(hpc)
            k32.CloseHandle(in_w)
            k32.CloseHandle(out_r)
            raise OSError("InitializeProcThreadAttributeList failed")

        PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
        if not k32.UpdateProcThreadAttribute(
            attr_buf, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            hpc.value, ctypes.sizeof(wt.HANDLE), None, None
        ):
            k32.DeleteProcThreadAttributeList(attr_buf)
            k32.ClosePseudoConsole(hpc)
            k32.CloseHandle(in_w)
            k32.CloseHandle(out_r)
            raise OSError("UpdateProcThreadAttribute failed")

        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES with NULL handles -> binds strictly to ConPTY
        si.lpAttributeList = ctypes.addressof(attr_buf)

        pi = PROCESS_INFORMATION()
        cmd_str = subprocess.list2cmdline(self.cmd)
        cmd_buf = ctypes.create_unicode_buffer(cmd_str)
        env_block = "\0".join("{}={}".format(k, v) for k, v in self.env.items()) + "\0\0"
        env_buf = ctypes.create_unicode_buffer(env_block)

        EXTENDED_STARTUPINFO_PRESENT = 0x00080000
        CREATE_UNICODE_ENVIRONMENT = 0x00000400
        ok = k32.CreateProcessW(
            None, cmd_buf, None, None, False,
            EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT,
            env_buf, self.cwd, ctypes.byref(si), ctypes.byref(pi),
        )
        if not ok:
            err = ctypes.GetLastError()
            k32.DeleteProcThreadAttributeList(attr_buf)
            k32.ClosePseudoConsole(hpc)
            k32.CloseHandle(in_w)
            k32.CloseHandle(out_r)
            raise OSError("CreateProcessW failed (err={})".format(err))

        self._hpc = hpc
        self._in_w = in_w
        self._out_r = out_r
        self._h_proc = pi.hProcess
        self._h_thread = pi.hThread
        self._attr_buf = attr_buf

    def _start_posix(self):
        import fcntl
        import pty
        import struct
        import termios

        master_fd, slave_fd = pty.openpty()
        try:
            winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
        except Exception:
            pass
        try:
            proc = subprocess.Popen(
                self.cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=self.env,
                cwd=self.cwd,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass
        self._master_fd = master_fd
        self._proc = proc

    def poll(self):
        if self._closed:
            return 0
        if self._is_win:
            import ctypes
            import ctypes.wintypes as wt
            ec = wt.DWORD(0)
            if self._h_proc and self._k32.GetExitCodeProcess(self._h_proc, ctypes.byref(ec)):
                return None if ec.value == 259 else int(ec.value)
            return 0
        return self._proc.poll() if self._proc else 0

    def read_available(self, timeout=0.05):
        if self._closed:
            return b""
        if self._is_win:
            import ctypes
            import ctypes.wintypes as wt
            avail = wt.DWORD(0)
            if not self._out_r:
                return b""
            if self._k32.PeekNamedPipe(self._out_r, None, 0, None, ctypes.byref(avail), None) and avail.value > 0:
                buf = ctypes.create_string_buffer(min(8192, avail.value))
                rn = wt.DWORD(0)
                if self._k32.ReadFile(self._out_r, buf, len(buf), ctypes.byref(rn), None):
                    return buf.raw[:rn.value]
            if timeout > 0:
                time.sleep(timeout)
            return b""

        import select
        if self._master_fd is None:
            return b""
        try:
            rlist, _, _ = select.select([self._master_fd], [], [], max(0.0, timeout))
            if rlist:
                return os.read(self._master_fd, 8192)
        except OSError:
            return b""
        return b""

    def write(self, data):
        if self._closed:
            return False
        raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        if not raw:
            return True
        with self._lock:
            if self._closed:
                return False
            if self._is_win:
                import ctypes
                import ctypes.wintypes as wt
                if not self._in_w:
                    return False
                wn = wt.DWORD(0)
                return bool(self._k32.WriteFile(self._in_w, raw, len(raw), ctypes.byref(wn), None))
            if self._master_fd is None:
                return False
            try:
                os.write(self._master_fd, raw)
                return True
            except OSError:
                return False

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._is_win:
                try:
                    if self._h_proc:
                        self._k32.TerminateProcess(self._h_proc, 0)
                except Exception:
                    pass
                try:
                    if self._hpc:
                        self._k32.ClosePseudoConsole(self._hpc)
                except Exception:
                    pass
                try:
                    if self._attr_buf is not None:
                        self._k32.DeleteProcThreadAttributeList(self._attr_buf)
                except Exception:
                    pass
                for h in (self._in_w, self._out_r, self._h_proc, self._h_thread):
                    if h:
                        try:
                            self._k32.CloseHandle(h)
                        except Exception:
                            pass
                self._hpc = self._in_w = self._out_r = self._h_proc = self._h_thread = self._attr_buf = None
            else:
                try:
                    if self._proc and self._proc.poll() is None:
                        self._proc.terminate()
                        try:
                            self._proc.wait(timeout=2)
                        except Exception:
                            self._proc.kill()
                except Exception:
                    pass
                if self._master_fd is not None:
                    try:
                        os.close(self._master_fd)
                    except OSError:
                        pass
                    self._master_fd = None


class InAppAuthSession:
    """Drives a single provider's browser + optional verification-code sign-in 100% inside HonTex UI."""

    def __init__(self, provider, exe_path, spec, env, on_progress=None, verify_fn=None, pty_factory=None):
        self.provider = provider
        self.exe_path = exe_path
        self.spec = spec
        self.env = dict(env or os.environ.copy())
        self.on_progress = on_progress
        self.verify_fn = verify_fn
        self.pty_factory = pty_factory or HiddenPtyProcess

        self._pty = None
        self._cancelled = threading.Event()
        self._code_submitted_at = 0.0
        self._awaiting_code = False
        self._auth_url = ""
        self._device_code = ""
        self._browser_opened = False
        self._lock = threading.Lock()

    def _emit(self, stage, running=True, connected=False, error="", percent=85,
              detail="", downloading=False, indeterminate=True,
              awaiting_code=False, auth_url="", device_code="", verifying_code=False):
        if self.on_progress:
            self.on_progress({
                "provider": self.provider,
                "stage": stage,
                "detail": detail,
                "percent": percent,
                "downloading": downloading,
                "indeterminate": indeterminate,
                "awaitingCode": awaiting_code,
                "authUrl": auth_url,
                "deviceCode": device_code,
                "verifyingCode": verifying_code,
                "running": running,
                "connected": connected,
                "error": error,
            })

    def submit_code(self, code):
        cleaned = (code or "").strip()
        if not cleaned:
            raise ValueError("Please paste the sign-in code from your browser first.")
        with self._lock:
            if not self._pty or self._cancelled.is_set():
                raise ValueError("Sign-in session is no longer active. Click Sign In to start again.")
            self._code_submitted_at = time.time()
            self._awaiting_code = False
            self._pty.write(cleaned)
        time.sleep(0.15)
        with self._lock:
            if self._pty and not self._cancelled.is_set():
                self._pty.write("\r")
        self._emit(
            "Verifying your {} sign-in code...".format(self.spec["accountLabel"]),
            percent=94,
            detail="Just a moment while we complete sign-in.",
            indeterminate=True,
            awaiting_code=False,
            auth_url=self._auth_url,
            verifying_code=True,
        )
        return {"ok": True}

    def cancel(self):
        self._cancelled.set()
        with self._lock:
            if self._pty:
                try:
                    self._pty.close()
                except Exception:
                    pass
                self._pty = None

    def _open_browser_once(self, url):
        if not url or self._browser_opened:
            return
        self._browser_opened = True
        try:
            webbrowser.open(url)
        except Exception:
            pass

    def run(self, timeout=240):
        """Run the hidden PTY auth loop until authenticated, cancelled, or timed out. Returns True on success."""
        cmd = [self.exe_path] + list(self.spec.get("loginArgs") or [])
        env = dict(self.env)
        if self.provider == "gemini":
            # Force agy's clean, deterministic OAuth URL + verification code loop so HonTex drives it 100% in-app
            env["SSH_CONNECTION"] = "127.0.0.1 1 127.0.0.1 22"

        self._emit(
            "Opening {} sign-in...".format(self.spec["accountLabel"]),
            percent=88,
            detail="Preparing your browser sign-in link — first-time load/connecting can take a while.",
            indeterminate=True,
        )

        pty_proc = self.pty_factory(cmd, env=env, cols=1000, rows=40)
        with self._lock:
            self._pty = pty_proc

        acc_text = ""
        recent_after_code = ""
        sent_login_enter = False
        sent_onboarding_enter = False
        t_start = time.time()
        last_verify_probe = 0.0

        try:
            while not self._cancelled.is_set():
                if time.time() - t_start > timeout:
                    raise TimeoutError("Sign-in timed out. Please try clicking Sign In again.")

                chunk = pty_proc.read_available(timeout=0.06)
                if chunk:
                    # Respond immediately to terminal cursor-position queries so TUIs never stall
                    if b"\x1b[6n" in chunk:
                        pty_proc.write("\x1b[1;1R")
                    decoded = strip_ansi(chunk.decode("utf-8", errors="replace"))
                    acc_text = (acc_text + decoded)[-16000:]
                    if self._code_submitted_at > 0:
                        recent_after_code = (recent_after_code + decoded)[-8000:]

                    low = acc_text.lower()

                    # 1. Auto-select "1. Google OAuth" on Antigravity's login picker so the user never sees a TUI menu
                    if self.provider == "gemini" and not sent_login_enter:
                        if "select login method" in low or "google oauth" in low:
                            sent_login_enter = True
                            time.sleep(0.15)
                            pty_proc.write("\r")
                            continue

                    # 2. Extract OAuth URL & device code if present
                    url = extract_auth_url(acc_text)
                    if url and url != self._auth_url:
                        self._auth_url = url
                        self._open_browser_once(url)
                        if self._awaiting_code:
                            self._emit(
                                "Paste your {} sign-in code below".format(self.spec["displayName"]),
                                percent=90,
                                detail="Sign in in your browser, then copy the code and paste it right here.",
                                indeterminate=False,
                                awaiting_code=True,
                                auth_url=self._auth_url,
                                device_code=self._device_code,
                            )

                    dev_code = extract_device_code(acc_text)
                    if dev_code and dev_code != self._device_code:
                        self._device_code = dev_code

                    # 3. Check if provider is asking for a pasted code from the browser
                    wants_code = any(tok in low for tok in (
                        "authorization code",
                        "paste the code",
                        "paste code here",
                        "copy the code",
                        "enter verification code",
                        "enter the code",
                    ))
                    if self._code_submitted_at == 0:
                        if wants_code and not self._awaiting_code:
                            self._awaiting_code = True
                            self._emit(
                                "Paste your {} sign-in code below".format(self.spec["displayName"]),
                                percent=90,
                                detail="Sign in in the browser window that opened, then copy the code and paste it right here.",
                                indeterminate=False,
                                awaiting_code=True,
                                auth_url=self._auth_url,
                                device_code=self._device_code,
                            )
                        elif self._device_code and not self._awaiting_code:
                            self._emit(
                                "Enter code {} in your browser".format(self._device_code),
                                percent=90,
                                detail="Complete sign-in in the browser window that opened — HonTex will connect automatically.",
                                indeterminate=True,
                                awaiting_code=False,
                                auth_url=self._auth_url,
                                device_code=self._device_code,
                            )
                        elif self._auth_url and not self._awaiting_code and self.provider != "gemini":
                            self._emit(
                                "Finish signing in in your browser...",
                                percent=90,
                                detail="Complete sign-in in the browser tab that opened. If it shows a code, paste it below.",
                                indeterminate=True,
                                awaiting_code=False,
                                auth_url=self._auth_url,
                            )

                    # 4. Handle post-code errors cleanly so the user can paste a fresh code right inside HonTex
                    if self._code_submitted_at > 0:
                        rlow = recent_after_code.lower()
                        if any(err_tok in rlow for err_tok in (
                            "got an error", "invalid_grant", "malformed auth code",
                            "token exchange failed", "invalid code", "code expired",
                            "authentication failed", "failed to exchange",
                        )):
                            # Reset back to login prompt if agy says "Press any key to go back"
                            if "press any key" in rlow:
                                pty_proc.write("\r")
                                time.sleep(0.25)
                                pty_proc.write("\r")
                            self._code_submitted_at = 0.0
                            acc_text = ""
                            recent_after_code = ""
                            self._auth_url = ""
                            self._browser_opened = False
                            self._awaiting_code = True
                            self._emit(
                                "That code wasn't accepted — please try again",
                                percent=90,
                                detail="Click Open Sign-In Page to get a fresh code, then paste it below.",
                                indeterminate=False,
                                awaiting_code=True,
                                auth_url="",
                                error="Code wasn't accepted or expired. Please paste a fresh code.",
                            )
                            continue

                        # 5. Detect post-login success screens (agy onboarding or completion banner)
                        if any(ok_tok in rlow for ok_tok in (
                            "choose your color scheme",
                            "rendering mode",
                            "welcome to antigravity cli",
                            "successfully logged in",
                            "successfully signed in",
                            "logged in as",
                            "signed in as",
                            "authentication successful",
                            "login successful",
                            "trust this",
                        )):
                            if not sent_onboarding_enter and ("color scheme" in rlow or "rendering mode" in rlow):
                                sent_onboarding_enter = True
                                pty_proc.write("\r")
                                time.sleep(0.2)
                            return True

                    # If agy was ALREADY signed in on this PC, it jumps straight to color scheme / main TUI
                    if self.provider == "gemini" and self._code_submitted_at == 0 and not sent_login_enter:
                        if "choose your color scheme" in low or "rendering mode" in low:
                            pty_proc.write("\r")
                            time.sleep(0.2)
                            return True

                # 6. Check if CLI exited cleanly (Claude / Codex headless OAuth exits 0 on success!)
                rc = pty_proc.poll()
                if rc is not None:
                    if rc == 0:
                        return True
                    tail = acc_text.strip()[-260:]
                    raise RuntimeError("Sign-in did not complete ({}). Please try again.".format(tail or "cancelled"))

                # 7. Secondary verification check 2.5s after code submit in case TUI stays silent after saving keyring
                if self._code_submitted_at > 0 and self.verify_fn:
                    since_sub = time.time() - self._code_submitted_at
                    if since_sub >= 2.5 and (time.time() - last_verify_probe) >= 2.5:
                        last_verify_probe = time.time()
                        try:
                            if self.verify_fn():
                                return True
                        except Exception:
                            pass

            return False
        finally:
            with self._lock:
                if self._pty:
                    try:
                        self._pty.close()
                    except Exception:
                        pass
                    self._pty = None
