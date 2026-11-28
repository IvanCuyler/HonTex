# HonTex

A local LaTeX editor and compiler for Windows, macOS, and Linux. Built as a lightweight, offline-first alternative to Overleaf without compile timeouts or cloud lock-in.

The core application has no third-party runtime dependencies: the backend uses the Python 3 standard library and the frontend is vanilla HTML, CSS, and ES modules, wrapped in a native WebView2 shell on Windows.

![HonTex editor and PDF preview](docs/screenshot.png)

## Install

- **Windows:** Download `HonTex-Setup-v1.0.3-Windows.exe` from [Releases](https://github.com/IvanCuyler/HonTex/releases/latest). Bundles an embedded Python 3.12 runtime and installs per-user without admin rights.
- **macOS / Linux:**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/IvanCuyler/HonTex/main/install.sh | bash
  ```

If `pdflatex` is not already installed, HonTex offers to download a portable TinyTeX distribution from inside the app on first launch.

## Running from source

```bash
git clone https://github.com/IvanCuyler/HonTex.git
cd HonTex
python3 app/server.py --app-window
```

Requires Python 3.8+ (standard library only).

## Overview

- **Local compilation:** Runs `pdflatex`, `xelatex`, or `lualatex` directly on disk (`-no-shell-escape`), with BibTeX support, log parsing for line-level errors/warnings, and `tlmgr` package installation.
- **PDF preview and SyncTeX:** 200 DPI rendered pages with selectable text overlay, zoom/pan, 2-up layout, native PDF fallback, and forward/reverse SyncTeX navigation between editor and preview.
- **Project management:** Multi-file project tree, live disk watcher (SSE) for external edits, automatic pre-edit snapshots with unified diffs and rollback, and optional local folder mirror or Google Drive sync (OAuth2 + PKCE).
- **AI assistant (optional):** Side drawer supporting Google Gemini, Anthropic Claude, OpenAI ChatGPT, and local Ollama via personal accounts (in-app sign-in with explicit install confirmation) or API keys. Streams responses, sends incremental `.tex` diffs for context, and previews edits as diffs before applying.
- **Updates and diagnostics:** Checks GitHub Releases for updates with SHA-256 verification and rollback, and scrubs tokens and local paths from diagnostic reports.

## Repository layout

```text
app/
  server.py           Local HTTP/SSE server entrypoint
  hontex/             Backend modules (TeX runner, file watcher, snapshots, AI, Drive, PTY auth)
  web/                Vanilla HTML, CSS, and ES-module frontend
native/
  HonTex.Windows/     .NET 8 WebView2 desktop wrapper for Windows
build/                Inno Setup installer script and release packager
scripts/              Optional local launch and setup scripts
tests/                Unit, security, and localhost HTTP API tests
```

## Testing

```bash
python3 -m unittest discover -s tests -v
```

Syntax checks for backend and frontend modules:

```bash
python3 -m compileall -q app build tests
for f in app/web/js/*.js; do node --input-type=module --check < "$f"; done
```

## Keyboard shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+S` / `Ctrl+Enter` | Save and compile |
| `Ctrl+F` / `Ctrl+H` | Find and replace |
| `Ctrl+Space` | LaTeX autocomplete |
| `Ctrl+B` / `Ctrl+I` / `Ctrl+/` | Bold, italic, toggle comment |
| `Ctrl+\` | Toggle sidebar |
| `Ctrl+Shift+A` | Toggle AI drawer |
| `Ctrl+Scroll` / `Ctrl+0` | Zoom PDF / reset to fit |
| `Ctrl+Drag` | Pan zoomed PDF |
| Double-click PDF | SyncTeX jump to source line |

## License

MIT. See [LICENSE](LICENSE).
