/**
 * Central client state, DOM references, brand/UI icons, security helpers, and API client.
 */

export const BASE_COMPLETIONS = [
  { insert: "\\section{", close: "}", label: "\\section{}", desc: "Section heading" },
  { insert: "\\subsection{", close: "}", label: "\\subsection{}", desc: "Subsection heading" },
  { insert: "\\subsubsection{", close: "}", label: "\\subsubsection{}", desc: "Subsubsection" },
  { insert: "\\textbf{", close: "}", label: "\\textbf{}", desc: "Bold text" },
  { insert: "\\textit{", close: "}", label: "\\textit{}", desc: "Italic text" },
  { insert: "\\underline{", close: "}", label: "\\underline{}", desc: "Underline" },
  { insert: "\\emph{", close: "}", label: "\\emph{}", desc: "Emphasis" },
  { insert: "\\texttt{", close: "}", label: "\\texttt{}", desc: "Monospace" },
  { insert: "\\textsc{", close: "}", label: "\\textsc{}", desc: "Small caps" },
  { insert: "\\href{https://}{", close: "}", label: "\\href{url}{text}", desc: "Hyperlink" },
  { insert: "\\url{", close: "}", label: "\\url{}", desc: "URL" },
  { insert: "\\usepackage{", close: "}", label: "\\usepackage{}", desc: "Load package" },
  { insert: "\\input{", close: "}", label: "\\input{}", desc: "Include .tex" },
  { insert: "\\includegraphics[width=\\linewidth]{", close: "}", label: "\\includegraphics", desc: "Insert image" },
  { insert: "\\cite{", close: "}", label: "\\cite{}", desc: "Citation" },
  { insert: "\\ref{", close: "}", label: "\\ref{}", desc: "Reference" },
  { insert: "\\eqref{", close: "}", label: "\\eqref{}", desc: "Equation ref" },
  { insert: "\\label{", close: "}", label: "\\label{}", desc: "Label anchor" },
  { insert: "\\item ", close: "", label: "\\item", desc: "List item" },
  { insert: "\\vspace{", close: "}", label: "\\vspace{}", desc: "Vertical space" },
  { insert: "\\hspace{", close: "}", label: "\\hspace{}", desc: "Horizontal space" },
  { insert: "\\hfill ", close: "", label: "\\hfill", desc: "Horizontal fill" },
  { insert: "\\newpage", close: "", label: "\\newpage", desc: "Page break" },
  { insert: "\\begin{itemize}\n  \\item ", close: "\n\\end{itemize}", label: "\\begin{itemize}", desc: "Bullet list" },
  { insert: "\\begin{enumerate}\n  \\item ", close: "\n\\end{enumerate}", label: "\\begin{enumerate}", desc: "Numbered list" },
  { insert: "\\begin{center}\n  ", close: "\n\\end{center}", label: "\\begin{center}", desc: "Centered block" },
  { insert: "\\begin{equation}\n  ", close: "\n\\end{equation}", label: "\\begin{equation}", desc: "Numbered equation" },
  { insert: "\\begin{align}\n  ", close: "\n\\end{align}", label: "\\begin{align}", desc: "Aligned equations" },
  { insert: "\\begin{figure}[htbp]\n  \\centering\n  \\includegraphics[width=0.8\\linewidth]{", close: "}\n  \\caption{Caption}\n  \\label{fig:label}\n\\end{figure}", label: "\\begin{figure}", desc: "Figure block" },
  { insert: "\\begin{table}[htbp]\n  \\centering\n  \\begin{tabular}{ll}\n    Header 1 & Header 2 \\\\\n    \\hline\n    A & B \\\\\n  \\end{tabular}\n  \\caption{Caption}\n\\end{table}", close: "", label: "\\begin{table}", desc: "Table block" },
  { insert: "\\frac{", close: "}{}", label: "\\frac{}{}", desc: "Fraction" },
  { insert: "\\sum_{", close: "}^{}", label: "\\sum_{}^{}", desc: "Summation" },
  { insert: "\\int_{", close: "}^{}", label: "\\int_{}^{}", desc: "Integral" },
  { insert: "\\sqrt{", close: "}", label: "\\sqrt{}", desc: "Square root" },
  { insert: "\\mathbb{", close: "}", label: "\\mathbb{}", desc: "Blackboard bold" },
  { insert: "\\mathcal{", close: "}", label: "\\mathcal{}", desc: "Calligraphic" },
  { insert: "\\newcommand{\\", close: "}[1]{}", label: "\\newcommand", desc: "Define macro" },
  { insert: "\\small", close: "", label: "\\small", desc: "Small text" },
  { insert: "\\normalsize", close: "", label: "\\normalsize", desc: "Normal text" },
  { insert: "\\large", close: "", label: "\\large", desc: "Large text" },
];

export const ICONS = {
  sun: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><line x1="12" y1="2" x2="12" y2="5"/><line x1="12" y1="19" x2="12" y2="22"/><line x1="4.22" y1="4.22" x2="6.34" y2="6.34"/><line x1="17.66" y1="17.66" x2="19.78" y2="19.78"/><line x1="2" y1="12" x2="5" y2="12"/><line x1="19" y1="12" x2="22" y2="12"/><line x1="4.22" y1="19.78" x2="6.34" y2="17.66"/><line x1="17.66" y1="6.34" x2="19.78" y2="4.22"/></svg>`,
  moon: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`,
  play: `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`,
  folder: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`,
  folderOpen: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 6a2 2 0 0 1 2-2h5l2 2h9a2 2 0 0 1 2 2v1H2V6z"/><path d="M2 9h20l-1.8 9.2A2 2 0 0 1 18.2 20H5.8a2 2 0 0 1-2-1.8L2 9z"/></svg>`,
  chevron: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 6 15 12 9 18"/></svg>`,
  tex: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>`,
  bib: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><line x1="8.5" y1="7" x2="15.5" y2="7"/><line x1="8.5" y1="11" x2="13.5" y2="11"/></svg>`,
  style: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>`,
  pdf: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><path d="M9 15h6"/></svg>`,
  img: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>`,
  file: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="13 2 13 9 20 9"/></svg>`,
  upload: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>`,
  star: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>`,
  edit: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>`,
  plus: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>`,
  x: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`,
};

export const PROVIDER_META = {
  gemini: {
    name: "Gemini",
    fullName: "Google Gemini",
    keyUrl: "https://aistudio.google.com/apikey",
    keyLabel: "Google AI Studio Keys",
    keyPlaceholder: "AIza...",
    needsKey: true,
    supportsSubscription: true,
    supportsApiKey: true,
  },
  claude: {
    name: "Claude",
    fullName: "Anthropic Claude",
    keyUrl: "https://console.anthropic.com/settings/keys",
    keyLabel: "Anthropic API Console",
    keyPlaceholder: "sk-ant-...",
    needsKey: true,
    supportsSubscription: true,
    supportsApiKey: true,
  },
  chatgpt: {
    name: "ChatGPT",
    fullName: "OpenAI ChatGPT",
    keyUrl: "https://platform.openai.com/api-keys",
    keyLabel: "OpenAI API Keys",
    keyPlaceholder: "sk-...",
    needsKey: true,
    supportsSubscription: true,
    supportsApiKey: true,
  },
  ollama: {
    name: "Ollama",
    fullName: "Local Ollama",
    keyUrl: "https://ollama.com/download",
    keyLabel: "Download Ollama (local)",
    keyPlaceholder: "",
    needsKey: false,
    supportsSubscription: false,
    supportsApiKey: false,
  },
};

let llmSvgSeq = 0;
export function getLlmLogoSvg(provider, size = 15) {
  const p = (provider || "gemini").toLowerCase();
  if (p === "gemini" || p === "gemini-cli" || p === "antigravity" || p === "agy-cli") {
    const gid = `gem-grad-${++llmSvgSeq}`;
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <defs><linearGradient id="${gid}" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#4285F4"/><stop offset="52%" stop-color="#9B72CB"/><stop offset="100%" stop-color="#D96570"/>
      </linearGradient></defs>
      <path d="M12 1.5C12.35 7.2 16.8 11.65 22.5 12C16.8 12.35 12.35 16.8 12 22.5C11.65 16.8 7.2 12.35 1.5 12C7.2 11.65 11.65 7.2 12 1.5Z" fill="url(#${gid})"/>
    </svg>`;
  }
  if (p === "claude" || p === "anthropic" || p === "claude-cli") {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <g stroke="#D97757" stroke-width="2.1" stroke-linecap="round">
        <line x1="12" y1="2.2" x2="12" y2="8.6"/><line x1="12" y1="15.4" x2="12" y2="21.8"/>
        <line x1="2.2" y1="12" x2="8.6" y2="12"/><line x1="15.4" y1="12" x2="21.8" y2="12"/>
        <line x1="5.1" y1="5.1" x2="9.6" y2="9.6"/><line x1="14.4" y1="14.4" x2="18.9" y2="18.9"/>
        <line x1="18.9" y1="5.1" x2="14.4" y2="9.6"/><line x1="9.6" y1="14.4" x2="5.1" y2="18.9"/>
        <line x1="7.8" y1="3.2" x2="10.4" y2="8.8"/><line x1="16.2" y1="20.8" x2="13.6" y2="15.2"/>
        <line x1="20.8" y1="7.8" x2="15.2" y2="10.4"/><line x1="3.2" y1="16.2" x2="8.8" y2="13.6"/>
      </g>
    </svg>`;
  }
  if (p === "chatgpt" || p === "openai" || p === "codex-cli") {
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M22.28 9.82a5.98 5.98 0 0 0-.52-4.91 6.05 6.05 0 0 0-6.51-2.9A6.07 6.07 0 0 0 4.98 4.18a5.98 5.98 0 0 0-4 2.9 6.05 6.05 0 0 0 .74 7.1 5.98 5.98 0 0 0 .51 4.91 6.05 6.05 0 0 0 6.51 2.9A5.98 5.98 0 0 0 13.26 24a6.06 6.06 0 0 0 5.77-4.2 5.99 5.99 0 0 0 4-2.9 6.06 6.06 0 0 0-.75-7.08zm-9.02 12.61a4.48 4.48 0 0 1-2.88-1.04l.14-.08 4.78-2.76a.79.79 0 0 0 .39-.68v-6.74l2.02 1.17a.07.07 0 0 1 .04.05v5.58a4.5 4.5 0 0 1-4.49 4.5zM3.6 18.3a4.47 4.47 0 0 1-.54-3.01l.14.09 4.78 2.76a.77.77 0 0 0 .78 0l5.84-3.37v2.33a.08.08 0 0 1-.03.06l-4.84 2.79a4.5 4.5 0 0 1-6.13-1.65zM2.34 7.9a4.49 4.49 0 0 1 2.37-1.97V11.6a.77.77 0 0 0 .39.68l5.81 3.35-2.02 1.17a.08.08 0 0 1-.07 0l-4.83-2.79A4.5 4.5 0 0 1 2.34 7.9zm16.6 3.86L13.1 8.36l2.02-1.16a.08.08 0 0 1 .07 0l4.83 2.79a4.49 4.49 0 0 1-.68 8.1v-5.68a.79.79 0 0 0-.4-.65zm2.01-3.02l-.14-.09-4.77-2.78a.78.78 0 0 0-.79 0L9.41 9.23V6.9a.07.07 0 0 1 .03-.06l4.83-2.79a4.5 4.5 0 0 1 6.68 4.66zM8.31 12.86l-2.02-1.16a.08.08 0 0 1-.04-.06V6.07a4.5 4.5 0 0 1 7.38-3.45l-.14.08-4.78 2.76a.79.79 0 0 0-.39.68zm1.1-2.36l2.6-1.5 2.6 1.5v3l-2.6 1.5-2.6-1.5z"/>
    </svg>`;
  }
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M8 3.5c-.8 0-1.5 1.3-1.5 3.2V9c-1.5 1.1-2.5 2.9-2.5 5 0 3.6 3.1 6.5 8 6.5s8-2.9 8-6.5c0-2.1-1-3.9-2.5-5V6.7c0-1.9-.7-3.2-1.5-3.2s-1.7 1.2-2.2 3c-.6-.2-1.2-.3-1.8-.3s-1.2.1-1.8.3C9.7 4.7 8.8 3.5 8 3.5z"/>
    <circle cx="9.2" cy="13.2" r="1" fill="currentColor" stroke="none"/><circle cx="14.8" cy="13.2" r="1" fill="currentColor" stroke="none"/>
    <path d="M10.5 16.2c.6.5 2.4.5 3 0"/>
  </svg>`;
}

export const $ = (id) => document.getElementById(id);

export const state = {
  env: null,
  aiConfig: { provider: "gemini", autoApply: false, appMode: "edit", effort: "low", fastMode: true, warmed: false, providers: {}, detectedClis: [] },
  aiHistory: [],
  aiChatSessionId: "chat-" + Date.now(),
  aiWarmedOnce: false,
  aiWarmupPromise: null,
  aiBusy: false,
  projects: [],
  projectId: null,
  project: null,
  fileTree: [],
  texFiles: [],
  currentFile: null,
  currentFullPath: "",
  isBinary: false,
  savedContent: "",
  dirty: false,
  pendingExternal: null,
  compiling: false,
  build: null,
  pdfMode: "images",
  zoom: null,
  lastPanDragAt: 0,
  handToolLocked: false,
  ctrlPanHeld: false,
  spacePanHeld: false,
  textLayerCache: null,
  textLayerBuildId: null,
  twoUp: false,
  wrap: true,
  layout: "split",
  activeLine: 1,
  errLines: new Set(),
  warnLines: new Set(),
  flashLines: new Set(),
  findMatches: [],
  findIdx: -1,
  acItems: [],
  acIdx: 0,
  acStartPos: 0,
  autoCompileTimer: null,
  selectedTemplate: "starter",
  projectModalMode: "template",
  collapsedDirs: new Set(),
  uploadTargetDir: "",
  pendingImportZipFile: null,
  sse: null,
  updateInfo: null,
  updatePrefs: { autoUpdate: false, dontBother: false },
  gdriveStatus: null,
  diffActionFn: null,
};

export const el = {
  sidebar: $("sidebar"),
  splitLeft: $("split-left"),
  splitRight: $("split-right"),
  editorPane: $("editor-pane"),
  previewPane: $("preview-pane"),
  aiDrawer: $("ai-drawer"),
  aiToggleBtn: $("ai-toggle-btn"),
  aiBtnLogo: $("ai-btn-logo"),
  aiBtnLabel: $("ai-btn-label"),
  aiHeaderLogo: $("ai-header-logo"),
  aiHeaderName: $("ai-header-name"),
  aiWarmDot: $("ai-warm-dot"),
  aiWarmupCard: $("ai-warmup-card"),
  aiWarmupTitle: $("ai-warmup-title"),
  aiWarmupSub: $("ai-warmup-sub"),
  aiModelWrap: $("ai-model-wrap"),
  aiModelTrigger: $("ai-model-trigger"),
  aiModelLabel: $("ai-model-label"),
  aiModelMenu: $("ai-model-menu"),
  aiEffortWrap: $("ai-effort-wrap"),
  aiEffortTrigger: $("ai-effort-trigger"),
  aiEffortLabel: $("ai-effort-label"),
  aiEffortMenu: $("ai-effort-menu"),
  aiModeWrap: $("ai-mode-wrap"),
  aiModeTrigger: $("ai-mode-trigger"),
  aiModeLabel: $("ai-mode-label"),
  aiModeMenu: $("ai-mode-menu"),
  aiProviderBar: $("ai-provider-bar"),
  aiSettingsPanel: $("ai-settings-panel"),
  aiModelInput: $("ai-model-input"),
  aiKeyField: $("ai-key-field"),
  aiKeyInput: $("ai-key-input"),
  aiKeyHint: $("ai-key-hint"),
  aiBaseUrlField: $("ai-baseurl-field"),
  aiBaseUrlInput: $("ai-baseurl-input"),
  aiTestStatus: $("ai-test-status"),
  aiConnectCard: $("ai-connect-card"),
  aiMessages: $("ai-messages"),
  aiPromptInput: $("ai-prompt-input"),
  aiSelHint: $("ai-sel-hint"),
  aiSendBtn: $("ai-send-btn"),
  aiBody: $("ai-body"),
  fixErrorsAiBtn: $("fix-errors-ai-btn"),
  updatePill: $("update-pill"),
  settingsModal: $("settings-modal"),
  texSetupModal: $("tex-setup-modal"),
  updateModal: $("update-modal"),
  aiInstallModal: $("ai-install-modal"),
  projectSelect: $("project-select"),
  engineSelect: $("engine-select"),
  autoToggle: $("autocompile-toggle"),
  compileBtn: $("compile-btn"),
  compileIcon: $("compile-icon"),
  compileLabel: $("compile-label"),
  diagPill: $("diag-pill"),
  livePill: $("live-pill"),
  sidebarFiles: $("sidebar-files"),
  sidebarOutline: $("sidebar-outline"),
  sidebarHistory: $("sidebar-history"),
  toolbarFiles: $("sidebar-toolbar-files"),
  toolbarHistory: $("sidebar-toolbar-history"),
  diskPathText: $("disk-path-text"),
  currentFileName: $("current-file-name"),
  dirtyDot: $("dirty-dot"),
  conflictBanner: $("conflict-banner"),
  missingPkgBanner: $("missing-pkg-banner"),
  missingPkgText: $("missing-pkg-text"),
  installPkgBtn: $("install-pkg-btn"),
  findBar: $("find-bar"),
  findInput: $("find-input"),
  replaceInput: $("replace-input"),
  findCount: $("find-count"),
  findCase: $("find-case"),
  editorSurface: $("editor-surface"),
  binaryPreview: $("binary-preview"),
  binaryImg: $("binary-img"),
  binaryMeta: $("binary-meta"),
  gutter: $("gutter"),
  codeStack: $("code-stack"),
  codeHighlight: $("code-highlight"),
  textarea: $("code-textarea"),
  autocomplete: $("autocomplete"),
  logDrawer: $("log-drawer"),
  logIssues: $("log-issues"),
  logRaw: $("log-raw"),
  rawLogPre: $("raw-log-pre"),
  issuesCount: $("issues-count"),
  statCursor: $("stat-cursor"),
  statWords: $("stat-words"),
  statLines: $("stat-lines"),
  statBuild: $("stat-build"),
  pdfViewport: $("pdf-viewport"),
  pdfEmpty: $("pdf-empty"),
  pdfPages: $("pdf-pages"),
  zoomHud: $("zoom-hud"),
  nativePdfWrap: $("native-pdf-wrap"),
  nativePdfObj: $("native-pdf-obj"),
  pdfPageInfo: $("pdf-page-info"),
  zoomFitBtn: $("zoom-fit-btn"),
  twoupBtn: $("twoup-btn"),
  handToolBtn: $("hand-tool-btn"),
  wrapBtn: $("wrap-btn"),
  projectModal: $("project-modal"),
  tplGrid: $("tpl-grid"),
  diffModal: $("diff-modal"),
  diffModalTitle: $("diff-modal-title"),
  diffModalContent: $("diff-modal-content"),
  diffModalAction: $("diff-modal-action"),
  toast: $("toast"),
};

/** Full 5-character HTML escaping (safe for text nodes AND quoted attributes). */
export function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** Only allow http(s) URLs in external anchor tags and window.open calls. */
export function isSafeHttpUrl(url) {
  try {
    const parsed = new URL(String(url), window.location.origin);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_) {
    return false;
  }
}

let toastTimer = null;
export function showToast(msg, duration = 2800) {
  el.toast.textContent = msg;
  el.toast.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.toast.classList.remove("visible"), duration);
}

let zoomHudTimer = null;
export function showZoomHud(label) {
  el.zoomHud.textContent = label;
  el.zoomHud.classList.add("visible");
  clearTimeout(zoomHudTimer);
  zoomHudTimer = setTimeout(() => el.zoomHud.classList.remove("visible"), 1000);
}

/** JSON fetch wrapper with CSRF header. */
export async function api(url, opts = {}) {
  const headers = {
    "X-HonTex-Requested-With": "1",
    ...(opts.body ? { "Content-Type": "application/json" } : {}),
    ...(opts.headers || {}),
  };
  const res = await fetch(url, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

export function renderUnifiedDiffHtml(diffText) {
  return String(diffText || "").split("\n").map((line) => {
    if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) {
      return `<span class="diff-hunk">${escapeHtml(line)}</span>`;
    }
    if (line.startsWith("+")) return `<span class="diff-add">${escapeHtml(line)}</span>`;
    if (line.startsWith("-")) return `<span class="diff-del">${escapeHtml(line)}</span>`;
    return `<span>${escapeHtml(line)}\n</span>`;
  }).join("");
}

export function openDiffModal(title, diffText, onRestore) {
  el.diffModalTitle.textContent = title;
  el.diffModalContent.innerHTML = renderUnifiedDiffHtml(diffText);
  state.diffActionFn = onRestore || null;
  el.diffModalAction.style.display = onRestore ? "inline-flex" : "none";
  el.diffModal.classList.add("visible");
}

export function closeDiffModal() {
  el.diffModal.classList.remove("visible");
  state.diffActionFn = null;
}

function formatInlineMd(s) {
  return escapeHtml(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

export function renderSimpleMarkdown(mdText) {
  const blocks = [];
  const fenced = String(mdText || "").replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = blocks.length;
    blocks.push({ lang, code });
    return `@@CODEBLOCK_${idx}@@`;
  });
  let html = "";
  let inList = false;
  for (const raw of fenced.split("\n")) {
    const trimmed = raw.trim();
    if (/^@@CODEBLOCK_(\d+)@@$/.test(trimmed)) {
      if (inList) { html += "</ul>"; inList = false; }
      html += trimmed;
      continue;
    }
    if (/^[-*]\s+/.test(trimmed)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${formatInlineMd(trimmed.replace(/^[-*]\s+/, ""))}</li>`;
    } else if (!trimmed) {
      if (inList) { html += "</ul>"; inList = false; }
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += `<p>${formatInlineMd(raw)}</p>`;
    }
  }
  if (inList) html += "</ul>";
  blocks.forEach((b, idx) => {
    html = html.replace(`@@CODEBLOCK_${idx}@@`, `<pre><code>${escapeHtml(b.code)}</code></pre>`);
  });
  return html;
}
