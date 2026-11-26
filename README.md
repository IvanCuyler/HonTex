# HonTex — Zero-Limit Local LaTeX Studio

An Apple-inspired, cross-platform local Overleaf alternative with **unlimited local compilation**, **selectable Crisp PDF preview + `Ctrl + Scroll` zoom + `Ctrl + Drag` hand pan**, **SyncTeX**, **customizable themes (Vice City, Emerald, Violet, Ocean, Warm Copper)**, **Google Drive sync**, **fast streaming native AI co-editing**, and **1-click in-app updates**.

## 1-Click Install (Windows, macOS & Linux)
- **Windows:** Download and run **`HonTex-Setup-v1.0.1-Windows.exe`** from [GitHub Releases](https://github.com/IvanCuyler/HonTex/releases/latest) — zero Python, zero Git, zero admin rights required. Creates the **`HonTex`** shortcut and launches automatically.
- **macOS & Linux:**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/IvanCuyler/HonTex/main/install.sh | bash
  ```
- **First-Run LaTeX Setup:** If TeX isn't already installed on your machine, HonTex prompts you **in-app** to install portable **TinyTeX** in one click with a live progress bar — no scripts or terminal needed.

## Seamless In-App Updates
HonTex checks GitHub Releases automatically and shows a subtle **`Update vX.Y.Z`** pill in the top bar whenever a hotfix or release ships. Click **Install & Restart** — HonTex verifies the SHA-256 checksum, updates atomically with rollback protection, and leaves your projects, accounts, settings, and TinyTeX untouched.

## Fast Streaming Native AI Co-Editor (`Ctrl+Shift+A`)
- **1-Click Personal Accounts:** Sign in directly with your **Google Gemini**, **Anthropic Claude**, or **OpenAI ChatGPT** account (plus optional **Local Ollama** or BYO API keys), managed and testable from **Settings → Accounts**.
- **Correlated Model, Effort & Mode Controls:** Pick your model family, matching reasoning effort (`Low` / `Medium` / `High` / `XHigh`), and application mode (**Edit**, **Auto-Apply**, or **Ask**) from a clean inline composer.
- **Warm Sessions & Incremental Context:** Pre-warms persistent background sessions on drawer open and sends only changed `.tex` diffs on follow-up turns for fast, token-efficient replies.
- **Safe 1-Click Edits:** Review resizable colored inline/modal diffs and click **Apply & Recompile** (or use **Auto-Apply**), with automatic pre-edit backup snapshots and 1-click **Undo**.

## Themes, Google Drive & Crash Reporting
- **Settings → Appearance & Theme:** Switch between **Slate Blue**, **Midnight**, and **Light** surfaces, and pick **Vice City**, **Emerald**, **Violet**, **Ocean Blue**, or **Warm Copper** accents.
- **Storage & Google Drive:** Save locally for instant compiles, mirror to **Google Drive for Desktop / OneDrive**, or connect via **Sign in with Google**.
- **Sanitized Crash & Install Reports:** Unexpected crashes or install failures automatically generate scrubbed diagnostics (zero API keys or private `.tex` content) with 1-click **Send Report to GitHub**.

## Running From Source (Developers)
```bash
git clone https://github.com/IvanCuyler/HonTex.git
cd HonTex
python3 app/server.py --app-window
```
Zero `pip install` and zero `npm install` — pure Python 3.7+ standard library backend + vanilla HTML/CSS/JS frontend.

## Key Shortcuts
| Shortcut / Gesture | Action |
| :--- | :--- |
| `Ctrl + Scroll` / Pinch | Smooth cursor-anchored PDF zoom (`40%`–`300%`) |
| Click & Drag on PDF | Highlight & copy text directly in Crisp view |
| `Ctrl + Drag` (or Hand tool) | Pan around the zoomed PDF with hand cursor |
| `Ctrl + 0` | Reset PDF zoom to Fit Width |
| Double-click PDF | Reverse SyncTeX jump to exact `.tex` line |
| `Ctrl + S` / `Ctrl + Enter` | Save & Recompile |
| `Ctrl + Shift + A` | Toggle native LLM Chat drawer (`Enter` to send) |
| `Ctrl + F` / `Ctrl + H` | Find & Replace (live-jumps to first match) |
| `Ctrl + Space` | LaTeX Autocomplete (including custom `\newcommand` macros) |
| `Ctrl + B` / `Ctrl + I` / `Ctrl + /` | Bold / Italic / Toggle `%` comment |
| `Ctrl + \` | Toggle file sidebar |

## License
MIT License — see [LICENSE](LICENSE). Fork and customize freely; direct pushes to `main` are maintainer-only.
