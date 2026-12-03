/**
 * LaTeX editor surface: syntax highlighter, wrapped-line gutter, outline,
 * autocomplete, Find & Replace, project file tree, and snapshot history.
 */

import {
  BASE_COMPLETIONS,
  ICONS,
  api,
  closeDiffModal,
  el,
  escapeHtml,
  openDiffModal,
  showToast,
  state,
} from "./state.js";

let _compileCallback = () => {};
export function setEditorCompileCallback(fn) {
  _compileCallback = fn;
}

export function highlightLine(rawLine) {
  if (!rawLine) return "\u200B";
  let code = rawLine;
  let comment = "";
  for (let i = 0; i < rawLine.length; i++) {
    if (rawLine[i] === "%") {
      let bs = 0;
      for (let k = i - 1; k >= 0 && rawLine[k] === "\\"; k--) bs++;
      if (bs % 2 === 0) {
        code = rawLine.slice(0, i);
        comment = rawLine.slice(i);
        break;
      }
    }
  }

  let html = "";
  let i = 0;
  const n = code.length;
  while (i < n) {
    const ch = code[i];
    if (ch === "$") {
      const dbl = code[i + 1] === "$";
      const delim = dbl ? "$$" : "$";
      const end = code.indexOf(delim, i + delim.length);
      if (end !== -1) {
        html += `<span class="tok-math">${escapeHtml(code.slice(i, end + delim.length))}</span>`;
        i = end + delim.length;
        continue;
      }
      html += `<span class="tok-math">$</span>`;
      i++;
      continue;
    }
    if (ch === "\\") {
      const envMatch = code.slice(i).match(/^\\(begin|end)\{([^}]*)\}/);
      if (envMatch) {
        html += `<span class="tok-env">\\${envMatch[1]}</span><span class="tok-brace">{</span><span class="tok-env">${escapeHtml(envMatch[2])}</span><span class="tok-brace">}</span>`;
        i += envMatch[0].length;
        continue;
      }
      const cmdMatch = code.slice(i).match(/^\\[a-zA-Z@]+\*?/);
      if (cmdMatch) {
        html += `<span class="tok-cmd">${escapeHtml(cmdMatch[0])}</span>`;
        i += cmdMatch[0].length;
        continue;
      }
      if (i + 1 < n) {
        html += `<span class="tok-esc">${escapeHtml(code.slice(i, i + 2))}</span>`;
        i += 2;
        continue;
      }
    }
    if (ch === "{" || ch === "}") { html += `<span class="tok-brace">${ch}</span>`; i++; continue; }
    if (ch === "[" || ch === "]") { html += `<span class="tok-opt">${ch}</span>`; i++; continue; }
    let j = i + 1;
    while (j < n && !"\\${}[]".includes(code[j])) j++;
    html += escapeHtml(code.slice(i, j));
    i = j;
  }

  if (comment) html += `<span class="tok-comment">${escapeHtml(comment)}</span>`;
  return html || "\u200B";
}

function renderLineWithFind(rawLine, lineStart) {
  if (!el.findBar.classList.contains("visible") || !state.findMatches.length) {
    return highlightLine(rawLine);
  }
  const lineEnd = lineStart + rawLine.length;
  const hits = [];
  for (let k = 0; k < state.findMatches.length; k++) {
    const m = state.findMatches[k];
    if (m.end <= lineStart) continue;
    if (m.start >= lineEnd) break;
    hits.push({ s: Math.max(0, m.start - lineStart), e: Math.min(rawLine.length, m.end - lineStart), isCur: k === state.findIdx });
  }
  if (!hits.length) return highlightLine(rawLine);
  let out = "";
  let pos = 0;
  for (const h of hits) {
    if (h.s > pos) out += highlightLine(rawLine.slice(pos, h.s));
    const cls = h.isCur ? "find-hit find-hit-cur" : "find-hit";
    out += `<mark class="${cls}">${escapeHtml(rawLine.slice(h.s, h.e))}</mark>`;
    pos = h.e;
  }
  if (pos < rawLine.length) out += highlightLine(rawLine.slice(pos));
  return out || "\u200B";
}

let gutterRaf = null;
export function scheduleGutterSync() {
  if (gutterRaf) cancelAnimationFrame(gutterRaf);
  gutterRaf = requestAnimationFrame(() => {
    gutterRaf = null;
    const codeSpans = el.codeHighlight.children;
    const gDivs = el.gutter.children;
    const count = Math.min(codeSpans.length, gDivs.length);
    if (state.wrap) {
      for (let i = 0; i < count; i++) {
        const h = codeSpans[i].getBoundingClientRect().height;
        if (h > 0) gDivs[i].style.height = h + "px";
      }
    } else {
      for (let i = 0; i < count; i++) gDivs[i].style.height = "";
    }
    el.gutter.scrollTop = el.textarea.scrollTop;
  });
}

export function renderHighlightAndGutter() {
  const text = el.textarea.value;
  const lines = text.split("\n");
  const htmlParts = new Array(lines.length);
  const gutterParts = new Array(lines.length);
  let offset = 0;

  for (let idx = 0; idx < lines.length; idx++) {
    const ln = idx + 1;
    let cls = "code-line";
    if (state.errLines.has(ln)) cls += " err-line";
    else if (state.warnLines.has(ln)) cls += " warn-line";
    else if (state.flashLines.has(ln)) cls += " flash-line";
    else if (ln === state.activeLine) cls += " active-line";

    htmlParts[idx] = `<span class="${cls}" data-line="${ln}">${renderLineWithFind(lines[idx], offset)}</span>`;
    offset += lines[idx].length + 1;

    let marker = "";
    if (state.errLines.has(ln)) marker = `<span class="marker marker-err" title="Error on line ${ln}"></span>`;
    else if (state.warnLines.has(ln)) marker = `<span class="marker marker-warn" title="Warning on line ${ln}"></span>`;
    const gCls = ln === state.activeLine ? "gutter-line active-ln" : "gutter-line";
    gutterParts[idx] = `<div class="${gCls}" data-line="${ln}">${marker}<span>${ln}</span></div>`;
  }

  el.codeHighlight.innerHTML = htmlParts.join("");
  el.gutter.innerHTML = gutterParts.join("");
  el.statLines.textContent = `${lines.length} lines`;
  updateWordCount(text);
  scheduleGutterSync();
  renderOutline(lines);
}

function updateWordCount(text) {
  const stripped = text
    .replace(/(^|[^\\])%.*$/gm, " ")
    .replace(/\\[a-zA-Z@]+\*?(?:\[[^\]]*\])?/g, " ")
    .replace(/[{}[\]\\~]/g, " ");
  const words = stripped.trim() ? stripped.trim().split(/\s+/).length : 0;
  el.statWords.textContent = `${words} words`;
}

export function updateSelectionHint() {
  const sel = el.textarea.value.slice(el.textarea.selectionStart, el.textarea.selectionEnd);
  if (sel.trim()) {
    const cnt = sel.split("\n").length;
    el.aiSelHint.textContent = `Selection: ${cnt} line${cnt === 1 ? "" : "s"} (${sel.length} chars)`;
    el.aiSelHint.style.color = "var(--purple)";
  } else {
    el.aiSelHint.textContent = state.currentFile ? `Context: ${state.currentFile}` : "Whole file context";
    el.aiSelHint.style.color = "var(--text-dim)";
  }
}

export function updateCursorStats() {
  const pos = el.textarea.selectionStart || 0;
  const lines = el.textarea.value.slice(0, pos).split("\n");
  const ln = lines.length;
  const col = lines[lines.length - 1].length + 1;
  el.statCursor.textContent = `Ln ${ln}, Col ${col}`;
  updateSelectionHint();

  if (ln !== state.activeLine) {
    const prevCode = el.codeHighlight.querySelector(`.code-line[data-line="${state.activeLine}"]`);
    const prevGut = el.gutter.querySelector(`.gutter-line[data-line="${state.activeLine}"]`);
    if (prevCode) prevCode.classList.remove("active-line");
    if (prevGut) prevGut.classList.remove("active-ln");
    state.activeLine = ln;
    const curCode = el.codeHighlight.querySelector(`.code-line[data-line="${ln}"]`);
    const curGut = el.gutter.querySelector(`.gutter-line[data-line="${ln}"]`);
    if (curCode && !state.errLines.has(ln) && !state.warnLines.has(ln)) curCode.classList.add("active-line");
    if (curGut) curGut.classList.add("active-ln");
  }
}

export function jumpToLine(lineNum) {
  const lines = el.textarea.value.split("\n");
  const target = Math.max(1, Math.min(lineNum, lines.length));
  let charOffset = 0;
  for (let i = 0; i < target - 1; i++) charOffset += lines[i].length + 1;
  el.textarea.focus();
  el.textarea.setSelectionRange(charOffset, charOffset + (lines[target - 1] || "").length);
  updateCursorStats();

  const span = el.codeHighlight.querySelector(`.code-line[data-line="${target}"]`);
  if (span) {
    el.textarea.scrollTop = Math.max(0, span.offsetTop - el.textarea.clientHeight / 3);
    el.codeHighlight.scrollTop = el.textarea.scrollTop;
    el.gutter.scrollTop = el.textarea.scrollTop;
  }
}

function renderOutline(lines) {
  const items = [];
  const rx = /\\(part|chapter|section|subsection|subsubsection)\*?\{([^}]*)\}/;
  for (let i = 0; i < lines.length; i++) {
    const m = lines[i].replace(/(^|[^\\])%.*$/, "").match(rx);
    if (m) {
      const kind = m[1];
      const lvl = kind === "part" || kind === "chapter" || kind === "section" ? 1 : kind === "subsection" ? 2 : 3;
      items.push({ title: m[2].trim(), line: i + 1, lvl });
    }
  }
  if (!items.length) {
    el.sidebarOutline.innerHTML = `<div style="padding:12px;color:var(--text-dim);font-size:12px;">No \\section{} headings found.</div>`;
    return;
  }
  el.sidebarOutline.innerHTML = items.map((it) => `
    <div class="outline-item outline-lvl-${it.lvl}" data-line="${it.line}">
      <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(it.title)}</span>
      <span class="ln">${it.line}</span>
    </div>
  `).join("");
  el.sidebarOutline.querySelectorAll(".outline-item").forEach((node) => {
    node.addEventListener("click", () => jumpToLine(parseInt(node.dataset.line, 10)));
  });
}

// --- Autocomplete ---

function getDynamicCompletions() {
  const text = el.textarea.value;
  const customs = [];
  const seen = new Set(BASE_COMPLETIONS.map((c) => c.label));
  const rx = /\\(?:re)?newcommand\{\\([a-zA-Z]+)\}(?:\[(\d+)\])?/g;
  let m;
  while ((m = rx.exec(text)) !== null) {
    const name = "\\" + m[1];
    const argc = parseInt(m[2] || "0", 10);
    const label = name + (argc > 0 ? "{}".repeat(Math.min(argc, 4)) : "");
    if (!seen.has(label)) {
      seen.add(label);
      customs.push({
        insert: argc > 0 ? name + "{" : name,
        close: argc > 0 ? "}" + "{}".repeat(Math.min(argc - 1, 3)) : "",
        label,
        desc: "Custom macro",
      });
    }
  }
  return [...customs, ...BASE_COMPLETIONS];
}

export function updateAutocomplete(forceOpen = false) {
  const pos = el.textarea.selectionStart;
  const m = el.textarea.value.slice(0, pos).match(/(\\[a-zA-Z]*)$/);
  if (!m || (!forceOpen && m[1].length < 2)) { closeAutocomplete(); return; }
  const query = m[1].toLowerCase();
  const matches = getDynamicCompletions().filter((c) => c.label.toLowerCase().startsWith(query)).slice(0, 12);
  if (!matches.length) { closeAutocomplete(); return; }
  state.acItems = matches;
  state.acIdx = 0;
  state.acStartPos = pos - m[1].length;
  renderAutocomplete();
}

export function renderAutocomplete() {
  el.autocomplete.innerHTML = state.acItems.map((it, idx) => `
    <div class="ac-item ${idx === state.acIdx ? "selected" : ""}" data-idx="${idx}">
      <span>${escapeHtml(it.label)}</span>
      <span class="ac-desc">${escapeHtml(it.desc)}</span>
    </div>
  `).join("");
  const topPx = Math.min(el.editorSurface.clientHeight - 230, Math.max(24, (state.activeLine * 21.6) - el.textarea.scrollTop + 26));
  el.autocomplete.style.top = topPx + "px";
  el.autocomplete.style.left = "76px";
  el.autocomplete.classList.add("visible");
  el.autocomplete.querySelectorAll(".ac-item").forEach((node) => {
    node.addEventListener("mousedown", (e) => { e.preventDefault(); acceptAutocomplete(parseInt(node.dataset.idx, 10)); });
  });
}

export function acceptAutocomplete(idx) {
  const item = state.acItems[idx];
  if (!item) return;
  const pos = el.textarea.selectionStart;
  const val = el.textarea.value;
  el.textarea.value = val.slice(0, state.acStartPos) + item.insert + item.close + val.slice(pos);
  const caret = state.acStartPos + item.insert.length;
  el.textarea.setSelectionRange(caret, caret);
  closeAutocomplete();
  onEditorInput();
}

export function closeAutocomplete() {
  el.autocomplete.classList.remove("visible");
  state.acItems = [];
}

// --- Find & Replace ---

export function openFindBar() {
  el.findBar.classList.add("visible");
  const sel = el.textarea.value.slice(el.textarea.selectionStart, el.textarea.selectionEnd);
  if (sel && !sel.includes("\n") && sel.length < 80) el.findInput.value = sel;
  el.findInput.focus();
  el.findInput.select();
  computeFindMatches(true);
}

export function closeFindBar(focusEditor = true) {
  const activeMatch = state.findIdx >= 0 ? state.findMatches[state.findIdx] : null;
  el.findBar.classList.remove("visible");
  state.findMatches = [];
  state.findIdx = -1;
  renderHighlightAndGutter();
  if (focusEditor) {
    el.textarea.focus();
    if (activeMatch) {
      el.textarea.setSelectionRange(activeMatch.start, activeMatch.end);
      updateCursorStats();
    }
  }
}

function scrollToFindMatch(m, stealFocus = false) {
  if (!m) return;
  const ln = el.textarea.value.slice(0, m.start).split("\n").length;
  state.activeLine = ln;
  renderHighlightAndGutter();
  if (stealFocus) {
    el.textarea.focus();
    el.textarea.setSelectionRange(m.start, m.end);
    updateCursorStats();
  }
  const span = el.codeHighlight.querySelector(`.code-line[data-line="${ln}"]`);
  if (span) {
    el.textarea.scrollTop = Math.max(0, span.offsetTop - el.textarea.clientHeight / 3);
    el.codeHighlight.scrollTop = el.textarea.scrollTop;
    el.gutter.scrollTop = el.textarea.scrollTop;
  }
}

export function computeFindMatches(autoJump = true) {
  const q = el.findInput.value;
  state.findMatches = [];
  state.findIdx = -1;
  if (!q) {
    el.findCount.textContent = "0 matches";
    renderHighlightAndGutter();
    return;
  }
  const hay = el.findCase.checked ? el.textarea.value : el.textarea.value.toLowerCase();
  const needle = el.findCase.checked ? q : q.toLowerCase();
  let idx = hay.indexOf(needle);
  while (idx !== -1) {
    state.findMatches.push({ start: idx, end: idx + q.length });
    idx = hay.indexOf(needle, idx + Math.max(1, needle.length));
  }
  if (!state.findMatches.length) {
    el.findCount.textContent = "0 matches";
    renderHighlightAndGutter();
    return;
  }
  if (autoJump) {
    state.findIdx = 0;
    el.findCount.textContent = `1 / ${state.findMatches.length}`;
    scrollToFindMatch(state.findMatches[0], false);
  } else {
    el.findCount.textContent = `${state.findMatches.length} match${state.findMatches.length === 1 ? "" : "es"}`;
    renderHighlightAndGutter();
  }
}

export function stepFind(dir) {
  if (!state.findMatches.length) computeFindMatches(false);
  if (!state.findMatches.length) return;
  state.findIdx = (state.findIdx + dir + state.findMatches.length) % state.findMatches.length;
  el.findCount.textContent = `${state.findIdx + 1} / ${state.findMatches.length}`;
  scrollToFindMatch(state.findMatches[state.findIdx], false);
}

export function replaceCurrentMatch() {
  if (state.findIdx < 0 || !state.findMatches[state.findIdx]) { stepFind(1); return; }
  const m = state.findMatches[state.findIdx];
  const rep = el.replaceInput.value;
  const v = el.textarea.value;
  el.textarea.value = v.slice(0, m.start) + rep + v.slice(m.end);
  el.textarea.setSelectionRange(m.start, m.start + rep.length);
  onEditorInput();
  computeFindMatches(true);
}

export function replaceAllMatches() {
  const q = el.findInput.value;
  if (!q) return;
  const rep = el.replaceInput.value;
  const flags = el.findCase.checked ? "g" : "gi";
  const escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const count = (el.textarea.value.match(new RegExp(escaped, flags)) || []).length;
  if (!count) return;
  el.textarea.value = el.textarea.value.replace(new RegExp(escaped, flags), () => rep);
  onEditorInput();
  computeFindMatches(false);
  showToast(`Replaced ${count} occurrence${count === 1 ? "" : "s"}`);
}

// --- LaTeX Insert Helpers ---

export function wrapOrInsert(kind) {
  const ta = el.textarea;
  const start = ta.selectionStart;
  const end = ta.selectionEnd;
  const val = ta.value;
  const sel = val.slice(start, end);

  if (kind === "comment") {
    const lineStart = val.lastIndexOf("\n", start - 1) + 1;
    const lineEndIdx = val.indexOf("\n", end);
    const lineEnd = lineEndIdx === -1 ? val.length : lineEndIdx;
    const lines = val.slice(lineStart, lineEnd).split("\n");
    const allCommented = lines.every((l) => /^\s*%/.test(l) || !l.trim());
    const updated = lines.map((l) => (allCommented ? l.replace(/^(\s*)%\s?/, "$1") : (l.trim() ? "% " + l : l))).join("\n");
    ta.value = val.slice(0, lineStart) + updated + val.slice(lineEnd);
    ta.setSelectionRange(lineStart, lineStart + updated.length);
    onEditorInput();
    return;
  }

  const snippets = {
    bold: [`\\textbf{`, `}`, sel || "bold text"],
    italic: [`\\textit{`, `}`, sel || "italic text"],
    section: [`\\section{`, `}\n`, sel || "Section Title"],
    link: [`\\href{https://example.com}{`, `}`, sel || "Link text"],
    list: [`\\begin{itemize}\n  \\item `, `\n\\end{itemize}\n`, sel || "Item"],
    math: [`\\begin{equation}\n  `, `\n\\end{equation}\n`, sel || "E = mc^2"],
    figure: [`\\begin{figure}[htbp]\n  \\centering\n  \\includegraphics[width=0.8\\linewidth]{`, `}\n  \\caption{Caption}\n  \\label{fig:name}\n\\end{figure}\n`, sel || "image.png"],
    table: [`\\begin{table}[htbp]\n  \\centering\n  \\begin{tabular}{ll}\n    Column 1 & Column 2 \\\\\n    \\hline\n    `, ` & Value \\\\\n  \\end{tabular}\n  \\caption{Caption}\n\\end{table}\n`, sel || "Row 1"],
  };
  const s = snippets[kind];
  if (!s) return;
  ta.value = val.slice(0, start) + s[0] + s[2] + s[1] + val.slice(end);
  ta.focus();
  ta.setSelectionRange(start + s[0].length, start + s[0].length + s[2].length);
  onEditorInput();
}

// --- Files & Snapshots ---

export function setDirty(flag) {
  state.dirty = flag;
  el.dirtyDot.classList.toggle("visible", flag);
}

export async function saveCurrentFile() {
  if (!state.projectId || !state.currentFile || state.isBinary) return;
  const content = el.textarea.value;
  await api(`/api/projects/${encodeURIComponent(state.projectId)}/file`, {
    method: "PUT",
    body: JSON.stringify({ path: state.currentFile, content }),
  });
  state.savedContent = content;
  setDirty(false);
}

export function onEditorInput() {
  setDirty(el.textarea.value !== state.savedContent);
  renderHighlightAndGutter();
  updateCursorStats();
  if (el.findBar.classList.contains("visible")) computeFindMatches(false);
  if (el.autoToggle.checked && state.currentFile && state.currentFile.endsWith(".tex")) {
    clearTimeout(state.autoCompileTimer);
    state.autoCompileTimer = setTimeout(() => _compileCallback(false, true), 1100);
  }
}

export async function refreshFileTree() {
  if (!state.projectId) return;
  const data = await api(`/api/projects/${encodeURIComponent(state.projectId)}/files`);
  state.fileTree = data.tree;
  state.texFiles = data.texFiles;
  state.project = data.project;
  renderFileTree();
}

export function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
    reader.readAsDataURL(file);
  });
}

export async function uploadFilesToProject(fileList, targetDir = "") {
  const files = Array.from(fileList || []);
  if (!files.length || !state.projectId) return;
  const prefix = targetDir ? targetDir.replace(/\/+$/, "") + "/" : "";
  let uploaded = 0;
  for (const f of files) {
    const b64 = await fileToBase64(f);
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/files/upload`, {
      method: "POST",
      body: JSON.stringify({ path: prefix + f.name, base64: b64 }),
    });
    uploaded++;
  }
  await refreshFileTree();
  const dest = targetDir ? ` to ${targetDir}/` : "";
  showToast(`Uploaded ${uploaded} file${uploaded === 1 ? "" : "s"}${dest}`);
}

function getFileIconInfo(ext) {
  const e = (ext || "").toLowerCase();
  if (e === ".tex" || e === ".ltx") return { icon: ICONS.tex, cls: "ico-tex" };
  if (e === ".bib" || e === ".bst") return { icon: ICONS.bib, cls: "ico-bib" };
  if ([".sty", ".cls", ".def", ".cfg", ".tikz"].includes(e)) return { icon: ICONS.style, cls: "ico-style" };
  if (e === ".pdf") return { icon: ICONS.pdf, cls: "ico-pdf" };
  if ([".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".eps"].includes(e)) return { icon: ICONS.img, cls: "ico-img" };
  return { icon: ICONS.file, cls: "ico-file" };
}

export function renderFileTree() {
  const mainFile = state.project ? state.project.mainFile : "";

  function renderNodes(nodes, depth) {
    return nodes.map((n) => {
      const pad = 8 + depth * 12;
      if (n.type === "dir") {
        const collapsed = state.collapsedDirs.has(n.path);
        const childCount = (n.children || []).length;
        return `
          <div class="tree-branch">
            <div class="tree-row tree-dir ${collapsed ? "collapsed" : "expanded"}" style="padding-left:${pad}px;" data-dir="${escapeHtml(n.path)}">
              <span class="tree-chevron">${ICONS.chevron}</span>
              <span class="file-ico ico-folder">${collapsed ? ICONS.folder : ICONS.folderOpen}</span>
              <span class="tree-name" title="${escapeHtml(n.path)}">${escapeHtml(n.name)}</span>
              <span class="row-actions">
                <button class="mini-act" data-act="upload-in" data-path="${escapeHtml(n.path)}" title="Upload files into ${escapeHtml(n.name)}/">${ICONS.upload}</button>
                <button class="mini-act" data-act="new-in" data-path="${escapeHtml(n.path)}" title="New file in ${escapeHtml(n.name)}/">${ICONS.plus}</button>
                <button class="mini-act" data-act="del" data-path="${escapeHtml(n.path)}" title="Delete folder">${ICONS.x}</button>
              </span>
            </div>
            ${!collapsed && childCount ? `<div class="tree-children" style="--depth:${depth};">${renderNodes(n.children, depth + 1)}</div>` : ""}
          </div>
        `;
      }
      const active = n.path === state.currentFile ? "active" : "";
      const isMain = n.path === mainFile;
      const { icon, cls } = getFileIconInfo(n.ext);
      return `
        <div class="tree-row tree-file ${active}" style="padding-left:${pad + 14}px;" data-file="${escapeHtml(n.path)}">
          <span class="file-ico ${cls}">${icon}</span>
          <span class="tree-name" title="${escapeHtml(n.path)}">${escapeHtml(n.name)}</span>
          ${isMain ? `<span class="main-tag">MAIN</span>` : ""}
          <span class="row-actions">
            ${n.ext === ".tex" && !isMain ? `<button class="mini-act" data-act="set-main" data-path="${escapeHtml(n.path)}" title="Set as main .tex">${ICONS.star}</button>` : ""}
            <button class="mini-act" data-act="rename" data-path="${escapeHtml(n.path)}" title="Rename">${ICONS.edit}</button>
            <button class="mini-act" data-act="del" data-path="${escapeHtml(n.path)}" title="Delete">${ICONS.x}</button>
          </span>
        </div>
      `;
    }).join("");
  }

  el.sidebarFiles.innerHTML = renderNodes(state.fileTree, 0) || `<div class="tree-empty">No files yet. Click Upload or + to add files.</div>`;
  el.sidebarFiles.querySelectorAll(".tree-row[data-dir]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest(".mini-act")) return;
      const dir = row.dataset.dir;
      if (state.collapsedDirs.has(dir)) state.collapsedDirs.delete(dir);
      else state.collapsedDirs.add(dir);
      renderFileTree();
    });
  });
  el.sidebarFiles.querySelectorAll(".tree-row[data-file]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest(".mini-act")) return;
      openFile(row.dataset.file);
    });
  });
  el.sidebarFiles.querySelectorAll(".mini-act").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const act = btn.dataset.act;
      const target = btn.dataset.path;
      if (act === "set-main") {
        await api(`/api/projects/${encodeURIComponent(state.projectId)}`, { method: "PATCH", body: JSON.stringify({ mainFile: target }) });
        showToast(`Main file set to ${target}`);
        await refreshFileTree();
      } else if (act === "upload-in") {
        state.uploadTargetDir = target;
        const inp = document.getElementById("upload-input");
        if (inp) inp.click();
      } else if (act === "new-in") {
        const name = prompt(`New file inside ${target}/:`, "section.tex");
        if (!name) return;
        const rel = `${target}/${name.trim()}`;
        state.collapsedDirs.delete(target);
        await api(`/api/projects/${encodeURIComponent(state.projectId)}/files/create`, { method: "POST", body: JSON.stringify({ path: rel, type: "file", content: "" }) });
        await refreshFileTree();
        await openFile(rel);
      } else if (act === "rename") {
        const next = prompt("Rename / move file to:", target);
        if (!next || next === target) return;
        await api(`/api/projects/${encodeURIComponent(state.projectId)}/files/rename`, { method: "POST", body: JSON.stringify({ oldPath: target, newPath: next.trim() }) });
        if (state.currentFile === target) state.currentFile = next.trim();
        await refreshFileTree();
        if (state.currentFile === next.trim()) await openFile(next.trim());
      } else if (act === "del") {
        if (!confirm(`Delete "${target}"?`)) return;
        await api(`/api/projects/${encodeURIComponent(state.projectId)}/file?path=${encodeURIComponent(target)}`, { method: "DELETE" });
        await refreshFileTree();
        if (state.currentFile === target && state.texFiles[0]) await openFile(state.texFiles[0]);
      }
    });
  });
}

export async function openFile(relPath) {
  if (state.dirty && state.currentFile && state.currentFile !== relPath) await saveCurrentFile();
  const data = await api(`/api/projects/${encodeURIComponent(state.projectId)}/file?path=${encodeURIComponent(relPath)}`);
  state.currentFile = relPath;
  state.currentFullPath = data.fullPath || "";
  state.isBinary = !!data.isBinary;
  state.pendingExternal = null;
  el.conflictBanner.classList.remove("visible");
  el.currentFileName.textContent = relPath;
  el.diskPathText.textContent = data.fullPath || relPath;
  el.diskPathText.title = data.fullPath || relPath;

  if (data.isBinary) {
    el.editorSurface.style.display = "none";
    el.binaryPreview.classList.add("visible");
    if ((data.mime || "").startsWith("image/")) {
      el.binaryImg.style.display = "block";
      el.binaryImg.src = `/api/projects/${encodeURIComponent(state.projectId)}/file?path=${encodeURIComponent(relPath)}&raw=1&t=${Date.now()}`;
    } else {
      el.binaryImg.style.display = "none";
    }
    el.binaryMeta.textContent = `${relPath} (${(data.size / 1024).toFixed(1)} KB · ${data.mime})`;
    setDirty(false);
  } else {
    el.binaryPreview.classList.remove("visible");
    el.editorSurface.style.display = "flex";
    state.savedContent = data.content || "";
    el.textarea.value = state.savedContent;
    setDirty(false);
    state.activeLine = 1;
    renderHighlightAndGutter();
    updateCursorStats();
  }
  renderFileTree();
}

export async function loadSnapshots() {
  if (!state.projectId) return;
  const data = await api(`/api/projects/${encodeURIComponent(state.projectId)}/snapshots`);
  const snaps = data.snapshots || [];
  if (!snaps.length) {
    el.sidebarHistory.innerHTML = `<div style="padding:12px;color:var(--text-dim);font-size:12px;">No snapshots yet. Automatic backups are saved before AI edits.</div>`;
    return;
  }
  el.sidebarHistory.innerHTML = snaps.map((s) => `
    <div class="snap-card">
      <div class="snap-title">${escapeHtml(s.label)}</div>
      <div class="snap-meta">${escapeHtml(s.timestamp)} &middot; ${s.fileCount} file${s.fileCount === 1 ? "" : "s"}</div>
      <div class="snap-btns">
        <button class="btn btn-sm" data-snap-diff="${escapeHtml(s.id)}">Diff</button>
        <button class="btn btn-sm btn-primary" data-snap-restore="${escapeHtml(s.id)}">Restore</button>
      </div>
    </div>
  `).join("");

  el.sidebarHistory.querySelectorAll("[data-snap-diff]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sid = btn.dataset.snapDiff;
      const targetFile = state.currentFile || (state.project && state.project.mainFile);
      const d = await api(`/api/projects/${encodeURIComponent(state.projectId)}/snapshots/${encodeURIComponent(sid)}/diff?path=${encodeURIComponent(targetFile)}`);
      openDiffModal(`Diff: ${targetFile} (Snapshot ${sid} vs Current)`, d.diff || "(No differences)", () => restoreSnapshot(sid, targetFile));
    });
  });
  el.sidebarHistory.querySelectorAll("[data-snap-restore]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sid = btn.dataset.snapRestore;
      if (!confirm("Restore project files from this snapshot? (Current version will be auto-backed up first.)")) return;
      await restoreSnapshot(sid, null);
    });
  });
}

export async function restoreSnapshot(sid, relPath) {
  await api(`/api/projects/${encodeURIComponent(state.projectId)}/snapshots/${encodeURIComponent(sid)}/restore`, {
    method: "POST",
    body: JSON.stringify(relPath ? { path: relPath } : {}),
  });
  closeDiffModal();
  await loadSnapshots();
  if (state.currentFile) await openFile(state.currentFile);
  await _compileCallback(false, false);
  showToast("Snapshot restored and recompiled");
}
