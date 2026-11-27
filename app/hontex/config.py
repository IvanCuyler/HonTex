"""Central configuration, filesystem layout, constants, and starter LaTeX templates."""

import os
import platform
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = APP_DIR.parent

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

try:
    from version import (
        APP_NAME,
        DEFAULT_GOOGLE_CLIENT_ID,
        GITHUB_REPO,
        ISSUES_NEW_URL,
        RELEASES_API_URL,
        VERSION,
    )
except Exception:
    VERSION = "1.0.3"
    APP_NAME = "HonTex"
    GITHUB_REPO = "IvanCuyler/HonTex"
    RELEASES_API_URL = "https://api.github.com/repos/IvanCuyler/HonTex/releases/latest"
    ISSUES_NEW_URL = "https://github.com/IvanCuyler/HonTex/issues/new"
    DEFAULT_GOOGLE_CLIENT_ID = ""


def resolve_data_dir():
    """Keep user data cleanly separated in installed builds, portable in dev checkouts."""
    env_dir = (os.environ.get("HONTEX_DATA_DIR") or "").strip()
    if env_dir:
        d = Path(env_dir).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        return d
    if (ROOT_DIR / ".installed").is_file():
        sys_name = platform.system()
        if sys_name == "Windows":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "HonTex"
        elif sys_name == "Darwin":
            base = Path.home() / "Library" / "Application Support" / "HonTex"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "hontex"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return ROOT_DIR


DATA_DIR = resolve_data_dir()
WEB_DIR = APP_DIR / "web"
ASSETS_DIR = APP_DIR / "assets"

BUILD_DIR_NAME = ".hontex_build"
SNAP_DIR_NAME = ".hontex_snapshots"

IGNORED_DIRS = {
    BUILD_DIR_NAME,
    SNAP_DIR_NAME,
    ".git",
    "__pycache__",
    "node_modules",
    ".vscode",
    ".idea",
}

SENSITIVE_SYNC_FILENAMES = {
    ".env",
    "local_ai_config.json",
    "local_gdrive_config.json",
    "id_rsa",
    "id_ed25519",
}

TEXT_EXTENSIONS = {
    ".tex", ".bib", ".sty", ".cls", ".bst", ".txt", ".md", ".csv",
    ".json", ".yaml", ".yml", ".cfg", ".def", ".ltx", ".tikz", ".py", ".sh", ".bat",
}
LATEX_SOURCE_EXTS = {".tex", ".bib", ".sty", ".cls", ".bst", ".def", ".cfg", ".tikz"}
ALLOWED_TEX_ENGINES = ("pdflatex", "xelatex", "lualatex")

MAX_JSON_BODY_BYTES = 16 * 1024 * 1024      # 16 MB general JSON cap
MAX_UPLOAD_BODY_BYTES = 34 * 1024 * 1024    # ~25 MB binary file after base64
MAX_UPLOAD_DECODED_BYTES = 25 * 1024 * 1024
MAX_UPDATE_ZIP_BYTES = 50 * 1024 * 1024

STY_PACKAGE_MAP = {
    "fullpage.sty": "preprint",
    "titlesec.sty": "titlesec",
    "enumitem.sty": "enumitem",
    "english.ldf": "babel-english",
    "geometry.sty": "geometry",
    "xcolor.sty": "xcolor",
    "hyperref.sty": "hyperref",
    "lmodern.sty": "lm",
    "microtype.sty": "microtype",
    "fontawesome5.sty": "fontawesome5",
    "fontawesome.sty": "fontawesome",
    "tikz.sty": "pgf",
    "pgfplots.sty": "pgfplots",
    "booktabs.sty": "booktabs",
    "multirow.sty": "multirow",
    "tabularx.sty": "tools",
    "longtable.sty": "tools",
    "array.sty": "tools",
    "amsmath.sty": "amsmath",
    "amssymb.sty": "amsfonts",
    "amsthm.sty": "amscls",
    "mathtools.sty": "mathtools",
    "siunitx.sty": "siunitx",
    "listings.sty": "listings",
    "minted.sty": "minted",
    "algorithm2e.sty": "algorithm2e",
    "algorithmicx.sty": "algorithmicx",
    "algpseudocode.sty": "algorithmicx",
    "algorithm.sty": "algorithms",
    "subcaption.sty": "caption",
    "caption.sty": "caption",
    "float.sty": "float",
    "wrapfig.sty": "wrapfig",
    "fancyhdr.sty": "fancyhdr",
    "setspace.sty": "setspace",
    "parskip.sty": "parskip",
    "natbib.sty": "natbib",
    "biblatex.sty": "biblatex",
    "csquotes.sty": "csquotes",
    "cleveref.sty": "cleveref",
    "lipsum.sty": "lipsum",
    "tcolorbox.sty": "tcolorbox",
    "todonotes.sty": "todonotes",
    "pdfpages.sty": "pdfpages",
    "ragged2e.sty": "ms",
    "soul.sty": "soul",
    "ulem.sty": "ulem",
    "cancel.sty": "cancel",
    "IEEEtran.cls": "ieeetran",
    "beamer.cls": "beamer",
    "moderncv.cls": "moderncv",
}

TEMPLATES = {
    "starter": {
        "label": "Starter Document",
        "description": "Clean starter document with sections, bullet list, table, and equation.",
        "mainFile": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[a4paper,11pt]{article}

\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[a4paper, margin=1in]{geometry}
\usepackage{amsmath}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage{hyperref}
\hypersetup{colorlinks=true, linkcolor=blue!65!black, urlcolor=blue!65!black}

\title{\textbf{Welcome to HonTex}}
\author{Your Name}
\date{\today}

\begin{document}
\maketitle

\section{Overview}
This is a basic \LaTeX{} starter document. Edit the source on the left and press \textbf{Ctrl+S} (or click \textbf{Compile}) to update the live PDF preview on the right.

\section{Lists \& Formatting}
You can format text as \textbf{bold}, \textit{italic}, or \texttt{monospace}, and organize ideas with bullet lists:
\begin{itemize}
  \item \textbf{Local Compilation:} Zero compile timeouts and full offline privacy.
  \item \textbf{SyncTeX Navigation:} Double-click the PDF preview to jump to the matching source line.
  \item \textbf{Snapshots \& AI:} Track revisions automatically and review AI-suggested diffs before applying.
\end{itemize}

Numbered steps work just as cleanly:
\begin{enumerate}
  \item Replace this sample content with your own sections.
  \item Add extra \texttt{.tex}, \texttt{.bib}, or image files from the sidebar.
  \item Export a publication-ready PDF anytime from the top toolbar.
\end{enumerate}

\section{Sample Table}
Table~\ref{tab:shortcuts} summarizes a few handy keyboard shortcuts.

\begin{table}[htbp]
  \centering
  \begin{tabular}{@{}lll@{}}
    \toprule
    \textbf{Action} & \textbf{Shortcut} & \textbf{Notes} \\
    \midrule
    Save \& Compile & \texttt{Ctrl+S} & Rebuilds PDF and refreshes preview \\
    Find \& Replace & \texttt{Ctrl+F} & Search within the active file \\
    Toggle Sidebar  & \texttt{Ctrl+\textbackslash} & Expand workspace focus \\
    Toggle AI Chat  & \texttt{Ctrl+Shift+A} & Open or hide the AI assistant \\
    \bottomrule
  \end{tabular}
  \caption{Quick reference of HonTex keyboard shortcuts.}
  \label{tab:shortcuts}
\end{table}

\section{Equations}
Inline math such as $E = mc^2$ and numbered display equations like Equation~\eqref{eq:gaussian} render crisply:
\begin{equation}
  \int_{-\infty}^{\infty} e^{-x^2}\,dx = \sqrt{\pi}
  \label{eq:gaussian}
\end{equation}

\end{document}
""",
        },
    },
    "cv": {
        "label": "One-Page Resume / CV",
        "description": "Clean ATS-friendly engineering & academic resume in Latin Modern.",
        "mainFile": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[a4paper,10pt]{article}

\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[a4paper, left=0.5in, right=0.5in, top=0.45in, bottom=0.45in]{geometry}
\usepackage{titlesec}
\usepackage[dvipsnames]{xcolor}
\usepackage{enumitem}
\usepackage[english]{babel}
\input{glyphtounicode}
\usepackage{hyperref}
\hypersetup{colorlinks=true, urlcolor=blue!70!black, linkcolor=black}

\pagestyle{empty}
\urlstyle{same}
\raggedbottom
\raggedright
\setlength{\tabcolsep}{0pt}

\titleformat{\section}{\scshape\raggedright\large}{}{0em}{}[\color{black}\titlerule]
\titlespacing*{\section}{0pt}{7pt}{3pt}
\pdfgentounicode=1

\newcommand{\cvListStart}{\begin{itemize}[leftmargin=0.08in, label={}, topsep=0pt, itemsep=3.5pt, parsep=0pt]}
\newcommand{\cvListEnd}{\end{itemize}}
\newcommand{\cvBulletsStart}{\begin{itemize}[leftmargin=0.14in, label=\textendash, topsep=1.5pt, itemsep=1pt, parsep=0pt]}
\newcommand{\cvBulletsEnd}{\end{itemize}}
\newcommand{\cvItem}[1]{\item{\small #1}}
\newcommand{\cvHeading}[4]{%
  \item
  \begin{tabular*}{\linewidth}[t]{@{}l@{\extracolsep{\fill}}r@{}}
    \textbf{#1} & {\small #2} \\[-1pt]
    {\small\textit{#3}} & {\small\textit{#4}} \\
  \end{tabular*}%
}

\begin{document}

\begin{center}
  {\huge\bfseries Your Name}\\[3pt]
  {\small City, Country \enspace\textbar\enspace +00 00 000 0000 \enspace\textbar\enspace
  \href{mailto:you@example.com}{you@example.com} \enspace\textbar\enspace
  \href{https://github.com/yourhandle}{github.com/yourhandle}}
\end{center}
\vspace{-6pt}

\section{Profile}
\begin{itemize}[leftmargin=0.08in, label={}, topsep=0pt, itemsep=0pt]
  \item{\small Concise two-line summary of your engineering background, core strengths, and current focus.}
\end{itemize}

\section{Experience}
\cvListStart
  \cvHeading{Company Name}{January 2024 -- present}{Software Engineer}{City}
  \cvBulletsStart
    \cvItem{Built and shipped a core production feature that reduced latency by 40\%.}
    \cvItem{Collaborated with cross-functional teams to design scalable APIs and data pipelines.}
  \cvBulletsEnd
\cvListEnd

\section{Education}
\cvListStart
  \cvHeading{University Name}{2020 -- 2024}{BEng / BSc Computer Science}{City}
\cvListEnd

\section{Technical Skills}
\begin{itemize}[leftmargin=0.08in, label={}, topsep=0pt, itemsep=1.5pt, parsep=0pt]
  \item{\small\textbf{Languages:} Python, C\#, SQL, TypeScript}
  \item{\small\textbf{Tools:} Git, Docker, Linux, \LaTeX{}}
\end{itemize}

\end{document}
""",
        },
    },
    "article": {
        "label": "Academic Paper (BibTeX)",
        "description": "Structured research article with equations and BibTeX references.",
        "mainFile": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[a4paper,11pt]{article}

\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[a4paper, margin=1in]{geometry}
\usepackage{amsmath, amssymb}
\usepackage{booktabs}
\usepackage{xcolor}
\usepackage{hyperref}
\hypersetup{colorlinks=true, linkcolor=blue!65!black, citecolor=blue!65!black, urlcolor=blue!65!black}

\title{\textbf{Research Paper Title}}
\author{Your Name\\Institution}
\date{\today}

\begin{document}
\maketitle

\begin{abstract}
Write a concise summary of the problem, methodology, key quantitative findings, and conclusions here. HonTex compiles locally with zero time limits.
\end{abstract}

\section{Introduction}
Introduce the problem context and motivate your contribution. You can cite references naturally, such as Knuth~\cite{knuth1984texbook}.

\section{Methodology}
Describe your mathematical model or experimental pipeline:
\begin{equation}
  \hat{\theta} = \arg\min_{\theta \in \mathbb{R}^d} \frac{1}{n} \sum_{i=1}^{n} \ell\bigl(f_\theta(x_i), y_i\bigr) + \lambda \|\theta\|_2^2.
  \label{eq:loss}
\end{equation}

As shown in Equation~\eqref{eq:loss}, tuning $\lambda > 0$ balances bias and variance.

\section{Results and Discussion}
Present experimental findings, tables, and visual comparisons here.

\section{Conclusion}
Summarize your main conclusions and outline directions for future work.

\bibliographystyle{plain}
\bibliography{references}

\end{document}
""",
            "references.bib": r"""@book{knuth1984texbook,
  title     = {The {\TeX}book},
  author    = {Knuth, Donald E.},
  year      = {1984},
  publisher = {Addison-Wesley}
}
""",
        },
    },
    "report": {
        "label": "Technical / MEng Report",
        "description": "Multi-file report with separate chapters via \\input{} and title page.",
        "mainFile": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[a4paper,11pt]{report}

\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[a4paper, margin=1in]{geometry}
\usepackage{amsmath, amssymb}
\usepackage{xcolor}
\usepackage{hyperref}
\hypersetup{colorlinks=true, linkcolor=blue!65!black, urlcolor=blue!65!black}

\title{\textbf{Technical Report Title}\\[6pt]\large Data Science \& Engineering Project}
\author{Your Name}
\date{\today}

\begin{document}
\maketitle
\tableofcontents

\input{chapters/introduction}
\input{chapters/methods}

\end{document}
""",
            "chapters/introduction.tex": r"""\chapter{Introduction}
This multi-file template demonstrates organizing larger documents into clean chapter files included via \verb|\input{}|.

\section{Objectives}
List your core research questions and project milestones here.
""",
            "chapters/methods.tex": r"""\chapter{Methodology}
Document your datasets, algorithms, and evaluation metrics here.
""",
        },
    },
    "blank": {
        "label": "Blank Document",
        "description": "Minimal clean A4 LaTeX article ready to customize.",
        "mainFile": "main.tex",
        "files": {
            "main.tex": r"""\documentclass[a4paper,11pt]{article}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[a4paper, margin=1in]{geometry}

\begin{document}

\section*{Hello from HonTex}
Start writing your \LaTeX{} document here. Press \textbf{Ctrl+S} to save and compile.

\end{document}
""",
        },
    },
}


def get_data_paths(data_dir=None):
    """Return resolved runtime storage paths (supports isolated temp dirs in tests)."""
    d = Path(data_dir) if data_dir is not None else resolve_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return {
        "data_dir": d,
        "config": d / "config.json",
        "ai_config": d / "local_ai_config.json",
        "gdrive_config": d / "local_gdrive_config.json",
        "state": d / ".hontex_state.json",
        "handoff": d / ".hontex_request.json",
        "projects": d / "projects",
        "crashes": d / "crash_reports",
        "tinytex": d / "tinytex",
    }
