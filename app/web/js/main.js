/**
 * HonTex Frontend Entrypoint:
 * Wires modular Editor, Preview, AI Chat, Storage/Drive, and Settings controllers.
 */

import {
  $,
  api,
  closeDiffModal,
  el,
  escapeHtml,
  getLlmLogoSvg,
  openDiffModal,
  showToast,
  showZoomHud,
  state,
} from "./state.js";
import {
  acceptAutocomplete,
  closeAutocomplete,
  closeFindBar,
  computeFindMatches,
  fileToBase64,
  loadSnapshots,
  onEditorInput,
  openFile,
  openFindBar,
  refreshFileTree,
  renderAutocomplete,
  renderHighlightAndGutter,
  replaceAllMatches,
  replaceCurrentMatch,
  saveCurrentFile,
  scheduleGutterSync,
  setDirty,
  setEditorCompileCallback,
  stepFind,
  updateAutocomplete,
  updateCursorStats,
  updateSelectionHint,
  uploadFilesToProject,
  wrapOrInsert,
} from "./editor.js";
import {
  applyBuildResult,
  applyPdfZoom,
  bindPreviewPanAndZoom,
  compileProject,
  getPdfUrl,
  handleForwardSynctex,
  renderPdfPreview,
  saveAndCompile,
  stepZoom,
  syncPdfPageScaleVars,
  updateHandCursor,
} from "./preview.js";
import { applyAiConfigUI, bindAiEvents, handleAiConnectProgress, toggleAiDrawer } from "./ai.js";
import { bindStorageEvents, updateStorageBadge } from "./storage.js";
import {
  bindSettingsAndCrashEvents,
  checkForUpdates,
  handleTexInstallProgress,
  initTheme,
  refreshAccountsIfVisible,
  syncUpdatePrefsUI,
  updateSettingsTexUI,
} from "./settings.js";

// Break circular dependency cleanly: editor triggers compile via callback
setEditorCompileCallback((clean, saveFirst) => (saveFirst ? saveAndCompile(clean) : compileProject(clean)));

async function loadEnvAndProjects() {
  state.env = await api("/api/env");
  if (state.env.ai) applyAiConfigUI(state.env.ai);
  if (state.env.updatePrefs) {
    state.updatePrefs = {
      autoUpdate: !!state.env.updatePrefs.autoUpdate,
      dontBother: !!state.env.updatePrefs.dontBother,
    };
  }
  syncUpdatePrefsUI();
  if (state.env.version) {
    const vText = "v" + state.env.version;
    if ($("settings-version-label")) $("settings-version-label").textContent = vText;
    if ($("brand-version-tag")) $("brand-version-tag").textContent = vText;
  }
  updateSettingsTexUI();
  if (state.env.tools && !state.env.tools.pdflatex) {
    el.texSetupModal.classList.add("visible");
  }
  checkForUpdates(true, { onStartup: true });

  const data = await api("/api/projects");
  state.projects = data.projects;
  renderProjectSelect();
  renderTemplateCards();
  const targetId = state.projectId || data.activeProjectId || (state.projects[0] && state.projects[0].id);
  if (targetId) await selectProject(targetId);
}

function renderProjectSelect() {
  el.projectSelect.innerHTML = state.projects
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
    .join("");
  if (state.projectId) el.projectSelect.value = state.projectId;
}

async function selectProject(pid) {
  state.projectId = pid;
  state.project = state.projects.find((p) => p.id === pid) || null;
  el.projectSelect.value = pid;
  if (state.project) {
    el.engineSelect.value = state.project.engine || "pdflatex";
    el.autoToggle.checked = !!state.project.autoCompile;
    el.diskPathText.textContent = state.project.path;
    el.diskPathText.title = state.project.path;
    updateStorageBadge();
    await api(`/api/projects/${encodeURIComponent(pid)}`, {
      method: "PATCH",
      body: JSON.stringify({ activate: true }),
    }).catch(() => {});
  }
  await refreshFileTree();
  await loadSnapshots();

  const mainFile = (state.project && state.project.mainFile) || state.texFiles[0];
  if (mainFile) await openFile(mainFile);

  const status = await api(`/api/projects/${encodeURIComponent(pid)}/status`);
  if (status.build && status.build.pdfReady) {
    applyBuildResult(status.build);
  } else if (mainFile) {
    compileProject(false);
  }
}

function renderTemplateCards() {
  const tpls = (state.env && state.env.templates) || [];
  el.tplGrid.innerHTML = tpls.map((t) => `
    <button type="button" class="tpl-card ${t.id === state.selectedTemplate ? "selected" : ""}" data-tpl="${escapeHtml(t.id)}">
      <div class="tpl-name">${escapeHtml(t.label)}</div>
      <div class="tpl-desc">${escapeHtml(t.description)}</div>
    </button>
  `).join("");
  el.tplGrid.querySelectorAll(".tpl-card").forEach((c) => {
    c.addEventListener("click", () => {
      state.selectedTemplate = c.dataset.tpl;
      renderTemplateCards();
    });
  });
}

function applyLayoutMode(mode) {
  state.layout = mode;
  document.querySelectorAll("[data-layout]").forEach((b) => b.classList.toggle("active", b.dataset.layout === mode));
  el.editorPane.classList.toggle("hidden", mode === "preview");
  el.previewPane.classList.toggle("hidden", mode === "editor");
  el.splitRight.classList.toggle("hidden", mode !== "split");
  scheduleGutterSync();
}

function setupSplitters() {
  function makeDrag(splitter, onMove) {
    splitter.addEventListener("mousedown", (e) => {
      e.preventDefault();
      splitter.classList.add("dragging");
      const move = (ev) => onMove(ev);
      const up = () => {
        splitter.classList.remove("dragging");
        window.removeEventListener("mousemove", move);
        window.removeEventListener("mouseup", up);
        scheduleGutterSync();
      };
      window.addEventListener("mousemove", move);
      window.addEventListener("mouseup", up);
    });
  }
  makeDrag(el.splitLeft, (ev) => {
    el.sidebar.style.width = Math.max(176, Math.min(420, ev.clientX)) + "px";
  });
  makeDrag(el.splitRight, (ev) => {
    const wsRect = document.querySelector(".workspace").getBoundingClientRect();
    const sbW = el.sidebar.classList.contains("collapsed") ? 0 : el.sidebar.getBoundingClientRect().width + 4;
    const aiW = el.aiDrawer.classList.contains("visible") ? el.aiDrawer.getBoundingClientRect().width : 0;
    const avail = wsRect.width - sbW - aiW - 4;
    const editorW = Math.max(240, Math.min(avail - 240, ev.clientX - wsRect.left - sbW));
    const pct = (editorW / avail) * 100;
    el.editorPane.style.flex = `0 0 ${pct.toFixed(2)}%`;
    el.previewPane.style.flex = `1 1 ${(100 - pct).toFixed(2)}%`;
  });
}

function toggleSidebar() {
  el.sidebar.classList.toggle("collapsed");
  el.splitLeft.classList.toggle("hidden", el.sidebar.classList.contains("collapsed"));
  scheduleGutterSync();
}

function initResponsiveSidebar() {
  if (window.innerWidth < 880) {
    el.sidebar.classList.add("collapsed");
    el.splitLeft.classList.add("hidden");
  }
}

function connectSSE() {
  if (state.sse) state.sse.close();
  const es = new EventSource("/api/events");
  state.sse = es;

  es.onopen = () => {
    el.livePill.className = "pill pill-live hide-narrow";
    el.livePill.innerHTML = `<span class="dot"></span><span>Live</span>`;
  };
  es.onerror = () => {
    el.livePill.className = "pill pill-off hide-narrow";
    el.livePill.textContent = "Reconnecting...";
  };

  es.onmessage = async (evt) => {
    let msg;
    try { msg = JSON.parse(evt.data); } catch (_) { return; }
    if (msg.type === "tex-install-progress") {
      handleTexInstallProgress(msg);
      return;
    }
    if (msg.type === "ai-connect-progress") {
      handleAiConnectProgress(msg);
      refreshAccountsIfVisible(msg);
      return;
    }
    if (msg.projectId && msg.projectId !== state.projectId) return;

    if (msg.type === "tree-changed") {
      await refreshFileTree();
    } else if (msg.type === "external-file-changed") {
      loadSnapshots();
      if (msg.path === state.currentFile && !state.isBinary) {
        if (state.dirty) {
          state.pendingExternal = msg;
          el.conflictBanner.classList.add("visible");
          showToast("External / AI edit detected — check banner above editor", 4000);
        } else {
          const oldLines = el.textarea.value.split("\n");
          const newLines = (msg.content || "").split("\n");
          state.flashLines.clear();
          newLines.forEach((l, i) => { if (oldLines[i] !== l) state.flashLines.add(i + 1); });
          const prevScroll = el.textarea.scrollTop;
          state.savedContent = msg.content || "";
          el.textarea.value = state.savedContent;
          renderHighlightAndGutter();
          el.textarea.scrollTop = prevScroll;
          el.codeHighlight.scrollTop = prevScroll;
          el.gutter.scrollTop = prevScroll;
          setTimeout(() => { state.flashLines.clear(); renderHighlightAndGutter(); }, 1400);
          showToast(`Live-synced ${msg.path} (AI / disk edit) — recompiling...`);
          compileProject(false);
        }
      } else {
        showToast(`${msg.path} updated on disk — recompiling...`);
        compileProject(false);
      }
    }
  };
}

function bindCoreEvents() {
  // Editor surface events
  el.textarea.addEventListener("scroll", () => {
    el.codeHighlight.scrollTop = el.textarea.scrollTop;
    el.codeHighlight.scrollLeft = el.textarea.scrollLeft;
    el.gutter.scrollTop = el.textarea.scrollTop;
  });
  el.textarea.addEventListener("input", () => { onEditorInput(); updateAutocomplete(false); });
  el.textarea.addEventListener("click", () => { updateCursorStats(); closeAutocomplete(); });
  el.textarea.addEventListener("select", updateSelectionHint);
  el.textarea.addEventListener("keyup", (e) => {
    if (!["ArrowDown", "ArrowUp", "Enter", "Escape", "Tab"].includes(e.key)) updateCursorStats();
  });

  el.textarea.addEventListener("keydown", (e) => {
    if (el.autocomplete.classList.contains("visible")) {
      if (e.key === "ArrowDown") { e.preventDefault(); state.acIdx = (state.acIdx + 1) % state.acItems.length; renderAutocomplete(); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); state.acIdx = (state.acIdx - 1 + state.acItems.length) % state.acItems.length; renderAutocomplete(); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); acceptAutocomplete(state.acIdx); return; }
      if (e.key === "Escape") { e.preventDefault(); closeAutocomplete(); return; }
    }
    if ((e.ctrlKey || e.metaKey) && e.code === "Space") { e.preventDefault(); updateAutocomplete(true); return; }
    if (e.key === "Tab") {
      e.preventDefault();
      const ta = el.textarea;
      const start = ta.selectionStart;
      const end = ta.selectionEnd;
      const val = ta.value;
      if (start === end && !e.shiftKey) {
        ta.value = val.slice(0, start) + "  " + val.slice(end);
        ta.setSelectionRange(start + 2, start + 2);
      } else {
        const ls = val.lastIndexOf("\n", start - 1) + 1;
        const leIdx = val.indexOf("\n", end);
        const le = leIdx === -1 ? val.length : leIdx;
        const out = val.slice(ls, le).split("\n").map((l) => (e.shiftKey ? l.replace(/^  /, "") : "  " + l)).join("\n");
        ta.value = val.slice(0, ls) + out + val.slice(le);
        ta.setSelectionRange(ls, ls + out.length);
      }
      onEditorInput();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") { e.preventDefault(); wrapOrInsert("bold"); }
    else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "i") { e.preventDefault(); wrapOrInsert("italic"); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "/") { e.preventDefault(); wrapOrInsert("comment"); }
  });

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveAndCompile(false); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && document.activeElement !== el.aiPromptInput) { e.preventDefault(); saveAndCompile(false); }
    else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "a") { e.preventDefault(); toggleAiDrawer(); }
    else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === "f" || e.key.toLowerCase() === "h")) { e.preventDefault(); openFindBar(); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "\\") { e.preventDefault(); toggleSidebar(); }
    else if ((e.ctrlKey || e.metaKey) && e.key === "0") { e.preventDefault(); state.zoom = null; applyPdfZoom(); showZoomHud("Fit"); }
    else if (e.key === "Escape") {
      if (el.findBar.classList.contains("visible")) closeFindBar(true);
      else if (el.aiInstallModal && el.aiInstallModal.classList.contains("visible")) el.aiInstallModal.classList.remove("visible");
      else if (el.diffModal.classList.contains("visible")) closeDiffModal();
      else if (el.settingsModal.classList.contains("visible")) el.settingsModal.classList.remove("visible");
      else if ($("storage-modal").classList.contains("visible")) $("storage-modal").classList.remove("visible");
      else if (el.projectModal.classList.contains("visible")) el.projectModal.classList.remove("visible");
    }
  });

  // Header actions
  $("toggle-sidebar-btn").addEventListener("click", toggleSidebar);
  el.projectSelect.addEventListener("change", () => selectProject(el.projectSelect.value));
  el.compileBtn.addEventListener("click", () => saveAndCompile(false));
  el.engineSelect.addEventListener("change", async () => {
    if (!state.projectId) return;
    await api(`/api/projects/${encodeURIComponent(state.projectId)}`, { method: "PATCH", body: JSON.stringify({ engine: el.engineSelect.value }) });
    showToast(`Engine: ${el.engineSelect.value}`);
  });
  el.autoToggle.addEventListener("change", async () => {
    if (!state.projectId) return;
    await api(`/api/projects/${encodeURIComponent(state.projectId)}`, { method: "PATCH", body: JSON.stringify({ autoCompile: el.autoToggle.checked }) });
  });

  el.diagPill.addEventListener("click", () => el.logDrawer.classList.toggle("visible"));
  $("close-log-btn").addEventListener("click", () => el.logDrawer.classList.remove("visible"));
  $("clean-compile-btn").addEventListener("click", () => saveAndCompile(true));
  document.querySelectorAll("[data-logtab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-logtab]").forEach((b) => b.classList.toggle("active", b === btn));
      const raw = btn.dataset.logtab === "raw";
      el.logIssues.style.display = raw ? "none" : "block";
      el.logRaw.style.display = raw ? "block" : "none";
    });
  });

  document.querySelectorAll("[data-layout]").forEach((b) => b.addEventListener("click", () => applyLayoutMode(b.dataset.layout)));
  $("download-pdf-btn").addEventListener("click", () => { if (state.projectId) window.location.href = getPdfUrl(true); });
  $("export-zip-btn").addEventListener("click", () => { if (state.projectId) window.location.href = `/api/projects/${encodeURIComponent(state.projectId)}/export-zip?t=${Date.now()}`; });
  $("shutdown-btn").addEventListener("click", async () => {
    if (!confirm("Shut down the HonTex background server?")) return;
    try { await api("/api/shutdown", { method: "POST", body: "{}" }); } catch (_) {}
    document.body.innerHTML = `<div class="empty-state" style="height:100vh;"><div style="font-size:18px;font-weight:600;color:var(--text);">HonTex Server Stopped</div><div style="font-size:13px;">You can close this window safely. Open <strong>HonTex</strong> anytime to restart.</div></div>`;
  });

  // Sidebar tabs & file operations
  document.querySelectorAll("[data-tab]").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll("[data-tab]").forEach((t) => t.classList.toggle("active", t === tab));
      const which = tab.dataset.tab;
      el.sidebarFiles.style.display = which === "files" ? "block" : "none";
      el.sidebarOutline.style.display = which === "outline" ? "block" : "none";
      el.sidebarHistory.style.display = which === "history" ? "block" : "none";
      el.toolbarFiles.style.display = which === "files" ? "flex" : "none";
      el.toolbarHistory.style.display = which === "history" ? "flex" : "none";
      if (which === "history") loadSnapshots();
    });
  });

  $("new-file-btn").addEventListener("click", async () => {
    const name = prompt("New file name (e.g. chapters/intro.tex or refs.bib):", "section.tex");
    if (!name) return;
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/files/create`, { method: "POST", body: JSON.stringify({ path: name.trim(), type: "file", content: "" }) });
    await refreshFileTree();
    await openFile(name.trim());
  });
  $("new-folder-btn").addEventListener("click", async () => {
    const name = prompt("New folder name (e.g. figures or chapters):", "figures");
    if (!name) return;
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/files/create`, { method: "POST", body: JSON.stringify({ path: name.trim(), type: "dir" }) });
    await refreshFileTree();
  });
  $("upload-file-btn").addEventListener("click", () => {
    state.uploadTargetDir = "";
    $("upload-input").click();
  });
  $("upload-input").addEventListener("change", async (e) => {
    try {
      await uploadFilesToProject(e.target.files, state.uploadTargetDir);
    } catch (err) {
      showToast("Upload failed: " + err.message, 4000);
    } finally {
      state.uploadTargetDir = "";
      e.target.value = "";
    }
  });
  el.sidebarFiles.addEventListener("dragover", (e) => {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
      e.preventDefault();
      el.sidebarFiles.classList.add("drop-active");
    }
  });
  el.sidebarFiles.addEventListener("dragleave", (e) => {
    if (!el.sidebarFiles.contains(e.relatedTarget)) {
      el.sidebarFiles.classList.remove("drop-active");
    }
  });
  el.sidebarFiles.addEventListener("drop", async (e) => {
    e.preventDefault();
    el.sidebarFiles.classList.remove("drop-active");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
      try {
        await uploadFilesToProject(e.dataTransfer.files, "");
      } catch (err) {
        showToast("Upload failed: " + err.message, 4000);
      }
    }
  });
  $("refresh-tree-btn").addEventListener("click", refreshFileTree);

  $("save-snap-btn").addEventListener("click", async () => {
    if (state.dirty) await saveCurrentFile();
    const label = prompt("Snapshot label:", "Checkpoint");
    if (label === null) return;
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/snapshots`, { method: "POST", body: JSON.stringify({ label: label.trim() || "Checkpoint" }) });
    await loadSnapshots();
    showToast("Snapshot saved");
  });

  // Editor toolbar & Find/Replace
  document.querySelectorAll("[data-insert]").forEach((b) => b.addEventListener("click", () => wrapOrInsert(b.dataset.insert)));
  $("find-btn").addEventListener("click", openFindBar);
  $("find-close-btn").addEventListener("click", () => closeFindBar(true));
  el.findInput.addEventListener("input", () => computeFindMatches(true));
  el.findCase.addEventListener("change", () => computeFindMatches(true));
  el.findInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); stepFind(e.shiftKey ? -1 : 1); } });
  $("find-next-btn").addEventListener("click", () => stepFind(1));
  $("find-prev-btn").addEventListener("click", () => stepFind(-1));
  $("replace-one-btn").addEventListener("click", replaceCurrentMatch);
  $("replace-all-btn").addEventListener("click", replaceAllMatches);
  el.wrapBtn.addEventListener("click", () => {
    state.wrap = !state.wrap;
    el.wrapBtn.classList.toggle("active", state.wrap);
    el.codeStack.classList.toggle("nowrap", !state.wrap);
    scheduleGutterSync();
  });
  $("forward-sync-btn").addEventListener("click", handleForwardSynctex);

  // Conflict banner
  $("conflict-reload-btn").addEventListener("click", () => {
    if (!state.pendingExternal) return;
    state.savedContent = state.pendingExternal.content || "";
    el.textarea.value = state.savedContent;
    setDirty(false);
    state.pendingExternal = null;
    el.conflictBanner.classList.remove("visible");
    renderHighlightAndGutter();
    compileProject(false);
    showToast("Reloaded latest file from disk");
  });
  $("conflict-keep-btn").addEventListener("click", () => { state.pendingExternal = null; el.conflictBanner.classList.remove("visible"); });
  $("conflict-diff-btn").addEventListener("click", () => {
    if (!state.pendingExternal) return;
    const diskLines = (state.pendingExternal.content || "").split("\n");
    const myLines = el.textarea.value.split("\n");
    const out = ["--- Your Unsaved Editor", "+++ Disk (AI / External Edit)"];
    const max = Math.max(diskLines.length, myLines.length);
    for (let i = 0; i < max; i++) {
      if (myLines[i] !== diskLines[i]) {
        if (myLines[i] !== undefined) out.push(`- [L${i + 1}] ${myLines[i]}`);
        if (diskLines[i] !== undefined) out.push(`+ [L${i + 1}] ${diskLines[i]}`);
      }
    }
    openDiffModal("Conflict Diff (Unsaved vs Disk)", out.join("\n"), () => { $("conflict-reload-btn").click(); closeDiffModal(); });
  });

  // Missing package installer
  el.installPkgBtn.addEventListener("click", async () => {
    const pkg = el.installPkgBtn.dataset.pkg;
    if (!pkg) return;
    el.installPkgBtn.disabled = true;
    el.installPkgBtn.textContent = "Installing via tlmgr...";
    try {
      const r = await api("/api/tex/install-package", { method: "POST", body: JSON.stringify({ package: pkg }) });
      if (r.success) {
        showToast(`Installed "${r.package}" — recompiling...`);
        el.missingPkgBanner.classList.remove("visible");
        await compileProject(false);
      } else {
        showToast("tlmgr install failed — see Raw Log", 4000);
        el.rawLogPre.textContent = r.output || "Package install failed.";
        el.logDrawer.classList.add("visible");
      }
    } catch (err) {
      showToast("Install failed: " + err.message, 4000);
    } finally {
      el.installPkgBtn.disabled = false;
      el.installPkgBtn.textContent = "Install via tlmgr & Recompile";
    }
  });
  $("dismiss-pkg-btn").addEventListener("click", () => el.missingPkgBanner.classList.remove("visible"));

  // PDF zoom, 2-up, hand pan & viewer mode
  $("zoom-in-btn").addEventListener("click", () => stepZoom(0.15));
  $("zoom-out-btn").addEventListener("click", () => stepZoom(-0.15));
  el.zoomFitBtn.addEventListener("click", () => {
    state.twoUp = false;
    el.twoupBtn.classList.remove("btn-active");
    el.pdfPages.classList.remove("two-up");
    el.pdfPages.style.display = "flex";
    state.zoom = null;
    applyPdfZoom();
    showZoomHud("Fit");
  });
  el.twoupBtn.addEventListener("click", () => {
    state.twoUp = !state.twoUp;
    el.twoupBtn.classList.toggle("btn-active", state.twoUp);
    if (state.build) renderPdfPreview(state.build);
  });
  if (el.handToolBtn) {
    el.handToolBtn.addEventListener("click", () => {
      state.handToolLocked = !state.handToolLocked;
      updateHandCursor();
      showToast(state.handToolLocked ? "Hand pan tool active (drag anywhere to pan)" : "Text selection active (hold Ctrl + Drag to pan)");
    });
  }
  document.querySelectorAll("[data-pdfmode]").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("[data-pdfmode]").forEach((x) => x.classList.toggle("active", x === b));
      state.pdfMode = b.dataset.pdfmode;
      if (state.build) renderPdfPreview(state.build);
    });
  });
  $("open-pdf-tab-btn").addEventListener("click", () => {
    if (state.projectId) window.open(getPdfUrl(false), "_blank", "noopener");
  });
  const nativeFallbackBtn = $("native-fallback-open");
  if (nativeFallbackBtn) {
    nativeFallbackBtn.addEventListener("click", () => {
      if (state.projectId) window.open(getPdfUrl(false), "_blank", "noopener");
    });
  }

  // Project Modal (New Template, Import .zip, Open Local Folder)
  function setProjectModalMode(mode) {
    state.projectModalMode = mode;
    document.querySelectorAll("[data-pmode]").forEach((x) => x.classList.toggle("active", x.dataset.pmode === mode));
    $("pmode-template").style.display = mode === "template" ? "block" : "none";
    if ($("pmode-zip")) $("pmode-zip").style.display = mode === "zip" ? "block" : "none";
    $("pmode-existing").style.display = mode === "existing" ? "block" : "none";
    const subBtn = $("project-modal-submit");
    if (subBtn) {
      subBtn.textContent = mode === "zip" ? "Import Project" : (mode === "existing" ? "Open Folder" : "Create Project");
    }
  }
  function setPendingZipFile(file) {
    state.pendingImportZipFile = file || null;
    const dropEl = $("import-zip-drop");
    const lblEl = $("import-zip-label");
    const subEl = $("import-zip-sub");
    const nameEl = $("import-zip-name");
    if (file) {
      if (dropEl) dropEl.classList.add("has-file");
      if (lblEl) lblEl.textContent = file.name;
      if (subEl) subEl.textContent = `${(file.size / 1024).toFixed(1)} KB — ready to import`;
      if (nameEl && !nameEl.value.trim()) nameEl.value = file.name.replace(/\.zip$/i, "");
    } else {
      if (dropEl) dropEl.classList.remove("has-file");
      if (lblEl) lblEl.textContent = "Choose a .zip project archive or drop it here";
      if (subEl) subEl.textContent = "Imports existing Overleaf or LaTeX project archives (up to 25 MB)";
      if ($("import-zip-input")) $("import-zip-input").value = "";
    }
  }
  function closeProjectModal() {
    el.projectModal.classList.remove("visible");
    setPendingZipFile(null);
  }

  $("new-project-btn").addEventListener("click", () => {
    setProjectModalMode("template");
    el.projectModal.classList.add("visible");
    $("new-proj-name").focus();
  });
  if ($("import-zip-btn")) {
    $("import-zip-btn").addEventListener("click", () => {
      setPendingZipFile(null);
      if ($("import-zip-name")) $("import-zip-name").value = "";
      setProjectModalMode("zip");
      el.projectModal.classList.add("visible");
    });
  }
  $("project-modal-close").addEventListener("click", closeProjectModal);
  $("project-modal-cancel").addEventListener("click", closeProjectModal);
  document.querySelectorAll("[data-pmode]").forEach((b) => {
    b.addEventListener("click", () => setProjectModalMode(b.dataset.pmode));
  });

  const zipDrop = $("import-zip-drop");
  const zipInput = $("import-zip-input");
  if (zipDrop && zipInput) {
    zipDrop.addEventListener("click", () => zipInput.click());
    zipDrop.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zipInput.click(); }
    });
    zipInput.addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) setPendingZipFile(f);
    });
    zipDrop.addEventListener("dragover", (e) => {
      e.preventDefault();
      zipDrop.classList.add("dragover");
    });
    zipDrop.addEventListener("dragleave", () => zipDrop.classList.remove("dragover"));
    zipDrop.addEventListener("drop", (e) => {
      e.preventDefault();
      zipDrop.classList.remove("dragover");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!f) return;
      if (!f.name.toLowerCase().endsWith(".zip")) {
        showToast("Please drop a .zip archive");
        return;
      }
      setPendingZipFile(f);
    });
  }

  $("project-modal-submit").addEventListener("click", async () => {
    const submitBtn = $("project-modal-submit");
    try {
      let res;
      if (state.projectModalMode === "zip") {
        const f = state.pendingImportZipFile;
        if (!f) { showToast("Choose a .zip archive first"); return; }
        if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = "Importing..."; }
        const b64 = await fileToBase64(f);
        res = await api("/api/projects/import-zip", {
          method: "POST",
          body: JSON.stringify({
            name: ($("import-zip-name") && $("import-zip-name").value.trim()) || "",
            filename: f.name,
            base64: b64,
          }),
        });
      } else {
        let payload;
        if (state.projectModalMode === "template") {
          payload = { mode: "template", name: $("new-proj-name").value.trim() || "Untitled Project", template: state.selectedTemplate };
        } else {
          const p = $("exist-proj-path").value.trim();
          if (!p) { showToast("Enter a folder path first"); return; }
          payload = { mode: "existing", path: p, name: $("exist-proj-name").value.trim() };
        }
        res = await api("/api/projects", { method: "POST", body: JSON.stringify(payload) });
      }
      closeProjectModal();
      $("new-proj-name").value = "";
      $("exist-proj-path").value = "";
      $("exist-proj-name").value = "";
      if ($("import-zip-name")) $("import-zip-name").value = "";
      const list = await api("/api/projects");
      state.projects = list.projects;
      renderProjectSelect();
      await selectProject(res.project.id);
      const countNote = res.fileCount ? ` (${res.fileCount} files)` : "";
      showToast(`Opened "${res.project.name}"${countNote}`);
    } catch (err) {
      showToast(err.message, 4000);
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        setProjectModalMode(state.projectModalMode);
      }
    }
  });

  // Diff Modal
  $("diff-modal-close").addEventListener("click", closeDiffModal);
  $("diff-modal-cancel").addEventListener("click", closeDiffModal);
  el.diffModalAction.addEventListener("click", () => { if (state.diffActionFn) state.diffActionFn(); });

  if (window.ResizeObserver) {
    new ResizeObserver(() => scheduleGutterSync()).observe(el.codeStack);
    new ResizeObserver(() => syncPdfPageScaleVars()).observe(el.pdfPages);
  }
  window.addEventListener("resize", () => { scheduleGutterSync(); syncPdfPageScaleVars(); });
}

// Bootstrap HonTex Studio
el.aiBtnLogo.innerHTML = getLlmLogoSvg("gemini", 14);
el.aiHeaderLogo.innerHTML = getLlmLogoSvg("gemini", 16);
initTheme();
initResponsiveSidebar();
setupSplitters();
bindPreviewPanAndZoom();
bindAiEvents();
bindStorageEvents();
bindSettingsAndCrashEvents();
bindCoreEvents();
connectSSE();
loadEnvAndProjects().catch((err) => showToast("Startup error: " + err.message, 5000));
