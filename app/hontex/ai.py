"""Unified AI provider bridge: subscription CLIs (agy, claude, codex, gemini), APIs, and Ollama.

Design principles:
- Subscription-first: connect directly to the user's own Antigravity, Claude, ChatGPT, or Gemini
  account via the official vendor CLI (browser OAuth in OS keyring, usage on their own plan).
- Optional BYO API keys & local Ollama for users who prefer API billing or offline inference.
- Live streaming across ALL providers (SSE for HTTP APIs, real-time NDJSON for subscription CLIs).
- Token-efficient context builder (selection-windowed context + compacted chat history).
- Honest, fail-fast error reporting (no blind multi-model retry storms on 429 quota limits).
"""

import base64
import difflib
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .security import (
    hidden_subprocess_kwargs,
    sanitize_diagnostic_text,
    validate_model_id,
    validate_provider_base_url,
    write_secret_json,
)

LATEX_AI_SYSTEM_PROMPT = (
    "You are a fast, expert LaTeX co-editor embedded inside HonTex Studio. "
    "Be concise and direct. "
    "For targeted edits (fixing errors, wording tweaks, spacing, adding a bullet/section/table), "
    "write a brief 1-sentence explanation and then output compact surgical patch blocks inside a single "
    "```latex-patch ... ``` fenced block using this exact format:\n"
    "<<<<<<< SEARCH\n"
    "<exact existing lines from the file>\n"
    "=======\n"
    "<replacement lines>\n"
    ">>>>>>> REPLACE\n"
    "Only output a full-file ```latex-replace ... ``` block if rewriting almost the entire document from scratch. "
    "If the user only asks a question without requesting edits, answer concisely with no patch block."
)

LATEX_AI_ASK_PROMPT = (
    "You are a fast, expert LaTeX assistant embedded inside HonTex Studio. "
    "Answer the user's question concisely and directly. "
    "You are currently in Ask (read-only) mode: explain, review, or advise clearly, "
    "and DO NOT output ```latex-patch``` or ```latex-replace``` edit blocks."
)

ALLOWED_EFFORTS = ("low", "medium", "high", "xhigh", "max")
ALLOWED_APP_MODES = ("ask", "edit", "auto")

MODEL_FAMILY_SUBTITLES = {
    "Gemini 4 Neon": "Most capable for complex reasoning & edits",
    "Gemini 4 Carbon": "Balanced intelligence & speed",
    "Gemini 4 Argon": "Fastest for everyday LaTeX edits",
    "Gemini 4 Hydrogen": "Deep multi-step reasoning",
    "Gemini 3.8 Flash": "Ultra-fast lightweight edits",
    "Claude Opus 5.5": "Anthropic flagship via Antigravity",
    "Claude Sonnet 5.5": "Fast Anthropic coding & writing",
    "GPT-OSS 120B": "Open-weight reasoning model",
    "Orchestrator": "Multi-step planning agent",
    "Claude Sonnet 4": "Fast & strong for LaTeX editing",
    "Claude Opus 4": "Deepest reasoning & complex rewrites",
    "Claude 3.5 Haiku": "Fastest lightweight responses",
    "GPT-4.1": "Strong coding & document editing",
    "GPT-4o": "Balanced everyday assistant",
    "GPT-4o Mini": "Fast lightweight edits",
    "o3-mini": "Reasoning-focused model",
}

DEFAULT_AGY_CATALOG = [
    {
        "family": "Gemini 4 Argon",
        "subtitle": MODEL_FAMILY_SUBTITLES["Gemini 4 Argon"],
        "efforts": [
            {"key": "low", "label": "Low", "modelId": "gemini-4-argon-low"},
            {"key": "medium", "label": "Medium", "modelId": "gemini-4-argon-medium"},
            {"key": "high", "label": "High", "modelId": "gemini-4-argon-high"},
        ],
    },
    {
        "family": "Gemini 4 Carbon",
        "subtitle": MODEL_FAMILY_SUBTITLES["Gemini 4 Carbon"],
        "efforts": [
            {"key": "low", "label": "Low", "modelId": "gemini-4-carbon-low"},
            {"key": "medium", "label": "Medium", "modelId": "gemini-4-carbon-medium"},
            {"key": "high", "label": "High", "modelId": "gemini-4-carbon-high"},
        ],
    },
    {
        "family": "Gemini 4 Neon",
        "subtitle": MODEL_FAMILY_SUBTITLES["Gemini 4 Neon"],
        "efforts": [
            {"key": "low", "label": "Low", "modelId": "gemini-4-neon-low"},
            {"key": "medium", "label": "Medium", "modelId": "gemini-4-neon-medium"},
            {"key": "high", "label": "High", "modelId": "gemini-4-neon-high"},
            {"key": "xhigh", "label": "XHigh", "modelId": "gemini-4-neon-xhigh"},
        ],
    },
    {
        "family": "Gemini 3.8 Flash",
        "subtitle": MODEL_FAMILY_SUBTITLES["Gemini 3.8 Flash"],
        "efforts": [
            {"key": "low", "label": "Low", "modelId": "gemini-3.8-flash-low"},
            {"key": "medium", "label": "Medium", "modelId": "gemini-3.8-flash-medium"},
            {"key": "high", "label": "High", "modelId": "gemini-3.8-flash-high"},
        ],
    },
]

_LIVE_AGY_MODELS_CACHE = {"ts": 0.0, "catalog": [], "flat": []}

# Canonical first-class providers in HonTex (3 iconic accounts + optional local Ollama)
ALLOWED_PROVIDERS = ("gemini", "claude", "chatgpt", "ollama")

# Legacy provider IDs migrated transparently from older local_ai_config.json files
LEGACY_PROVIDER_MAP = {
    "antigravity": ("gemini", "subscription"),
    "agy-cli": ("gemini", "subscription"),
    "gemini-cli": ("gemini", "subscription"),
    "anthropic": ("claude", "apikey"),
    "claude-cli": ("claude", "subscription"),
    "openai": ("chatgpt", "apikey"),
    "codex-cli": ("chatgpt", "subscription"),
}

# Hardcoded, vetted official vendor connector specs (NEVER construct commands from user input)
CLI_SPECS = {
    "gemini": {
        "binary": "agy",
        "vendorName": "Google",
        "buttonLabel": "Sign in with Google",
        "headline": "Connect your Gemini account",
        "description": "Sign in with your Google account to connect to your personal Gemini.",
        "displayName": "Gemini",
        "accountLabel": "Google account",
        "installerName": "Google Antigravity CLI (agy)",
        "installerSummary": "Official standalone Google command-line connector (~80 MB). Lets HonTex sign in to your Google / Gemini account without needing the full Antigravity desktop app or an API key.",
        "installerPathHintWin": "%LOCALAPPDATA%\\agy\\bin",
        "installerPathHintPosix": "~/.local/bin (or ~/.antigravity/bin)",
        "installHintWin": "irm https://antigravity.google/cli/install.ps1 | iex",
        "installHintPosix": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
        "docsUrl": "https://antigravity.google/docs/cli/reference",
        "authCheckArgs": ["models"],
        "loginArgs": [],
        "logoutArgs": [],
        "headlessOAuth": False,
        "requiresNpm": False,
    },
    "claude": {
        "binary": "claude",
        "vendorName": "Anthropic",
        "buttonLabel": "Sign in with Anthropic",
        "headline": "Connect your Claude account",
        "description": "Sign in with your Anthropic account to connect to your personal Claude.",
        "displayName": "Claude",
        "accountLabel": "Anthropic account",
        "installerName": "Anthropic Claude Code CLI (claude)",
        "installerSummary": "Official standalone Anthropic command-line connector. Lets HonTex sign in to your Claude Pro/Max account without an API key.",
        "installerPathHintWin": "%LOCALAPPDATA%\\Programs\\claude (or ~/.local/bin)",
        "installerPathHintPosix": "~/.local/bin",
        "installHintWin": "irm https://claude.ai/install.ps1 | iex",
        "installHintPosix": "curl -fsSL https://claude.ai/install.sh | bash",
        "docsUrl": "https://claude.ai/code",
        "authCheckArgs": [],
        "loginArgs": ["auth", "login"],
        "logoutArgs": ["auth", "logout"],
        "headlessOAuth": True,
        "requiresNpm": False,
    },
    "chatgpt": {
        "binary": "codex",
        "vendorName": "OpenAI",
        "buttonLabel": "Sign in with OpenAI",
        "headline": "Connect your ChatGPT account",
        "description": "Sign in with your OpenAI account to connect to your personal ChatGPT.",
        "displayName": "ChatGPT",
        "accountLabel": "OpenAI account",
        "installerName": "OpenAI Codex CLI (@openai/codex)",
        "installerSummary": "Official OpenAI command-line connector (installed via npm). Lets HonTex sign in to your ChatGPT Plus/Pro account without an API key.",
        "installerPathHintWin": "%APPDATA%\\npm",
        "installerPathHintPosix": "Global npm bin directory",
        "installHintWin": "npm install -g @openai/codex",
        "installHintPosix": "npm install -g @openai/codex",
        "docsUrl": "https://github.com/openai/codex",
        "authCheckArgs": [],
        "loginArgs": ["login"],
        "logoutArgs": ["logout"],
        "headlessOAuth": True,
        "requiresNpm": True,
        "npmPackage": "@openai/codex",
    },
}

AI_PROVIDER_MODELS = {
    "gemini": [
        "gemini-4-neon-medium",
        "gemini-4-neon-low",
        "gemini-4-carbon-medium",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
    ],
    "claude": ["claude-sonnet-4-20250514", "claude-opus-4-20250514", "claude-3-5-haiku-latest"],
    "chatgpt": ["gpt-4.1", "gpt-4o", "gpt-4o-mini", "o3-mini"],
    "ollama": ["qwen2.5-coder:7b", "llama3.2", "gemma3:4b"],
}

AI_ENV_KEYS = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "claude": ("ANTHROPIC_API_KEY",),
    "chatgpt": ("OPENAI_API_KEY",),
}

WHOLE_DOC_KEYWORDS = (
    "whole file", "entire file", "entire document", "whole document",
    "1 page", "one page", "single page", "two pages", "2 pages",
    "preamble", "all sections", "entire cv", "whole cv", "rewrite all",
)

AUTH_ERROR_PATTERN = re.compile(
    r"(not logged in|please log ?in|sign in|authenticate|authentication required|"
    r"unauthorized|invalid api key|missing api key|credentials not found|login required|401)",
    re.I,
)

_LIVE_GEMINI_CACHE = {"key_hash": "", "ts": 0.0, "models": []}


class AIProviderError(ValueError):
    """Structured provider error distinguishing quota, auth, capacity, and config failures."""

    def __init__(self, message, kind="error", status_code=None, auth_required=False):
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code
        self.auth_required = auth_required


def normalize_provider_id(raw_provider):
    p = (raw_provider or "").strip().lower()
    if p in LEGACY_PROVIDER_MAP:
        return LEGACY_PROVIDER_MAP[p][0]
    return p


def _extra_cli_search_dirs():
    """Include exact official per-user install paths even before the shell PATH refreshes."""
    home = Path.home()
    dirs = [home / ".local" / "bin", home / ".claude" / "local", home / ".cargo" / "bin"]
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA")
        localapp = os.environ.get("LOCALAPPDATA")
        if appdata:
            dirs.append(Path(appdata) / "npm")
        if localapp:
            dirs.extend([
                Path(localapp) / "agy" / "bin",
                Path(localapp) / "Programs" / "Antigravity" / "bin",
                Path(localapp) / "Programs" / "claude",
                Path(localapp) / "Microsoft" / "WinGet" / "Links",
            ])
        dirs.append(home / ".antigravity" / "bin")
    else:
        dirs.extend([
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
            home / ".npm-global" / "bin",
            home / ".antigravity" / "bin",
            home / ".agy" / "bin",
            Path("/Applications/Antigravity.app/Contents/Resources/app/bin"),
        ])
    out = []
    for d in dirs:
        try:
            if d.is_dir():
                out.append(d)
        except OSError:
            pass
    return out


def find_cli_executable(binary_name):
    """Locate an official CLI binary on PATH or standard user install directories."""
    found = shutil.which(binary_name)
    if found:
        return found
    is_win = platform.system() == "Windows"
    candidates = (binary_name + ".exe", binary_name + ".cmd", binary_name + ".bat", binary_name) if is_win else (binary_name,)
    for d in _extra_cli_search_dirs():
        for cand in candidates:
            fp = d / cand
            try:
                if fp.is_file():
                    return str(fp)
            except OSError:
                pass
    return None


def detect_ai_clis():
    """Return mapping of canonical provider ID -> resolved CLI executable path (or None)."""
    return {prov: find_cli_executable(spec["binary"]) for prov, spec in CLI_SPECS.items()}


def _enriched_cli_env():
    """Ensure standard user & Homebrew tool directories are on PATH (vital for macOS .app launches)."""
    env = os.environ.copy()
    if platform.system() != "Windows":
        home = str(Path.home())
        extras = ["/opt/homebrew/bin", "/usr/local/bin", os.path.join(home, ".local", "bin"), os.path.join(home, ".npm-global", "bin")]
        cur = env.get("PATH", "")
        parts = [p for p in cur.split(os.pathsep) if p]
        for ex in reversed(extras):
            if ex not in parts:
                parts.insert(0, ex)
        env["PATH"] = os.pathsep.join(parts)
    return env


def _parse_installer_progress_line(line, vendor_name, cur_pct):
    """Map raw installer output into clean, user-friendly stage/detail/percent updates (no CLI jargon)."""
    low = (line or "").strip().lower()
    if not low:
        return None, None, cur_pct

    pct = cur_pct
    stage = None
    m_pct = re.search(r"(\d{1,3})(?:\.\d+)?\s*%", low)
    if m_pct:
        raw_p = min(100, max(0, int(m_pct.group(1))))
        # Map 0..100% transfer output smoothly into the 12..78% download band
        mapped = 12 + int(raw_p * 0.66)
        if mapped > pct:
            pct = min(78, mapped)

    if any(k in low for k in ("extract", "unpack", "expand", "uncompress", "inflating", "tar ")):
        stage = "Extracting {} components...".format(vendor_name)
        pct = max(pct, 76)
    elif any(k in low for k in ("install", "linking", "added ", "verif", "setting up", "installed", "complete", "success", "ready")):
        stage = "Finishing {} setup...".format(vendor_name)
        pct = max(pct, 82)
    elif any(k in low for k in ("download", "fetching", "fetch ", "receiving", "get ", "http", "mb", "kb")):
        stage = "Downloading {} components (one-time setup)...".format(vendor_name)
        pct = max(pct, 15)

    return stage, None, min(85, pct)


def install_ai_cli(provider, on_progress=None):
    """Run the vetted official vendor installer for a supported subscription CLI with live streamed progress."""
    prov = normalize_provider_id(provider)
    spec = CLI_SPECS.get(prov)
    if not spec:
        raise ValueError("Unsupported CLI provider: {}".format(provider))

    is_win = platform.system() == "Windows"
    sub_kwargs = hidden_subprocess_kwargs()
    env = _enriched_cli_env()

    if spec.get("requiresNpm"):
        npm_exe = find_cli_executable("npm")
        if not npm_exe:
            raise AIProviderError(
                "{} sign-in requires Node.js on this PC. Install Node.js from https://nodejs.org, then retry.".format(spec["displayName"]),
                kind="missing_prerequisite",
            )
        cmd = [npm_exe, "install", "-g", spec["npmPackage"]]
    elif prov in ("gemini", "claude"):
        if is_win:
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", spec["installHintWin"]]
        else:
            cmd = ["bash", "-c", spec["installHintPosix"]]
    else:
        raise ValueError("No installer configured for provider: {}".format(prov))

    vendor = spec["vendorName"]
    pct_state = {
        "percent": 10,
        "stage": "Downloading {} components (one-time setup)...".format(vendor),
        "detail": "First-time setup downloads required components and can take 1–2 minutes.",
    }

    def _emit_inst(stage=None, detail=None, percent=None):
        if stage:
            pct_state["stage"] = stage
        if detail:
            pct_state["detail"] = detail
        if percent is not None:
            pct_state["percent"] = max(pct_state["percent"], min(85, int(percent)))
        if on_progress:
            on_progress({
                "stage": pct_state["stage"],
                "detail": pct_state["detail"],
                "percent": pct_state["percent"],
                "downloading": True,
                "indeterminate": False,
            })

    _emit_inst()

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        **sub_kwargs,
    )

    chunks = []
    reader_done = threading.Event()

    def _read_stream():
        try:
            buf = ""
            while True:
                raw = proc.stdout.read(256) if proc.stdout else b""
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace")
                chunks.append(text)
                buf += text
                while "\n" in buf or "\r" in buf:
                    m = re.search(r"[\r\n]", buf)
                    if not m:
                        break
                    line, buf = buf[:m.start()], buf[m.end():]
                    st, det, new_p = _parse_installer_progress_line(line, vendor, pct_state["percent"])
                    if st or new_p > pct_state["percent"]:
                        _emit_inst(stage=st, detail=det, percent=new_p)
            if buf.strip():
                st, det, new_p = _parse_installer_progress_line(buf, vendor, pct_state["percent"])
                if st or new_p > pct_state["percent"]:
                    _emit_inst(stage=st, detail=det, percent=new_p)
        except Exception:
            pass
        finally:
            reader_done.set()

    t_reader = threading.Thread(target=_read_stream, daemon=True)
    t_reader.start()

    t0 = time.time()
    last_tick = t0
    timed_out = False
    while proc.poll() is None:
        elapsed = time.time() - t0
        if elapsed > 240:
            timed_out = True
            try:
                proc.kill()
            except Exception:
                pass
            break
        if time.time() - last_tick >= 2.0:
            last_tick = time.time()
            # Gently advance bar during silent downloads (capped at 80% until install actually finishes)
            soft_pct = min(80, max(pct_state["percent"] + 2, 12 + int(min(elapsed, 68))))
            secs = int(elapsed)
            det = (
                "Still downloading & setting up ({}s) — first-time setup can take 1–2 minutes.".format(secs)
                if secs >= 6
                else pct_state["detail"]
            )
            _emit_inst(detail=det, percent=soft_pct)
        time.sleep(0.25)

    reader_done.wait(timeout=3.0)
    try:
        if proc.stdout:
            proc.stdout.close()
    except Exception:
        pass

    rc = proc.wait(timeout=5) if not timed_out else -1
    output = sanitize_diagnostic_text("".join(chunks).strip(), 1200)
    exe = find_cli_executable(spec["binary"])
    if timed_out:
        raise AIProviderError(
            "Setting up {} timed out after 4 minutes. Check your internet connection and try again.".format(spec["displayName"]),
            kind="install_failed",
        )
    if rc != 0 and not exe:
        raise AIProviderError(
            "Failed to install {} (exit {}): {}".format(spec["displayName"], rc, output or "Unknown error"),
            kind="install_failed",
        )
    return {
        "ok": True,
        "provider": prov,
        "installed": bool(exe),
        "cliPath": exe or "",
        "output": output[-500:],
    }


def launch_cli_login(provider):
    """Open an interactive terminal running the vetted CLI login flow so the user signs in via browser OAuth."""
    prov = normalize_provider_id(provider)
    spec = CLI_SPECS.get(prov)
    if not spec:
        raise ValueError("Unsupported CLI provider: {}".format(provider))
    exe = find_cli_executable(spec["binary"])
    if not exe:
        raise AIProviderError(
            "{} is not installed yet. Click 'Install {}' first.".format(spec["displayName"], spec["displayName"]),
            kind="not_installed",
        )

    login_cmd = [exe] + list(spec.get("loginArgs") or [])
    sys_name = platform.system()
    if sys_name == "Windows":
        # Open a clean PowerShell window so interactive OAuth sign-in & browser redirect works reliably
        ps_args = " ".join("'{}'".format(a.replace("'", "''")) for a in login_cmd[1:])
        ps_cmd = "& '{}' {}".format(exe.replace("'", "''"), ps_args).strip()
        subprocess.Popen(
            ["powershell.exe", "-NoExit", "-NoProfile", "-Command", ps_cmd],
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
        )
    elif sys_name == "Darwin":
        quoted = " ".join('"{}"'.format(a.replace('"', '\\"')) for a in login_cmd)
        escaped = quoted.replace("\\", "\\\\").replace('"', '\\"')
        osa = 'tell application "Terminal"\n  activate\n  do script "{}"\nend tell'.format(escaped)
        subprocess.Popen(["osascript", "-e", osa])
    else:
        for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"):
            t_exe = shutil.which(term)
            if t_exe:
                flag = "--" if term == "gnome-terminal" else "-e"
                subprocess.Popen([t_exe, flag] + login_cmd)
                break
        else:
            raise AIProviderError(
                "Could not find a system terminal. Run '{}' in your terminal to sign in.".format(" ".join(login_cmd)),
                kind="no_terminal",
            )
    return {"ok": True, "provider": prov, "command": " ".join([spec["binary"]] + list(spec.get("loginArgs") or []))}


def resolve_provider_key(cfg, provider):
    saved = (cfg.get("keys", {}).get(provider) or "").strip()
    if saved:
        return saved, "saved"
    for env_name in AI_ENV_KEYS.get(provider, ()):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val, "env"
    return "", "none"


def _decode_jwt_claims(token):
    """Safely decode non-secret payload claims (email/name/plan) from a local id_token JWT."""
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    try:
        payload = token.split(".")[1]
        pad = "=" * (-len(payload) % 4)
        raw = base64.urlsafe_b64decode(payload + pad)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _format_plan_label(raw_plan):
    s = (raw_plan or "").strip().lower()
    if not s:
        return ""
    mapping = {
        "claude_pro": "Claude Pro",
        "claude_max": "Claude Max",
        "claude_team": "Claude Team",
        "claude_enterprise": "Claude Enterprise",
        "plus": "ChatGPT Plus",
        "pro": "ChatGPT Pro",
        "team": "ChatGPT Team",
        "enterprise": "ChatGPT Enterprise",
        "free": "Free",
    }
    return mapping.get(s, s.replace("_", " ").title())


def get_account_identity(provider, home_dir=None, appdata_dir=None):
    """Read non-secret local account metadata (email, display name, plan) for display in Accounts UI.

    Never reads, returns, or logs OAuth access tokens, refresh tokens, or API keys.
    """
    prov = normalize_provider_id(provider)
    home = Path(home_dir) if home_dir else Path.home()
    out = {"email": "", "name": "", "plan": "", "method": ""}

    try:
        if prov == "gemini":
            # 1. Antigravity desktop app storage (Windows APPDATA, macOS Application Support, Linux ~/.config)
            app_dirs = []
            if appdata_dir:
                app_dirs.append(Path(appdata_dir) / "Antigravity" / "app_storage.json")
            elif platform.system() == "Windows":
                ad = os.environ.get("APPDATA")
                if ad:
                    app_dirs.append(Path(ad) / "Antigravity" / "app_storage.json")
            elif platform.system() == "Darwin":
                app_dirs.append(home / "Library" / "Application Support" / "Antigravity" / "app_storage.json")
            else:
                xdg = os.environ.get("XDG_CONFIG_HOME")
                base = Path(xdg) if xdg else (home / ".config")
                app_dirs.append(base / "Antigravity" / "app_storage.json")

            for sp in app_dirs:
                try:
                    if sp.is_file():
                        data = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(data, dict):
                            email = (data.get("agy.onboarding.lastLoginUsername") or "").strip()
                            if email and "@" in email:
                                out["email"] = email
                                out["method"] = "Google / Antigravity"
                                return out
                except Exception:
                    pass

            # 2. Gemini CLI google_accounts.json / oauth_creds.json fallback
            ga_path = home / ".gemini" / "google_accounts.json"
            if ga_path.is_file():
                try:
                    ga = json.loads(ga_path.read_text(encoding="utf-8", errors="replace"))
                    active_email = (ga.get("active") or "").strip() if isinstance(ga, dict) else ""
                    if active_email and "@" in active_email:
                        out["email"] = active_email
                        out["method"] = "Google account"
                        return out
                except Exception:
                    pass

            oauth_path = home / ".gemini" / "oauth_creds.json"
            if oauth_path.is_file():
                try:
                    oa = json.loads(oauth_path.read_text(encoding="utf-8", errors="replace"))
                    claims = _decode_jwt_claims(oa.get("id_token") if isinstance(oa, dict) else "")
                    if claims.get("email"):
                        out["email"] = str(claims["email"]).strip()
                        out["name"] = str(claims.get("name") or "").strip()
                        out["method"] = "Google account"
                        return out
                except Exception:
                    pass

        elif prov == "claude":
            for cp in (home / ".claude.json", home / ".claude" / ".claude.json"):
                try:
                    if cp.is_file():
                        data = json.loads(cp.read_text(encoding="utf-8", errors="replace"))
                        acct = data.get("oauthAccount") if isinstance(data, dict) else None
                        if isinstance(acct, dict):
                            email = (acct.get("emailAddress") or "").strip()
                            name = (acct.get("displayName") or acct.get("fullName") or "").strip()
                            plan = _format_plan_label(acct.get("organizationType") or "")
                            if email or name:
                                out["email"] = email
                                out["name"] = name
                                out["plan"] = plan
                                out["method"] = "Anthropic account"
                                return out
                except Exception:
                    pass

        elif prov == "chatgpt":
            codex_auth = home / ".codex" / "auth.json"
            if codex_auth.is_file():
                try:
                    data = json.loads(codex_auth.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(data, dict):
                        tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
                        claims = _decode_jwt_claims(tokens.get("id_token") or data.get("id_token"))
                        email = str(claims.get("email") or "").strip()
                        name = str(claims.get("name") or "").strip()
                        auth_claim = claims.get("https://api.openai.com/auth")
                        raw_plan = auth_claim.get("chatgpt_plan_type", "") if isinstance(auth_claim, dict) else ""
                        if email or name:
                            out["email"] = email
                            out["name"] = name
                            out["plan"] = _format_plan_label(raw_plan)
                            out["method"] = "OpenAI account"
                            return out
                except Exception:
                    pass
    except Exception:
        pass

    return out


def has_local_account_credentials(provider):
    """Non-intrusive existence check for vendor OAuth session markers (never reads/exposes tokens)."""
    home = Path.home()
    try:
        if provider == "claude":
            return (home / ".claude" / ".credentials.json").is_file()
        if provider == "chatgpt":
            return (home / ".codex" / "auth.json").is_file()
        if provider == "gemini":
            return (
                (home / ".gemini" / "antigravity-cli" / "credentials.json").is_file()
                or (home / ".gemini" / "oauth_creds.json").is_file()
            )
    except OSError:
        return False
    return False


def is_account_connected(provider, cfg, cli_path):
    if not cli_path:
        return False
    connected_map = cfg.get("connectedAccounts") or {}
    return bool(connected_map.get(provider))


def mark_account_connected(config_path, provider, connected):
    prov = normalize_provider_id(provider)
    cfg = load_ai_config(config_path)
    cfg.setdefault("connectedAccounts", {})[prov] = bool(connected)
    if connected and prov in cfg.get("authModes", {}):
        cfg["authModes"][prov] = "subscription"
    if (cfg.get("models", {}).get(prov) or "").strip().lower() in ("default", "cli"):
        cfg["models"][prov] = ""
    write_secret_json(config_path, cfg)
    return cfg


def connect_account_flow(provider, config_path, on_progress=None, allow_install=False):
    """Single-click account sign-in: downloads connector with live progress only if user consented, checks session, or opens OAuth."""
    prov = normalize_provider_id(provider)
    spec = CLI_SPECS.get(prov)
    if not spec:
        raise ValueError("Unsupported AI provider: {}".format(provider))

    def _emit(stage, running=True, connected=False, error="", percent=0, detail="", downloading=False, indeterminate=False):
        if on_progress:
            on_progress({
                "provider": prov,
                "stage": stage,
                "detail": detail,
                "percent": percent,
                "downloading": downloading,
                "indeterminate": indeterminate,
                "running": running,
                "connected": connected,
                "error": error,
            })

    exe = find_cli_executable(spec["binary"])
    was_fresh_install = False
    if not exe:
        if not allow_install:
            raise AIProviderError(
                "Downloading {} requires your confirmation first.".format(spec.get("installerName") or spec["displayName"]),
                kind="install_consent_required",
            )
        was_fresh_install = True
        _emit(
            "Downloading {} (one-time setup)...".format(spec.get("installerName") or spec["vendorName"]),
            percent=6,
            detail="First-time setup downloads required components and can take 1–2 minutes.",
            downloading=True,
        )

        def _on_inst(ev):
            _emit(
                ev.get("stage") or "Downloading {} components...".format(spec["vendorName"]),
                percent=ev.get("percent", 12),
                detail=ev.get("detail") or "First-time setup downloads required components and can take 1–2 minutes.",
                downloading=True,
                indeterminate=bool(ev.get("indeterminate")),
            )

        res = install_ai_cli(prov, on_progress=_on_inst)
        exe = res.get("cliPath") or find_cli_executable(spec["binary"])
        if not exe:
            raise AIProviderError(
                "Could not finish {} setup automatically. Please try again.".format(spec["vendorName"]),
                kind="install_failed",
            )
        _emit(
            "{} setup complete. Preparing sign-in...".format(spec["vendorName"]),
            percent=86,
            detail="Almost ready — opening sign-in next.",
            downloading=False,
        )
    else:
        _emit(
            "Connecting to {}...".format(spec["displayName"]),
            percent=25,
            detail="First-time load/connecting can take a while.",
            indeterminate=True,
        )

    sub_kwargs = hidden_subprocess_kwargs()
    term_name = "PowerShell" if platform.system() == "Windows" else "Terminal"
    term_hint = "Finish signing in in the {} window that opened — if prompted with a code, paste it into {} and press Enter.".format(
        term_name, term_name
    )

    # Fast check: if this PC is already signed in (e.g. Google/Antigravity session), connect instantly!
    # Skip slow probe on a brand-new install with no local credentials so the user isn't stuck waiting.
    auth_check = list(spec.get("authCheckArgs") or [])
    has_existing_hint = has_local_account_credentials(prov) or bool(get_account_identity(prov).get("email"))
    if auth_check and (not was_fresh_install or has_existing_hint):
        _emit(
            "Checking your {} sign-in...".format(spec["accountLabel"]),
            percent=88 if was_fresh_install else 55,
            detail="First-time load/connecting can take a while.",
            indeterminate=True,
        )
        try:
            chk = subprocess.run(
                [exe] + auth_check,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                **sub_kwargs,
            )
            if chk.returncode == 0 and (chk.stdout or "").strip() and not AUTH_ERROR_PATTERN.search(chk.stdout or ""):
                mark_account_connected(config_path, prov, True)
                _emit("Connected to your {}!".format(spec["accountLabel"]), running=False, connected=True, percent=100)
                return {"ok": True, "provider": prov, "connected": True}
        except Exception:
            pass

    _emit(
        "Opening sign-in for your {}...".format(spec["accountLabel"]),
        percent=92,
        detail=term_hint if not spec.get("headlessOAuth") else "Complete sign-in in the browser window that opens. First-time connection can take a moment.",
        indeterminate=True,
    )
    if spec.get("headlessOAuth"):
        cmd = [exe] + list(spec.get("loginArgs") or [])
        t0 = time.time()
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            **sub_kwargs,
        )
        out = sanitize_diagnostic_text((proc.stdout or "").strip(), 400)
        if proc.returncode == 0:
            mark_account_connected(config_path, prov, True)
            _emit("Connected to your {}!".format(spec["accountLabel"]), running=False, connected=True, percent=100)
            return {"ok": True, "provider": prov, "connected": True}
        if (time.time() - t0) < 3.0 and re.search(r"(unknown command|unrecognized|tty|interactive)", out, re.I):
            launch_cli_login(prov)
            mark_account_connected(config_path, prov, True)
            _emit(term_hint, running=False, connected=True, percent=100)
            return {"ok": True, "provider": prov, "connected": True}
        raise AIProviderError(
            "Sign-in did not complete ({}). Please try again.".format(out or "cancelled"),
            kind="auth", auth_required=True,
        )

    launch_cli_login(prov)
    mark_account_connected(config_path, prov, True)
    _emit(term_hint, running=False, connected=True, percent=100)
    return {"ok": True, "provider": prov, "connected": True}


def disconnect_account(provider, config_path, clear_api_key=False):
    """Sign out of a connected personal account and optionally remove a saved API key."""
    prov = normalize_provider_id(provider)
    spec = CLI_SPECS.get(prov)
    if not spec:
        raise ValueError("Unsupported AI provider: {}".format(provider))
    exe = find_cli_executable(spec["binary"])
    logout_args = list(spec.get("logoutArgs") or [])
    if exe and logout_args and not clear_api_key:
        sub_kwargs = hidden_subprocess_kwargs()
        try:
            subprocess.run(
                [exe] + logout_args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
                **sub_kwargs,
            )
        except Exception:
            pass
    cfg = load_ai_config(config_path)
    if clear_api_key and prov in cfg.get("keys", {}):
        cfg["keys"][prov] = ""
        if cfg.get("authModes", {}).get(prov) == "apikey":
            cfg["authModes"][prov] = "subscription"
    else:
        cfg.setdefault("connectedAccounts", {})[prov] = False
    write_secret_json(config_path, cfg)
    return {"ok": True, "provider": prov, "connected": bool(cfg.get("connectedAccounts", {}).get(prov))}


def _clean_model_value(val):
    s = (val or "").strip()
    if s.lower() in ("default", "cli"):
        return ""
    return s


def load_ai_config(config_path):
    default = {
        "provider": "gemini",
        "autoApply": False,
        "appMode": "edit",
        "effort": "low",
        "fastMode": True,
        "connectedAccounts": {
            "gemini": False,
            "claude": False,
            "chatgpt": False,
        },
        "authModes": {
            "gemini": "subscription",
            "claude": "subscription",
            "chatgpt": "subscription",
        },
        "models": {
            "gemini": "",
            "claude": "",
            "chatgpt": "",
            "ollama": "qwen2.5-coder:7b",
        },
        "keys": {"claude": "", "chatgpt": "", "gemini": ""},
        "baseUrls": {
            "ollama": "http://127.0.0.1:11434",
            "chatgpt": "https://api.openai.com/v1",
            "claude": "https://api.anthropic.com",
        },
    }
    if config_path.is_file():
        try:
            saved = json.loads(config_path.read_text(encoding="utf-8"))
            raw_prov = saved.get("provider")
            if raw_prov in LEGACY_PROVIDER_MAP:
                canon, legacy_mode = LEGACY_PROVIDER_MAP[raw_prov]
                default["provider"] = canon
                default["authModes"][canon] = legacy_mode
            elif raw_prov in ALLOWED_PROVIDERS:
                default["provider"] = raw_prov

            if "autoApply" in saved:
                default["autoApply"] = bool(saved["autoApply"])
            if saved.get("appMode") in ALLOWED_APP_MODES:
                default["appMode"] = saved["appMode"]
                default["autoApply"] = (default["appMode"] == "auto")
            elif default["autoApply"]:
                default["appMode"] = "auto"
            if saved.get("effort") in ALLOWED_EFFORTS:
                default["effort"] = saved["effort"]
            if "fastMode" in saved:
                default["fastMode"] = bool(saved["fastMode"])
            if isinstance(saved.get("connectedAccounts"), dict):
                for k, v in saved["connectedAccounts"].items():
                    ck = normalize_provider_id(k)
                    if ck in default["connectedAccounts"] and k not in LEGACY_PROVIDER_MAP:
                        default["connectedAccounts"][ck] = bool(v)
                    elif ck in default["connectedAccounts"] and v:
                        default["connectedAccounts"][ck] = True
            if isinstance(saved.get("authModes"), dict):
                for k, v in saved["authModes"].items():
                    ck = normalize_provider_id(k)
                    if ck in default["authModes"] and v in ("subscription", "apikey") and k not in LEGACY_PROVIDER_MAP:
                        default["authModes"][ck] = v
            if isinstance(saved.get("models"), dict):
                # Load legacy entries first, then canonical keys, and NEVER let legacy "default"/"CLI" overwrite a model
                for k, v in saved["models"].items():
                    if not isinstance(v, str):
                        continue
                    ck = normalize_provider_id(k)
                    cleaned = _clean_model_value(v)
                    if ck in default["models"] and k in LEGACY_PROVIDER_MAP and cleaned:
                        default["models"][ck] = cleaned
                for k, v in saved["models"].items():
                    if not isinstance(v, str) or k in LEGACY_PROVIDER_MAP:
                        continue
                    if k in default["models"]:
                        default["models"][k] = _clean_model_value(v)
            if isinstance(saved.get("keys"), dict):
                for k, v in saved["keys"].items():
                    ck = normalize_provider_id(k)
                    if ck in default["keys"] and isinstance(v, str) and v.strip():
                        default["keys"][ck] = v.strip()
            if isinstance(saved.get("baseUrls"), dict):
                for k, v in saved["baseUrls"].items():
                    ck = normalize_provider_id(k)
                    if ck in default["baseUrls"] and isinstance(v, str) and v.strip():
                        default["baseUrls"][ck] = v.strip()
        except Exception:
            pass
    return default


def save_ai_config(config_path, updates):
    cfg = load_ai_config(config_path)
    raw_prov = updates.get("provider") or cfg.get("provider") or "gemini"
    prov = normalize_provider_id(raw_prov)
    if prov not in ALLOWED_PROVIDERS:
        raise ValueError("Unsupported AI provider: {}".format(raw_prov))
    cfg["provider"] = prov
    if "autoApply" in updates:
        cfg["autoApply"] = bool(updates["autoApply"])
        if "appMode" not in updates:
            cfg["appMode"] = "auto" if cfg["autoApply"] else ("ask" if cfg.get("appMode") == "ask" else "edit")
    if "appMode" in updates:
        mode_val = str(updates["appMode"] or "").strip().lower()
        if mode_val not in ALLOWED_APP_MODES:
            raise ValueError("Invalid appMode: {}".format(mode_val))
        cfg["appMode"] = mode_val
        cfg["autoApply"] = (mode_val == "auto")
    if "effort" in updates:
        eff_val = str(updates["effort"] or "").strip().lower()
        if eff_val not in ALLOWED_EFFORTS:
            raise ValueError("Invalid effort: {}".format(eff_val))
        cfg["effort"] = eff_val
    if "fastMode" in updates:
        cfg["fastMode"] = bool(updates["fastMode"])
    if "authMode" in updates and prov in cfg["authModes"]:
        mode = str(updates["authMode"] or "").strip().lower()
        if mode not in ("subscription", "apikey"):
            raise ValueError("Invalid authMode: {}".format(mode))
        cfg["authModes"][prov] = mode
    if "model" in updates and updates["model"] is not None:
        raw_model = str(updates["model"]).strip()
        cfg["models"][prov] = validate_model_id(raw_model) if raw_model else ""
    if "baseUrl" in updates and prov in cfg["baseUrls"]:
        raw_url = (updates["baseUrl"] or "").strip()
        cfg["baseUrls"][prov] = validate_provider_base_url(prov, raw_url) if raw_url else ""
    if "apiKey" in updates and prov in cfg["keys"]:
        key_val = (updates["apiKey"] or "").strip()
        if key_val or updates.get("clearKey"):
            cfg["keys"][prov] = key_val
            if key_val and "authMode" not in updates and prov in cfg["authModes"]:
                cfg["authModes"][prov] = "apikey"
    write_secret_json(config_path, cfg)
    return cfg


def probe_ollama_models(base_url="http://127.0.0.1:11434"):
    try:
        safe_base = validate_provider_base_url("ollama", base_url or "http://127.0.0.1:11434")
        if not safe_base:
            return []
        with urllib.request.urlopen(safe_base + "/api/tags", timeout=0.35) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return [m.get("name") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def parse_agy_models_output(raw_text):
    """Parse `agy models` tab-separated output into Antigravity model families with correlated effort tiers."""
    effort_order = {"low": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4, "neon": 0, "carbon": 1, "argon": 2}
    families = {}
    family_order = []
    flat = []

    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or "\t" not in s:
            continue
        model_id, display = s.split("\t", 1)
        model_id = model_id.strip()
        display = display.strip()
        if not model_id or not display:
            continue
        flat.append(model_id)
        m = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", display)
        if m:
            fam_name = m.group(1).strip()
            tier_label = m.group(2).strip()
            tier_key = tier_label.lower()
        else:
            fam_name = display
            tier_label = "Standard"
            tier_key = "medium"
        if fam_name not in families:
            families[fam_name] = {
                "family": fam_name,
                "subtitle": MODEL_FAMILY_SUBTITLES.get(fam_name, "Antigravity model"),
                "efforts": [],
            }
            family_order.append(fam_name)
        families[fam_name]["efforts"].append({
            "key": tier_key,
            "label": tier_label,
            "modelId": model_id,
        })

    catalog = []
    for fam_name in family_order:
        entry = families[fam_name]
        entry["efforts"].sort(key=lambda e: (effort_order.get(e["key"], 99), e["label"]))
        catalog.append(entry)
    return catalog, flat


def fetch_agy_models(force=False):
    """Fetch live model families & correlated effort levels from `agy models` silently (cached 10m)."""
    now = time.time()
    if not force and _LIVE_AGY_MODELS_CACHE["catalog"] and (now - _LIVE_AGY_MODELS_CACHE["ts"]) < 600:
        return list(_LIVE_AGY_MODELS_CACHE["catalog"]), list(_LIVE_AGY_MODELS_CACHE["flat"])
    exe = find_cli_executable("agy")
    if not exe:
        return [], []
    try:
        proc = subprocess.run(
            [exe, "models"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **hidden_subprocess_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout:
            catalog, flat = parse_agy_models_output(proc.stdout)
            if catalog:
                _LIVE_AGY_MODELS_CACHE.update({"ts": time.time(), "catalog": catalog, "flat": flat})
                return list(catalog), list(flat)
    except Exception:
        pass
    return list(_LIVE_AGY_MODELS_CACHE["catalog"]), list(_LIVE_AGY_MODELS_CACHE["flat"])


def get_model_catalog(provider, auth_mode="subscription", live_api_models=None, ollama_models=None):
    """Return structured model families & correlated effort tiers for the Claude-style composer picker."""
    prov = normalize_provider_id(provider)
    if prov == "gemini":
        if auth_mode == "subscription":
            if _LIVE_AGY_MODELS_CACHE["catalog"]:
                return list(_LIVE_AGY_MODELS_CACHE["catalog"])
            return list(DEFAULT_AGY_CATALOG)
        models = live_api_models or ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash", "gemini-3.8-pro"]
        out = []
        for m in models:
            is_pro = "pro" in m.lower()
            out.append({
                "family": m,
                "subtitle": "Gemini API (Pro)" if is_pro else "Gemini API (Fast)",
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": m},
                    {"key": "medium", "label": "Medium", "modelId": m},
                    {"key": "high", "label": "High", "modelId": m},
                ],
            })
        return out
    if prov == "claude":
        if auth_mode == "apikey" and live_api_models:
            out = []
            for m in live_api_models:
                ml = m.lower()
                is_haiku = "haiku" in ml
                efforts = [{"key": "low", "label": "Fast", "modelId": m}] if is_haiku else [
                    {"key": "low", "label": "Low", "modelId": m},
                    {"key": "medium", "label": "Medium", "modelId": m},
                    {"key": "high", "label": "High", "modelId": m},
                ]
                out.append({"family": m, "subtitle": "Claude API", "efforts": efforts})
            return out
        return [
            {
                "family": "Claude Sonnet 4",
                "subtitle": MODEL_FAMILY_SUBTITLES["Claude Sonnet 4"],
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": "claude-sonnet-4-20250514"},
                    {"key": "medium", "label": "Medium", "modelId": "claude-sonnet-4-20250514"},
                    {"key": "high", "label": "High", "modelId": "claude-sonnet-4-20250514"},
                ],
            },
            {
                "family": "Claude Opus 4",
                "subtitle": MODEL_FAMILY_SUBTITLES["Claude Opus 4"],
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": "claude-opus-4-20250514"},
                    {"key": "medium", "label": "Medium", "modelId": "claude-opus-4-20250514"},
                    {"key": "high", "label": "High", "modelId": "claude-opus-4-20250514"},
                    {"key": "xhigh", "label": "XHigh", "modelId": "claude-opus-4-20250514"},
                ],
            },
            {
                "family": "Claude 3.5 Haiku",
                "subtitle": MODEL_FAMILY_SUBTITLES["Claude 3.5 Haiku"],
                "efforts": [{"key": "low", "label": "Fast", "modelId": "claude-3-5-haiku-latest"}],
            },
        ]
    if prov == "chatgpt":
        if auth_mode == "apikey" and live_api_models:
            out = []
            for m in live_api_models:
                ml = m.lower()
                is_mini = "mini" in ml and not ml.startswith(("o1", "o3", "o4"))
                efforts = [{"key": "low", "label": "Fast", "modelId": m}] if is_mini else [
                    {"key": "low", "label": "Low", "modelId": m},
                    {"key": "medium", "label": "Medium", "modelId": m},
                    {"key": "high", "label": "High", "modelId": m},
                ]
                out.append({"family": m, "subtitle": "OpenAI API", "efforts": efforts})
            return out
        return [
            {
                "family": "GPT-4.1",
                "subtitle": MODEL_FAMILY_SUBTITLES["GPT-4.1"],
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": "gpt-4.1"},
                    {"key": "medium", "label": "Medium", "modelId": "gpt-4.1"},
                    {"key": "high", "label": "High", "modelId": "gpt-4.1"},
                ],
            },
            {
                "family": "GPT-4o",
                "subtitle": MODEL_FAMILY_SUBTITLES["GPT-4o"],
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": "gpt-4o"},
                    {"key": "medium", "label": "Medium", "modelId": "gpt-4o"},
                    {"key": "high", "label": "High", "modelId": "gpt-4o"},
                ],
            },
            {
                "family": "o3-mini",
                "subtitle": MODEL_FAMILY_SUBTITLES["o3-mini"],
                "efforts": [
                    {"key": "low", "label": "Low", "modelId": "o3-mini"},
                    {"key": "medium", "label": "Medium", "modelId": "o3-mini"},
                    {"key": "high", "label": "High", "modelId": "o3-mini"},
                ],
            },
            {
                "family": "GPT-4o Mini",
                "subtitle": MODEL_FAMILY_SUBTITLES["GPT-4o Mini"],
                "efforts": [{"key": "low", "label": "Fast", "modelId": "gpt-4o-mini"}],
            },
        ]
    if prov == "ollama":
        ms = ollama_models or AI_PROVIDER_MODELS["ollama"]
        return [
            {
                "family": m,
                "subtitle": "Local offline Ollama model",
                "efforts": [{"key": "medium", "label": "Local", "modelId": m}],
            }
            for m in ms
        ]
    return []


def fetch_live_claude_models(api_key, base_url="https://api.anthropic.com"):
    """Discover available Anthropic models for API-key users (best-effort, fast timeout)."""
    if not api_key:
        return []
    try:
        url = (base_url or "https://api.anthropic.com").rstrip("/") + "/v1/models"
        req = urllib.request.Request(
            url,
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
        )
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return [m["id"] for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")][:20]
    except Exception:
        return []


def fetch_live_openai_models(api_key, base_url="https://api.openai.com/v1"):
    """Discover available OpenAI chat models for API-key users (best-effort, fast timeout)."""
    if not api_key:
        return []
    try:
        url = (base_url or "https://api.openai.com/v1").rstrip("/") + "/models"
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + api_key})
        with urllib.request.urlopen(req, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        out = []
        for m in (data.get("data") or []):
            mid = m.get("id", "") if isinstance(m, dict) else ""
            if mid.startswith(("gpt-4", "gpt-5", "o1", "o3", "o4")) and not any(x in mid for x in ("audio", "realtime", "transcribe", "tts", "image", "search")):
                out.append(mid)
        return sorted(out, reverse=True)[:20]
    except Exception:
        return []


def prewarm_ollama_model(base_url, model):
    """Ask local Ollama to load the active model into memory ahead of the user's first prompt."""
    try:
        safe_base = validate_provider_base_url("ollama", base_url or "http://127.0.0.1:11434")
        mdl = validate_model_id(model) if model else "qwen2.5-coder:7b"
        payload = json.dumps({"model": mdl, "keep_alive": "10m"}).encode("utf-8")
        req = urllib.request.Request(
            safe_base + "/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read(256)
        return True
    except Exception:
        return False


def fetch_live_gemini_models(api_key, force=False):
    """Discover currently available Gemini generateContent models for API-key users."""
    if not api_key:
        return []
    kh = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    if not force and _LIVE_GEMINI_CACHE["key_hash"] == kh and (time.time() - _LIVE_GEMINI_CACHE["ts"]) < 300 and _LIVE_GEMINI_CACHE["models"]:
        return list(_LIVE_GEMINI_CACHE["models"])
    try:
        url = "https://generativelanguage.googleapis.com/v1beta/models?key=" + urllib.parse.quote(api_key)
        with urllib.request.urlopen(url, timeout=4.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        names = []
        excluded_tokens = ("embedding", "aqa", "image", "tts", "audio", "transcribe", "robotics")
        for m in data.get("models", []):
            methods = m.get("supportedGenerationMethods") or []
            raw_name = (m.get("name") or "").replace("models/", "")
            if "generateContent" in methods and raw_name.startswith("gemini-") and not any(t in raw_name for t in excluded_tokens):
                names.append(raw_name)

        def sort_key(n):
            ver_m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            ver = float(ver_m.group(1)) if ver_m else 0.0
            tier = 0 if ("flash" in n and "lite" not in n) else (1 if "flash-lite" in n else (2 if "pro" in n else 3))
            is_stable = 0 if ("preview" not in n and "exp" not in n) else 1
            return (tier, is_stable, -ver, n)

        names.sort(key=sort_key)
        out = names[:20]
        if out:
            _LIVE_GEMINI_CACHE.update({"key_hash": kh, "ts": time.time(), "models": list(out)})
        return out
    except Exception:
        return []


# --- Token-Efficient Context Builder & Surgical Patcher ---

def _extract_selection_window(cur_content, selection, radius_lines=25):
    """Return a focused ±radius_lines excerpt around selection to avoid sending huge full files."""
    if not selection or not selection.strip() or not cur_content:
        return None
    norm_doc = cur_content.replace("\r\n", "\n")
    norm_sel = selection.replace("\r\n", "\n")
    idx = norm_doc.find(norm_sel)
    if idx == -1:
        return None
    lines = norm_doc.splitlines()
    if len(lines) <= (radius_lines * 2 + 25):
        return None  # Small document — full file is already tiny
    start_line = norm_doc[:idx].count("\n")
    end_line = start_line + norm_sel.count("\n")
    win_start = max(0, start_line - radius_lines)
    win_end = min(len(lines), end_line + radius_lines + 1)
    excerpt = "\n".join(lines[win_start:win_end])
    return (win_start + 1, win_end, len(lines), excerpt)


def _compact_history_message(text, max_chars=900):
    """Strip giant fenced LaTeX dumps from older turns so multi-turn chat stays fast & cheap."""
    compact = re.sub(r"```[a-zA-Z0-9_-]*\n[\s\S]*?```", "[previous LaTeX edit omitted]", str(text or "")).strip()
    if len(compact) > max_chars:
        compact = compact[:max_chars].rstrip() + " ..."
    return compact


def build_ai_messages(rel_file, cur_content, prompt, selection="", errors=None, history=None, prev_content=None, context_meta=None):
    """Build compact, high-signal chat messages with incremental diff/unchanged caching across turns."""
    prompt_low = (prompt or "").lower()
    wants_whole_doc = any(kw in prompt_low for kw in WHOLE_DOC_KEYWORDS)
    has_history = bool(history)

    parts = ["Active file: {}".format(rel_file)]
    ctx_mode = "full"

    if prev_content is not None and not wants_whole_doc:
        if cur_content == prev_content:
            ctx_mode = "unchanged"
            parts.append("File status: unchanged since your previous turn (no re-send needed).")
            if selection:
                parts.append("User selected snippet:\n```latex\n{}\n```".format(selection))
        else:
            diff_lines = list(difflib.unified_diff(
                prev_content.splitlines(keepends=True),
                cur_content.splitlines(keepends=True),
                fromfile="previous",
                tofile="current",
                n=2,
            ))
            diff_txt = "".join(diff_lines)
            if diff_txt and len(diff_txt) < max(1200, int(len(cur_content) * 0.45)):
                ctx_mode = "diff"
                parts.append("File updated since last turn (changes only):\n```diff\n{}\n```".format(diff_txt.rstrip()))
                if selection:
                    parts.append("User selected snippet:\n```latex\n{}\n```".format(selection))
            else:
                ctx_mode = "full"
                parts.append("Current LaTeX content:\n```latex\n{}\n```".format(cur_content))
                if selection:
                    parts.append("User selected snippet:\n```latex\n{}\n```".format(selection))
    else:
        window = None if wants_whole_doc else _extract_selection_window(cur_content, selection)
        if window is not None:
            ctx_mode = "window"
            s_ln, e_ln, total_ln, excerpt = window
            parts.append(
                "Relevant file excerpt (lines {}-{} of {}):\n```latex\n{}\n```".format(
                    s_ln, e_ln, total_ln, excerpt
                )
            )
            parts.append("User selected snippet:\n```latex\n{}\n```".format(selection))
        else:
            ctx_mode = "full"
            parts.append("Current LaTeX content:\n```latex\n{}\n```".format(cur_content))
            if selection:
                parts.append("User selected snippet:\n```latex\n{}\n```".format(selection))

    if context_meta is not None:
        context_meta["contextMode"] = ctx_mode

    if errors:
        err_lines = [
            "L{}: {}".format(e.get("line") or "?", (e.get("message") or "").strip()[:180])
            for e in errors[:5]
        ]
        parts.append("Latest compile errors:\n- " + "\n- ".join(err_lines))

    parts.append("User request:\n" + prompt)

    msgs = []
    for h in (history or [])[-6:]:
        role = h.get("role")
        content = h.get("content")
        if role in ("user", "assistant") and content:
            msgs.append({"role": role, "content": _compact_history_message(content)})
    msgs.append({"role": "user", "content": "\n\n".join(parts)})
    return msgs


def apply_latex_proposal(cur_content, reply_text):
    """Apply compact ```latex-patch``` SEARCH/REPLACE hunks or full ```latex-replace``` fallback."""
    patch_blocks = re.findall(r"```latex-patch\s*\r?\n(.*?)```", reply_text, re.DOTALL)
    if patch_blocks:
        updated = cur_content.replace("\r\n", "\n")
        applied_count = 0
        for block in patch_blocks:
            hunks = re.findall(
                r"<{4,}\s*SEARCH\s*\r?\n(.*?)\r?\n={4,}\s*\r?\n(.*?)\r?\n>{4,}\s*REPLACE",
                block,
                re.DOTALL,
            )
            for search_txt, replace_txt in hunks:
                s_norm = search_txt.replace("\r\n", "\n")
                r_norm = replace_txt.replace("\r\n", "\n")
                if s_norm in updated:
                    updated = updated.replace(s_norm, r_norm, 1)
                    applied_count += 1
                else:
                    s_lines = [ln.rstrip() for ln in s_norm.splitlines()]
                    u_lines = updated.splitlines()
                    n_s = len(s_lines)
                    found_idx = -1
                    for idx in range(0, len(u_lines) - n_s + 1):
                        if all(u_lines[idx + k].rstrip() == s_lines[k] for k in range(n_s)):
                            found_idx = idx
                            break
                    if found_idx != -1:
                        u_lines[found_idx:found_idx + n_s] = r_norm.splitlines()
                        updated = "\n".join(u_lines) + ("\n" if updated.endswith("\n") else "")
                        applied_count += 1
        if applied_count > 0:
            if "\r\n" in cur_content:
                updated = updated.replace("\n", "\r\n")
            diff_text = "".join(difflib.unified_diff(
                cur_content.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile="current",
                tofile="AI proposed",
                n=3,
            ))
            clean_reply = re.sub(r"```latex-patch\s*\r?\n.*?```", "", reply_text, flags=re.DOTALL).strip()
            if not clean_reply:
                clean_reply = "Prepared {} surgical LaTeX edit{} — review the diff below.".format(
                    applied_count, "" if applied_count == 1 else "s"
                )
            return updated, diff_text, clean_reply

    m = re.search(r"```latex-replace\s*\r?\n(.*?)```", reply_text, re.DOTALL)
    if m:
        proposed = m.group(1)
        diff_text = "".join(difflib.unified_diff(
            cur_content.splitlines(keepends=True),
            proposed.splitlines(keepends=True),
            fromfile="current",
            tofile="AI proposed",
            n=3,
        ))
        clean_reply = re.sub(r"```latex-replace\s*\r?\n.*?```", "", reply_text, flags=re.DOTALL).strip()
        if not clean_reply:
            clean_reply = "Updated the LaTeX document — see the diff below."
        return proposed, diff_text, clean_reply

    return None, "", reply_text


def extract_http_error_message(he):
    try:
        raw_err = he.read().decode("utf-8", errors="replace")
        try:
            parsed_err = json.loads(raw_err)
            if isinstance(parsed_err, dict):
                err_obj = parsed_err.get("error")
                if isinstance(err_obj, dict) and err_obj.get("message"):
                    return sanitize_diagnostic_text(err_obj["message"], 380).strip()
                if parsed_err.get("message"):
                    return sanitize_diagnostic_text(parsed_err["message"], 380).strip()
        except Exception:
            pass
        return sanitize_diagnostic_text(raw_err, 360).strip()
    except Exception:
        return sanitize_diagnostic_text(str(he.reason or ""), 200)


def _format_http_error(provider_label, he):
    detail = extract_http_error_message(he)
    if he.code in (401, 403):
        return AIProviderError(
            "{} authentication failed (HTTP {}): {}. Sign in again or verify your API key.".format(
                provider_label, he.code, detail or "Unauthorized"
            ),
            kind="auth", status_code=he.code, auth_required=True,
        )
    if he.code == 429:
        return AIProviderError(
            "{} rate limit / quota reached (HTTP 429): {}. Wait for your account quota to reset, upgrade your plan, or switch accounts.".format(
                provider_label, detail or "Quota exceeded"
            ),
            kind="quota", status_code=429,
        )
    if he.code == 404:
        return AIProviderError(
            "{} model not found (HTTP 404): {}. Pick an available model in the dropdown.".format(
                provider_label, detail or "Not found"
            ),
            kind="not_found", status_code=404,
        )
    if he.code in (503, 529):
        return AIProviderError(
            "{} is temporarily busy (HTTP {}): {}. Try again shortly or switch providers.".format(
                provider_label, he.code, detail or "Service unavailable"
            ),
            kind="overloaded", status_code=he.code,
        )
    return AIProviderError(
        "{} returned HTTP {}: {}".format(provider_label, he.code, detail or "Request failed"),
        kind="http_error", status_code=he.code,
    )


# --- Subscription CLI Live Streaming Engine ---

def build_cli_invocation(provider, exe, model="", prompt_text="", effort="low", thread_id=""):
    """Construct safe, non-interactive streaming connector arguments with effort parity across vendors."""
    mdl = validate_model_id(model) if model else ""
    eff = effort if effort in ALLOWED_EFFORTS else "low"
    if provider == "gemini":
        # Google's agy binary takes the prompt via -p (keep safely under Windows' 32KB command-line cap)
        arg_prompt = prompt_text if len(prompt_text) <= 24000 else (
            prompt_text[:23500] + "\n\n[Note: file excerpt truncated to fit command limit; focus on the lines above.]"
        )
        cmd = [
            exe,
            "-p", arg_prompt,
            "--output-format", "stream-json",
            "--effort", eff,
            "--disable-slash-commands",
        ]
        if mdl:
            cmd.extend(["--model", mdl])
        return cmd, False
    if provider == "claude":
        cmd = [
            exe,
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
        ]
        if mdl:
            cmd.extend(["--model", mdl])
        claude_eff = "max" if eff == "xhigh" else eff
        if claude_eff in ("low", "medium", "high", "max"):
            cmd.extend(["--effort", claude_eff])
        return cmd, True
    if provider == "chatgpt":
        safe_tid = re.sub(r"[^a-zA-Z0-9._-]", "", str(thread_id or ""))[:120]
        if safe_tid:
            cmd = [exe, "exec", "resume", safe_tid, "--json", "-"]
        else:
            cmd = [exe, "exec", "--json", "-"]
        if mdl:
            cmd.extend(["--model", mdl])
        cmd.extend(["-c", "model_reasoning_effort=" + eff])
        return cmd, True
    raise ValueError("Unsupported connector provider: {}".format(provider))


def parse_cli_stream_line(provider, raw_line, parser_state):
    """Extract incremental text delta (or raise AIProviderError) from one NDJSON/text stdout line.

    parser_state tracks: {"streamed": bool, "last_full": str, "model": str}
    """
    line = (raw_line or "").strip()
    if not line:
        return ""
    if not line.startswith("{"):
        parser_state["streamed"] = True
        return raw_line

    try:
        obj = json.loads(line)
    except Exception:
        return ""

    if not isinstance(obj, dict):
        return ""

    # 1. Google agy native stream-json schema: {"event": "step_update"|"result", ...}
    ev_name = str(obj.get("event") or "")
    if ev_name == "step_update":
        su = obj.get("step_update") or {}
        if su.get("step_type") == "agent_response":
            delta = su.get("text_delta") or ""
            if isinstance(delta, str) and delta:
                parser_state["streamed"] = True
                return delta
        return ""
    if ev_name == "result":
        res_obj = obj.get("result") or {}
        if str(res_obj.get("status") or "").upper() == "ERROR" or res_obj.get("error"):
            clean = sanitize_diagnostic_text(str(res_obj.get("error") or "Gemini request failed"), 360)
            raise AIProviderError(
                clean,
                kind="auth" if AUTH_ERROR_PATTERN.search(clean) else "cli_error",
                auth_required=bool(AUTH_ERROR_PATTERN.search(clean)),
            )
        if not parser_state.get("streamed"):
            resp_txt = res_obj.get("response") or ""
            if isinstance(resp_txt, str) and resp_txt:
                parser_state["streamed"] = True
                return resp_txt
        return ""
    if ev_name == "init":
        return ""

    etype = str(obj.get("type") or "")

    # Capture active model & Codex thread metadata if reported by init/thread.started events
    if obj.get("model") and isinstance(obj.get("model"), str):
        parser_state["model"] = obj["model"]
    elif isinstance(obj.get("message"), dict) and obj["message"].get("model"):
        parser_state["model"] = str(obj["message"]["model"])
    if etype == "thread.started" and isinstance(obj.get("thread_id"), str) and obj["thread_id"]:
        parser_state["thread_id"] = obj["thread_id"]

    # Structured error events
    if etype in ("error", "turn.failed") or (etype == "result" and obj.get("is_error")):
        err_msg = (
            obj.get("message")
            or (obj.get("error", {}).get("message") if isinstance(obj.get("error"), dict) else obj.get("error"))
            or obj.get("result")
            or "Provider error"
        )
        clean = sanitize_diagnostic_text(str(err_msg), 360)
        raise AIProviderError(
            clean,
            kind="auth" if AUTH_ERROR_PATTERN.search(clean) else "cli_error",
            auth_required=bool(AUTH_ERROR_PATTERN.search(clean)),
        )

    # 2. Claude Code stream-json (Anthropic stream_event + assistant message)
    if etype == "stream_event":
        ev = obj.get("event") or {}
        if ev.get("type") == "content_block_delta":
            delta = ev.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                parser_state["streamed"] = True
                return delta["text"]
        return ""

    if etype == "assistant" and isinstance(obj.get("message"), dict):
        if parser_state.get("streamed"):
            return ""
        blocks = obj["message"].get("content") or []
        txt = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        if txt:
            parser_state["streamed"] = True
            return txt
        return ""

    # 3. Gemini CLI / generic message delta events
    if etype == "message":
        role = (obj.get("role") or "assistant").lower()
        if role not in ("assistant", "model"):
            return ""
        if isinstance(obj.get("delta"), str) and obj["delta"]:
            parser_state["streamed"] = True
            return obj["delta"]
        content = obj.get("content")
        if isinstance(content, str) and content:
            prev = parser_state.get("last_full", "")
            delta = content[len(prev):] if content.startswith(prev) else content
            parser_state["last_full"] = content
            if delta:
                parser_state["streamed"] = True
            return delta
        return ""

    # 4. OpenAI Codex exec --json (item.updated / item.completed with item.type == agent_message)
    if etype in ("item.updated", "item.completed"):
        item = obj.get("item") or {}
        if item.get("type") in ("agent_message", "message"):
            full_txt = item.get("text") or ""
            if isinstance(full_txt, str) and full_txt:
                prev = parser_state.get("last_full", "")
                delta = full_txt[len(prev):] if full_txt.startswith(prev) else ("" if parser_state.get("streamed") else full_txt)
                parser_state["last_full"] = full_txt
                if delta:
                    parser_state["streamed"] = True
                return delta
        return ""

    if isinstance(obj.get("delta"), str) and obj["delta"]:
        parser_state["streamed"] = True
        return obj["delta"]
    if isinstance(obj.get("text"), str) and obj["text"] and etype in ("text", "delta", "content", "assistant_delta", "chunk"):
        parser_state["streamed"] = True
        return obj["text"]
    if etype in ("result", "done", "final") and not parser_state.get("streamed"):
        res_txt = obj.get("response") or obj.get("result") or ""
        if isinstance(res_txt, str) and res_txt:
            parser_state["streamed"] = True
            return res_txt
    return ""


def _format_cli_prompt(messages, system_prompt):
    blocks = ["[SYSTEM INSTRUCTIONS]\n" + system_prompt.strip()]
    for m in messages:
        blocks.append("[{}]\n{}".format(m["role"].upper(), m["content"]))
    return "\n\n".join(blocks) + "\n"


class WarmSessionManager:
    """Unified background warmup & persistent multi-turn session manager across ALL providers.

    - Gemini (`agy`): persistent hidden `--input-format stream-json --output-format stream-json` worker.
    - Claude (`claude`): persistent hidden `--print --input-format stream-json --output-format stream-json` worker.
    - ChatGPT (`codex`): pre-warms binary/cache on open and chains multi-turn `codex exec resume <thread_id>`.
    - Ollama: pre-loads the active local model into memory via `/api/generate` (`keep_alive`).
    - API-Key providers (Gemini/Claude/ChatGPT): pre-fetches live models & warms endpoint caches.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._procs = {}       # provider -> subprocess.Popen (persistent workers for gemini/claude)
        self._keys = {}        # provider -> (model, effort, cwd_str, chat_session_id)
        self._turns = {}       # provider -> int completed turns on current session
        self._models = {}      # provider -> resolved active model string
        self._stderrs = {}     # provider -> list[str]
        self._codex_threads = {}  # (model, effort, cwd_str, chat_session_id) -> thread_id
        self._warm_ready = {}  # provider -> float timestamp of last warmup

    def is_warm(self, provider=None, model=None, effort=None, cwd=None, chat_session_id=None):
        with self._lock:
            if provider is None:
                return any(self._is_provider_warm_locked(p) for p in ALLOWED_PROVIDERS)
            prov = normalize_provider_id(provider)
            if not self._is_provider_warm_locked(prov):
                return False
            if model is None and effort is None and cwd is None and chat_session_id is None:
                return True
            want = (model or "", effort or "low", str(cwd) if cwd else "", str(chat_session_id or ""))
            if prov in ("gemini", "claude"):
                return self._keys.get(prov) == want
            return True

    def _is_provider_warm_locked(self, prov):
        if prov in ("gemini", "claude"):
            proc = self._procs.get(prov)
            if proc and proc.poll() is None:
                return True
        ts = self._warm_ready.get(prov, 0.0)
        return bool(ts and (time.time() - ts) < 600)

    def has_prior_turns(self, provider="gemini", model="", effort="low", cwd=None, chat_session_id=""):
        prov = normalize_provider_id(provider)
        with self._lock:
            want = (model or "", effort or "low", str(cwd) if cwd else "", str(chat_session_id or ""))
            if prov in ("gemini", "claude"):
                proc = self._procs.get(prov)
                return bool(proc and proc.poll() is None and self._keys.get(prov) == want and self._turns.get(prov, 0) > 0)
            if prov == "chatgpt":
                return want in self._codex_threads
            return False

    def _close_provider_locked(self, prov):
        proc = self._procs.pop(prov, None)
        self._keys.pop(prov, None)
        self._turns.pop(prov, None)
        self._stderrs.pop(prov, None)
        self._warm_ready.pop(prov, None)
        if prov == "chatgpt":
            self._codex_threads.clear()
        if proc:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def close(self, provider=None):
        with self._lock:
            if provider:
                self._close_provider_locked(normalize_provider_id(provider))
            else:
                for p in list(set(list(self._procs.keys()) + list(self._warm_ready.keys()) + ["chatgpt"])):
                    self._close_provider_locked(p)

    def _drain_stderr(self, stream, buf_ref):
        try:
            for ln in stream:
                if ln:
                    buf_ref.append(ln.strip())
                    if len(buf_ref) > 20:
                        del buf_ref[:-20]
        except Exception:
            pass

    def _ensure_persistent_locked(self, prov, model="", effort="low", cwd=None, chat_session_id="", timeout=25):
        mdl = validate_model_id(model) if model else ""
        eff = effort if effort in ALLOWED_EFFORTS else "low"
        cwd_str = str(cwd) if (cwd and Path(cwd).is_dir()) else ""
        want = (mdl, eff, cwd_str, str(chat_session_id or ""))
        cur = self._procs.get(prov)
        if cur and cur.poll() is None and self._keys.get(prov) == want:
            return True

        self._close_provider_locked(prov)
        spec = CLI_SPECS[prov]
        exe = find_cli_executable(spec["binary"])
        if not exe:
            raise AIProviderError(
                "You're not signed in to {} yet. Click '{}' to connect your {}.".format(
                    spec["displayName"], spec["buttonLabel"], spec["accountLabel"]
                ),
                kind="auth", auth_required=True,
            )

        if prov == "gemini":
            cmd = [
                exe,
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--disable-slash-commands",
            ]
            if mdl:
                cmd.extend(["--model", mdl])
        elif prov == "claude":
            cmd = [
                exe,
                "--print",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--verbose",
                "--include-partial-messages",
            ]
            if mdl:
                cmd.extend(["--model", mdl])
            claude_eff = "max" if eff == "xhigh" else eff
            if claude_eff in ("low", "medium", "high", "max"):
                cmd.extend(["--effort", claude_eff])
        else:
            raise ValueError("Not a persistent stream-json CLI provider: {}".format(prov))

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd_str or None,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **hidden_subprocess_kwargs(),
        )
        stderr_buf = []
        if proc.stderr:
            threading.Thread(target=self._drain_stderr, args=(proc.stderr, stderr_buf), daemon=True).start()

        active_mdl = mdl or "Account Default"
        if prov == "gemini":
            # agy immediately emits an `init` event once connected & ready
            init_line = ""
            init_err = []

            def _read_init():
                nonlocal init_line
                try:
                    assert proc.stdout is not None
                    init_line = proc.stdout.readline()
                except Exception as e:
                    init_err.append(str(e))

            t = threading.Thread(target=_read_init, daemon=True)
            t.start()
            t.join(timeout=timeout)
            if t.is_alive() or not init_line:
                try:
                    proc.kill()
                except Exception:
                    pass
                err_txt = sanitize_diagnostic_text(" ".join(stderr_buf[-5:]) or (init_err[0] if init_err else "Warmup timed out"), 320)
                needs_auth = bool(AUTH_ERROR_PATTERN.search(err_txt))
                raise AIProviderError(
                    "{} connector failed to start: {}".format(spec["displayName"], err_txt),
                    kind="auth" if needs_auth else "cli_error",
                    auth_required=needs_auth,
                )
            try:
                init_obj = json.loads(init_line)
                if isinstance(init_obj, dict):
                    im = (init_obj.get("init") or {}).get("model")
                    if isinstance(im, str) and im:
                        active_mdl = im
            except Exception:
                pass
        else:
            # Claude emits `init` upon receiving the first message; give runtime a brief settle check
            time.sleep(0.35)
            if proc.poll() is not None:
                err_txt = sanitize_diagnostic_text(" ".join(stderr_buf[-5:]) or "Exited immediately", 320)
                needs_auth = bool(AUTH_ERROR_PATTERN.search(err_txt))
                raise AIProviderError(
                    "{} connector failed to start: {}".format(spec["displayName"], err_txt),
                    kind="auth" if needs_auth else "cli_error",
                    auth_required=needs_auth,
                )

        self._procs[prov] = proc
        self._keys[prov] = want
        self._turns[prov] = 0
        self._models[prov] = active_mdl
        self._stderrs[prov] = stderr_buf
        self._warm_ready[prov] = time.time()
        return False

    def warmup_provider(self, provider, cfg, model="", effort=None, cwd=None, chat_session_id="", force_models=False):
        """Warm up ANY provider (Gemini, Claude, ChatGPT, or Ollama — subscription or API key)."""
        prov = normalize_provider_id(provider)
        auth_mode = (cfg.get("authModes") or {}).get(prov, "subscription")
        mdl = model or (cfg.get("models") or {}).get(prov, "")
        raw_eff = (effort or cfg.get("effort") or "low").strip().lower()
        eff = raw_eff if raw_eff in ALLOWED_EFFORTS else "low"
        base_url = (cfg.get("baseUrls") or {}).get(prov, "")

        if prov == "ollama":
            models = probe_ollama_models(base_url or "http://127.0.0.1:11434")
            target_mdl = mdl or (models[0] if models else "")
            preloaded = prewarm_ollama_model(base_url, target_mdl) if target_mdl else False
            with self._lock:
                if models:
                    self._warm_ready["ollama"] = time.time()
            return {"warm": bool(models), "reused": False, "preloaded": preloaded, "models": models}

        if auth_mode == "apikey":
            api_key, _ = resolve_provider_key(cfg, prov)
            if not api_key:
                return {"warm": False, "reused": False, "models": []}
            live = []
            if prov == "gemini":
                live = fetch_live_gemini_models(api_key, force=force_models)
            elif prov == "claude":
                live = fetch_live_claude_models(api_key, base_url=base_url)
            elif prov == "chatgpt":
                live = fetch_live_openai_models(api_key, base_url=base_url)
            with self._lock:
                self._warm_ready[prov] = time.time()
            return {"warm": True, "reused": False, "models": live}

        # Subscription CLI warmup
        if prov in ("gemini", "claude"):
            extra_err = []
            if prov == "gemini":
                t_m = threading.Thread(target=lambda: fetch_agy_models(force=force_models), daemon=True)
                t_m.start()
            with self._lock:
                reused = self._ensure_persistent_locked(
                    prov, model=mdl, effort=eff, cwd=cwd, chat_session_id=chat_session_id, timeout=25,
                )
            if prov == "gemini":
                t_m.join(timeout=15)
            return {"warm": True, "reused": reused, "model": self._models.get(prov, mdl), "warnings": extra_err}

        if prov == "chatgpt":
            exe = find_cli_executable("codex")
            if not exe:
                return {"warm": False, "reused": False}
            try:
                subprocess.run(
                    [exe, "--version"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    **hidden_subprocess_kwargs(),
                )
            except Exception:
                pass
            with self._lock:
                self._warm_ready["chatgpt"] = time.time()
            return {"warm": True, "reused": False, "model": mdl or "Account Default"}

        return {"warm": False, "reused": False}

    def warmup(self, model="", cwd=None, chat_session_id="", timeout=25, provider="gemini", effort="low"):
        """Direct persistent worker warmup helper (backwards-compatible with PersistentAgySession)."""
        prov = normalize_provider_id(provider)
        with self._lock:
            reused = self._ensure_persistent_locked(
                prov, model=model, effort=effort, cwd=cwd, chat_session_id=chat_session_id, timeout=timeout,
            )
            return {"warm": True, "reused": reused, "model": self._models.get(prov, model)}

    def send_turn(self, prompt_text, provider="gemini", model="", effort="low", cwd=None, chat_session_id="", on_delta=None, timeout=150, meta_out=None):
        """Run one streaming turn over a persistent worker (Gemini/Claude) or resumed Codex thread (ChatGPT)."""
        prov = normalize_provider_id(provider)
        spec = CLI_SPECS[prov]
        eff = effort if effort in ALLOWED_EFFORTS else "low"

        if prov == "chatgpt":
            exe = find_cli_executable("codex")
            if not exe:
                raise AIProviderError(
                    "You're not signed in to ChatGPT yet. Click 'Sign in with OpenAI' to connect your OpenAI account.",
                    kind="auth", auth_required=True,
                )
            cwd_str = str(cwd) if (cwd and Path(cwd).is_dir()) else ""
            key = (model or "", eff, cwd_str, str(chat_session_id or ""))
            with self._lock:
                tid = self._codex_threads.get(key, "")
            cmd, _ = build_cli_invocation("chatgpt", exe, model=model, prompt_text=prompt_text, effort=eff, thread_id=tid)
            parser_state = {"streamed": False, "last_full": "", "model": model or "Account Default", "thread_id": tid}
            full_text = _run_oneshot_cli("chatgpt", cmd, True, prompt_text, cwd_str or None, timeout, on_delta, parser_state)
            new_tid = parser_state.get("thread_id") or tid
            with self._lock:
                if new_tid:
                    self._codex_threads[key] = new_tid
                self._warm_ready["chatgpt"] = time.time()
            if meta_out is not None:
                meta_out["model"] = parser_state.get("model") or model or "Subscription"
                meta_out["authMode"] = "subscription"
                meta_out["warmSession"] = bool(tid)
            return full_text

        with self._lock:
            self._ensure_persistent_locked(prov, model=model, effort=eff, cwd=cwd, chat_session_id=chat_session_id, timeout=25)
            proc = self._procs.get(prov)
            assert proc is not None and proc.stdin is not None and proc.stdout is not None

            if prov == "gemini":
                payload_line = json.dumps({"event": "user", "message": {"content": prompt_text}}) + "\n"
            else:  # claude stream-json input envelope
                payload_line = json.dumps({"type": "user", "message": {"role": "user", "content": prompt_text}}) + "\n"

            try:
                proc.stdin.write(payload_line)
                proc.stdin.flush()
            except OSError as exc:
                self._close_provider_locked(prov)
                raise AIProviderError("{} session reset unexpectedly ({}). Please resend.".format(spec["displayName"], exc), kind="cli_error")

            parser_state = {"streamed": False, "last_full": "", "model": self._models.get(prov) or model or "Account Default"}
            buf = []
            start_ts = time.time()
            got_result = False

            try:
                while True:
                    if (time.time() - start_ts) > timeout:
                        self._close_provider_locked(prov)
                        raise AIProviderError("{} timed out after {}s.".format(spec["displayName"], timeout), kind="timeout")
                    raw_line = proc.stdout.readline()
                    if not raw_line:
                        break
                    line_s = raw_line.strip()
                    if not line_s:
                        continue
                    delta = parse_cli_stream_line(prov, raw_line, parser_state)
                    if delta:
                        buf.append(delta)
                        if on_delta:
                            on_delta(delta)
                    try:
                        obj = json.loads(line_s)
                        if isinstance(obj, dict) and (obj.get("event") == "result" or obj.get("type") == "result"):
                            got_result = True
                            break
                    except Exception:
                        pass
            except AIProviderError:
                self._close_provider_locked(prov)
                raise
            except Exception:
                self._close_provider_locked(prov)
                raise

            full_text = "".join(buf).strip()
            if not got_result and not full_text:
                err_txt = sanitize_diagnostic_text(" ".join((self._stderrs.get(prov) or [])[-5:]) or "Session closed unexpectedly", 320)
                self._close_provider_locked(prov)
                needs_auth = bool(AUTH_ERROR_PATTERN.search(err_txt))
                raise AIProviderError(
                    "{} error: {}".format(spec["displayName"], err_txt),
                    kind="auth" if needs_auth else "cli_error",
                    auth_required=needs_auth,
                )

            self._turns[prov] = self._turns.get(prov, 0) + 1
            self._warm_ready[prov] = time.time()
            if meta_out is not None:
                meta_out["model"] = parser_state.get("model") or self._models.get(prov) or model or "Account Default"
                meta_out["authMode"] = "subscription"
                meta_out["warmSession"] = True
            return full_text


# Backwards-compatible alias
PersistentAgySession = WarmSessionManager


def _run_oneshot_cli(provider, cmd, uses_stdin, prompt_payload, run_cwd, timeout, on_delta, parser_state):
    spec = CLI_SPECS[provider]
    sub_kwargs = hidden_subprocess_kwargs()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if uses_stdin else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=run_cwd,
        encoding="utf-8",
        errors="replace",
        **sub_kwargs,
    )
    if uses_stdin and proc.stdin:
        try:
            proc.stdin.write(prompt_payload)
            proc.stdin.close()
        except OSError:
            pass
    buf = []
    start_ts = time.time()
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if (time.time() - start_ts) > timeout:
                proc.kill()
                raise AIProviderError("{} timed out after {}s.".format(spec["displayName"], timeout), kind="timeout")
            delta = parse_cli_stream_line(provider, raw_line, parser_state)
            if delta:
                buf.append(delta)
                if on_delta:
                    on_delta(delta)
        stderr_txt = proc.stderr.read() if proc.stderr else ""
        rc = proc.wait(timeout=10)
    except AIProviderError:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        raise
    full_text = "".join(buf).strip()
    if rc != 0 and not full_text:
        clean_err = sanitize_diagnostic_text((stderr_txt or "Exited with code {}".format(rc)).strip(), 380)
        needs_auth = bool(AUTH_ERROR_PATTERN.search(clean_err))
        if needs_auth:
            raise AIProviderError(
                "{} needs you to sign in to your {}. Click 'Sign In' below. ({})".format(
                    spec["displayName"], spec["accountLabel"], clean_err[:180]
                ),
                kind="auth", auth_required=True,
            )
        raise AIProviderError("{} error: {}".format(spec["displayName"], clean_err), kind="cli_error")
    return full_text


def stream_cli_provider(provider, model, messages, system_prompt, on_delta, cwd=None, timeout=150, meta_out=None, effort="low"):
    """Invoke a subscription-backed vendor connector and stream NDJSON deltas in real time."""
    spec = CLI_SPECS.get(provider)
    if not spec:
        raise ValueError("Unsupported connector provider: {}".format(provider))
    exe = find_cli_executable(spec["binary"])
    if not exe:
        raise AIProviderError(
            "You're not signed in to {} yet. Click '{}' to connect your {}.".format(
                spec["displayName"], spec["buttonLabel"], spec["accountLabel"]
            ),
            kind="auth", auth_required=True,
        )

    prompt_payload = _format_cli_prompt(messages, system_prompt)
    cmd, uses_stdin = build_cli_invocation(provider, exe, model=model, prompt_text=prompt_payload, effort=effort)
    run_cwd = str(cwd) if cwd and Path(cwd).is_dir() else None
    parser_state = {"streamed": False, "last_full": "", "model": model or "Account Default"}
    full_text = _run_oneshot_cli(provider, cmd, uses_stdin, prompt_payload, run_cwd, timeout, on_delta, parser_state)
    if meta_out is not None:
        meta_out["model"] = parser_state.get("model") or model or "Subscription"
        meta_out["authMode"] = "subscription"
    return full_text


# --- Direct API Providers (Honest, Fail-Fast, No Multi-Model Retry Storms) ---

def _gemini_payload_bytes(messages, system_prompt, fast_mode=True, include_thinking=True, effort="low"):
    contents = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    gen_cfg = {"temperature": 0.25}
    if include_thinking:
        eff = effort if effort in ALLOWED_EFFORTS else ("low" if fast_mode else "medium")
        if eff == "low" and fast_mode:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif eff == "medium":
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 1024}
        elif eff == "high":
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 4096}
    return json.dumps({
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": gen_cfg,
    }).encode("utf-8")


def _call_gemini_api(api_key, model, messages, system_prompt, fast_mode, timeout, on_delta=None, meta_out=None, effort="low"):
    if not api_key:
        raise AIProviderError(
            "Gemini API key is not set — sign in with your Google Account (Subscription) or paste a Gemini API key.",
            kind="auth", auth_required=True,
        )
    mdl = _clean_model_value(model) or "gemini-3.8-flash"
    use_fast = fast_mode and ("pro" not in mdl.lower())

    def _run_once(include_thinking=True):
        p_bytes = _gemini_payload_bytes(messages, system_prompt, fast_mode=use_fast, include_thinking=include_thinking, effort=effort)
        endpoint = "streamGenerateContent?alt=sse&" if on_delta else "generateContent?"
        url = "https://generativelanguage.googleapis.com/v1beta/models/{}:{}key={}".format(
            urllib.parse.quote(mdl), endpoint, urllib.parse.quote(api_key)
        )
        req = urllib.request.Request(url, data=p_bytes, headers={"Content-Type": "application/json"}, method="POST")
        buf = []
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if on_delta:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk_obj = json.loads(data_str)
                    except Exception:
                        continue
                    cands = chunk_obj.get("candidates") or []
                    if not cands:
                        continue
                    for p in cands[0].get("content", {}).get("parts", []):
                        if p.get("thought"):
                            continue
                        txt = p.get("text") or ""
                        if txt:
                            buf.append(txt)
                            on_delta(txt)
                    if cands[0].get("finishReason") in ("STOP", "MAX_TOKENS"):
                        break
                return "".join(buf).strip()
            data = json.loads(resp.read().decode("utf-8"))
            cands = data.get("candidates") or []
            parts = cands[0].get("content", {}).get("parts", []) if cands else []
            return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

    for attempt in range(2):
        try:
            out = _run_once(include_thinking=True)
            if meta_out is not None:
                meta_out["model"] = mdl
                meta_out["authMode"] = "apikey"
            return out
        except urllib.error.HTTPError as he:
            if he.code == 400 and use_fast:
                try:
                    out = _run_once(include_thinking=False)
                    if meta_out is not None:
                        meta_out["model"] = mdl
                        meta_out["authMode"] = "apikey"
                    return out
                except urllib.error.HTTPError as he2:
                    raise _format_http_error("Gemini API", he2)
            # Fail fast on 429/401/403/404; retry at most once on transient 503 capacity spike
            if he.code == 503 and attempt == 0:
                time.sleep(0.75)
                continue
            raise _format_http_error("Gemini API", he)


def _call_claude_api(api_key, base_url, model, messages, system_prompt, timeout, on_delta=None, meta_out=None, effort="low"):
    if not api_key:
        raise AIProviderError(
            "Anthropic API key is not set — sign in with your Claude Account (Subscription) or paste an API key.",
            kind="auth", auth_required=True,
        )
    mdl = _clean_model_value(model) or "claude-sonnet-4-20250514"
    url = (base_url or "https://api.anthropic.com") + "/v1/messages"
    eff = effort if effort in ALLOWED_EFFORTS else "low"
    thinking_budgets = {"high": 2048, "xhigh": 4096, "max": 6144}
    use_thinking = (eff in thinking_budgets) and ("haiku" not in mdl.lower())

    def _run_once(include_thinking):
        payload = {
            "model": mdl,
            "max_tokens": 8192,
            "system": system_prompt,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        }
        if include_thinking and use_thinking:
            payload["thinking"] = {"type": "enabled", "budget_tokens": thinking_budgets[eff]}
        if on_delta:
            payload["stream"] = True
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if on_delta:
                buf = []
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        obj = json.loads(line[5:].strip())
                        if obj.get("type") == "content_block_delta":
                            delta_obj = obj.get("delta") or {}
                            if delta_obj.get("type") == "text_delta" or "text" in delta_obj:
                                txt = delta_obj.get("text") or ""
                                if txt:
                                    buf.append(txt)
                                    on_delta(txt)
                    except Exception:
                        pass
                return "".join(buf).strip()
            data = json.loads(resp.read().decode("utf-8"))
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()

    for attempt in range(2):
        try:
            out = _run_once(include_thinking=True)
            if meta_out is not None:
                meta_out["model"] = mdl
                meta_out["authMode"] = "apikey"
            return out
        except urllib.error.HTTPError as he:
            if he.code == 400 and use_thinking:
                try:
                    out = _run_once(include_thinking=False)
                    if meta_out is not None:
                        meta_out["model"] = mdl
                        meta_out["authMode"] = "apikey"
                    return out
                except urllib.error.HTTPError as he2:
                    raise _format_http_error("Claude API", he2)
            if he.code in (503, 529) and attempt == 0:
                time.sleep(0.75)
                continue
            raise _format_http_error("Claude API", he)


def _call_openai_api(api_key, base_url, model, messages, system_prompt, timeout, on_delta=None, meta_out=None, effort="low"):
    if not api_key:
        raise AIProviderError(
            "OpenAI API key is not set — sign in with your ChatGPT Account (Subscription) or paste an API key.",
            kind="auth", auth_required=True,
        )
    mdl = _clean_model_value(model) or "gpt-4.1"
    url = (base_url or "https://api.openai.com/v1") + "/chat/completions"
    eff = effort if effort in ALLOWED_EFFORTS else "low"
    is_reasoning = mdl.lower().startswith(("o1", "o3", "o4", "gpt-5"))

    def _run_once(include_effort):
        payload = {
            "model": mdl,
            "messages": [{"role": "system", "content": system_prompt}] + messages,
        }
        if not is_reasoning:
            payload["temperature"] = 0.25
        elif include_effort:
            payload["reasoning_effort"] = "high" if eff in ("xhigh", "max") else eff
        if on_delta:
            payload["stream"] = True
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if on_delta:
                buf = []
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        txt = (json.loads(data_str).get("choices") or [{}])[0].get("delta", {}).get("content") or ""
                        if txt:
                            buf.append(txt)
                            on_delta(txt)
                    except Exception:
                        pass
                return "".join(buf).strip()
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            return (choices[0].get("message", {}).get("content") or "").strip() if choices else ""

    for attempt in range(2):
        try:
            out = _run_once(include_effort=True)
            if meta_out is not None:
                meta_out["model"] = mdl
                meta_out["authMode"] = "apikey"
            return out
        except urllib.error.HTTPError as he:
            if he.code == 400 and is_reasoning:
                try:
                    out = _run_once(include_effort=False)
                    if meta_out is not None:
                        meta_out["model"] = mdl
                        meta_out["authMode"] = "apikey"
                    return out
                except urllib.error.HTTPError as he2:
                    raise _format_http_error("OpenAI API", he2)
            if he.code == 503 and attempt == 0:
                time.sleep(0.75)
                continue
            raise _format_http_error("OpenAI API", he)


def _call_ollama(base_url, model, messages, system_prompt, timeout, on_delta=None, meta_out=None):
    mdl = model or "qwen2.5-coder:7b"
    url = (base_url or "http://127.0.0.1:11434") + "/api/chat"
    payload = {
        "model": mdl,
        "stream": bool(on_delta),
        "messages": [{"role": "system", "content": system_prompt}] + messages,
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if on_delta:
            buf = []
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    txt = (json.loads(line).get("message") or {}).get("content") or ""
                    if txt:
                        buf.append(txt)
                        on_delta(txt)
                except Exception:
                    pass
            out = "".join(buf).strip()
        else:
            data = json.loads(resp.read().decode("utf-8"))
            out = (data.get("message", {}).get("content") or "").strip()
    if meta_out is not None:
        meta_out["model"] = mdl
        meta_out["authMode"] = "local"
    return out


# --- Public Unified Entrypoints ---

def _dispatch_llm(cfg, messages, system_prompt, on_delta=None, provider_override=None, model_override=None, effort_override=None, cwd=None, timeout=120, meta_out=None):
    provider = normalize_provider_id(provider_override or cfg.get("provider") or "gemini")
    if provider not in ALLOWED_PROVIDERS:
        raise ValueError("Unsupported AI provider: {}".format(provider))

    auth_modes = cfg.get("authModes") or {}
    auth_mode = auth_modes.get(provider, "subscription")
    models_map = cfg.get("models") or {}
    base_map = cfg.get("baseUrls") or {}
    raw_model = model_override if model_override is not None else (models_map.get(provider) or "")
    model = validate_model_id(raw_model) if raw_model else ""
    raw_base = (base_map.get(provider) or "").strip()
    base_url = validate_provider_base_url(provider, raw_base) if raw_base else ""
    fast_mode = bool(cfg.get("fastMode", True))
    raw_effort = (effort_override or cfg.get("effort") or "low").strip().lower()
    effort = raw_effort if raw_effort in ALLOWED_EFFORTS else "low"

    if provider == "ollama":
        return _call_ollama(base_url, model, messages, system_prompt, timeout, on_delta=on_delta, meta_out=meta_out)

    if auth_mode == "subscription":
        return stream_cli_provider(
            provider, model, messages, system_prompt,
            on_delta=on_delta, cwd=cwd, timeout=timeout, meta_out=meta_out, effort=effort,
        )

    api_key, _ = resolve_provider_key(cfg, provider)
    if provider == "gemini":
        return _call_gemini_api(api_key, model, messages, system_prompt, fast_mode, timeout, on_delta=on_delta, meta_out=meta_out, effort=effort)
    if provider == "claude":
        return _call_claude_api(api_key, base_url, model, messages, system_prompt, timeout, on_delta=on_delta, meta_out=meta_out, effort=effort)
    if provider == "chatgpt":
        return _call_openai_api(api_key, base_url, model, messages, system_prompt, timeout, on_delta=on_delta, meta_out=meta_out, effort=effort)
    raise ValueError("Unsupported provider configuration: {}".format(provider))


def call_llm_provider(cfg, messages, system_prompt, provider_override=None, model_override=None, effort_override=None, cwd=None, timeout=120, meta_out=None):
    return _dispatch_llm(
        cfg, messages, system_prompt,
        on_delta=None, provider_override=provider_override, model_override=model_override,
        effort_override=effort_override, cwd=cwd, timeout=timeout, meta_out=meta_out,
    )


def stream_llm_provider(cfg, messages, system_prompt, on_delta, provider_override=None, model_override=None, effort_override=None, cwd=None, timeout=120, meta_out=None):
    return _dispatch_llm(
        cfg, messages, system_prompt,
        on_delta=on_delta, provider_override=provider_override, model_override=model_override,
        effort_override=effort_override, cwd=cwd, timeout=timeout, meta_out=meta_out,
    )
