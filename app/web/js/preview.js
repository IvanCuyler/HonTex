/**
 * PDF Preview & Compiler Controller:
 * Crisp 200 DPI pages + pixel-aligned selectable text layer, Ctrl+Scroll zoom,
 * Ctrl+Drag / Hand pan, SyncTeX forward & reverse jump, and Native PDF viewer.
 */

import {
  ICONS,
  PROVIDER_META,
  api,
  el,
  escapeHtml,
  getLlmLogoSvg,
  showToast,
  showZoomHud,
  state,
} from "./state.js";
import { jumpToLine, openFile, renderHighlightAndGutter, saveCurrentFile } from "./editor.js";

export function getPdfUrl(download = false) {
  const v = state.build ? state.build.buildId : Date.now();
  return `/api/projects/${encodeURIComponent(state.projectId)}/pdf?v=${v}${download ? "&download=1" : ""}`;
}

export async function saveAndCompile(clean = false) {
  if (state.compiling || !state.projectId) return;
  if (state.dirty && !state.isBinary) await saveCurrentFile();
  await compileProject(clean);
}

export async function compileProject(clean = false) {
  if (state.compiling || !state.projectId) return;
  state.compiling = true;
  el.compileBtn.disabled = true;
  el.compileIcon.innerHTML = `<span class="spin"></span>`;
  el.compileLabel.textContent = "Compiling...";

  try {
    const res = await api(`/api/projects/${encodeURIComponent(state.projectId)}/compile`, {
      method: "POST",
      body: JSON.stringify({
        engine: el.engineSelect.value,
        mainFile: state.project ? state.project.mainFile : undefined,
        clean,
      }),
    });
    applyBuildResult(res);
  } catch (err) {
    showToast("Compile error: " + err.message, 4000);
  } finally {
    state.compiling = false;
    el.compileBtn.disabled = false;
    el.compileIcon.innerHTML = ICONS.play;
    el.compileLabel.textContent = "Recompile";
  }
}

export function applyBuildResult(res) {
  state.build = res;
  state.errLines.clear();
  state.warnLines.clear();
  const curName = state.currentFile ? state.currentFile.split("/").pop() : "";

  (res.errors || []).forEach((e) => {
    if (e.line && (!e.file || e.file === curName || e.file === state.currentFile)) state.errLines.add(e.line);
  });
  (res.warnings || []).forEach((w) => {
    if (w.line && (!w.file || w.file === curName || w.file === state.currentFile)) state.warnLines.add(w.line);
  });

  const errCount = (res.errors || []).length;
  const warnCount = (res.warnings || []).length;
  el.issuesCount.textContent = String(errCount + warnCount);
  el.rawLogPre.textContent = res.log || "(No log output)";

  if (errCount > 0 || !res.success) {
    el.diagPill.className = "pill pill-err";
    el.diagPill.textContent = `${errCount || 1} error${errCount === 1 ? "" : "s"}`;
    el.logDrawer.classList.add("visible");
    el.fixErrorsAiBtn.style.display = "inline-flex";
    const meta = PROVIDER_META[state.aiConfig.provider] || PROVIDER_META.gemini;
    el.fixErrorsAiBtn.innerHTML = `<span class="llm-ico">${getLlmLogoSvg(state.aiConfig.provider, 12)}</span><span>Fix with ${escapeHtml(meta.name)}</span>`;
  } else if (warnCount > 0) {
    el.diagPill.className = "pill pill-warn";
    el.diagPill.textContent = `${warnCount} warning${warnCount === 1 ? "" : "s"}`;
    el.fixErrorsAiBtn.style.display = "none";
  } else {
    el.diagPill.className = "pill pill-ok";
    el.diagPill.textContent = `${(res.durationMs / 1000).toFixed(2)}s · ${res.pageCount}p`;
    el.fixErrorsAiBtn.style.display = "none";
  }

  el.statBuild.textContent = `${res.engine} · ${res.success ? "OK" : "Failed"} · ${(res.durationMs / 1000).toFixed(2)}s · ${res.pageCount}p (${res.timestamp})`;

  if (res.missingFiles && res.missingFiles.length > 0 && state.env && state.env.tools.tlmgr) {
    const mf = res.missingFiles[0];
    el.missingPkgText.textContent = `Missing file "${mf.file}" (TeX Live package: ${mf.suggestedPackage})`;
    el.installPkgBtn.dataset.pkg = mf.file;
    el.missingPkgBanner.classList.add("visible");
  } else {
    el.missingPkgBanner.classList.remove("visible");
  }

  renderDiagnosticsList(res);
  if (!state.isBinary) renderHighlightAndGutter();
  renderPdfPreview(res);
}

function renderDiagnosticsList(res) {
  const errs = res.errors || [];
  const warns = res.warnings || [];
  if (!errs.length && !warns.length) {
    el.logIssues.innerHTML = `<div style="padding:8px;color:var(--accent);font-size:12px;">&#10003; Clean build — 0 errors, 0 warnings (${res.pageCount} page${res.pageCount === 1 ? "" : "s"} in ${(res.durationMs / 1000).toFixed(2)}s).</div>`;
    return;
  }
  const items = [...errs.map((e) => ({ kind: "err", ...e })), ...warns.map((w) => ({ kind: "warn", ...w }))];
  el.logIssues.innerHTML = items.map((it) => `
    <div class="diag-item" data-file="${escapeHtml(it.file || "")}" data-line="${it.line || 1}">
      <span class="diag-badge ${it.kind === "err" ? "diag-err" : "diag-warn"}">${it.kind === "err" ? "ERROR" : "WARN"}</span>
      <div>
        <div class="diag-msg">${escapeHtml(it.message)}</div>
        <div class="diag-loc">${escapeHtml(it.file || "")}${it.line ? ` : line ${it.line}` : ""}</div>
      </div>
    </div>
  `).join("");
  el.logIssues.querySelectorAll(".diag-item").forEach((node) => {
    node.addEventListener("click", async () => {
      const line = parseInt(node.dataset.line, 10) || 1;
      const f = node.dataset.file;
      if (f && f !== state.currentFile && state.texFiles.includes(f)) await openFile(f);
      jumpToLine(line);
    });
  });
}

export function renderPdfPreview(res) {
  if (!res || !res.pdfReady) {
    el.pdfEmpty.style.display = "flex";
    el.pdfPages.style.display = "none";
    el.nativePdfWrap.classList.remove("visible");
    el.pdfPageInfo.textContent = "No PDF";
    return;
  }

  el.pdfPageInfo.textContent = `${res.pageCount} page${res.pageCount === 1 ? "" : "s"}`;
  const useNative = state.pdfMode === "native" || !res.hasPageImages;

  if (useNative) {
    el.pdfViewport.style.display = "none";
    el.nativePdfWrap.classList.add("visible");
    const url = getPdfUrl(false) + "#view=FitH";
    const fresh = document.createElement("object");
    fresh.id = "native-pdf-obj";
    fresh.className = "native-pdf-obj";
    fresh.type = "application/pdf";
    fresh.data = url;
    const fallback = document.createElement("div");
    fallback.className = "empty-state";
    fallback.innerHTML = `
      <div style="font-size:14px;font-weight:600;color:var(--text);">Inline PDF plugin unavailable in this window</div>
      <div style="font-size:12px;max-width:320px;">Open the selectable vector PDF directly in a browser tab:</div>
    `;
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-primary";
    openBtn.textContent = "Open Native PDF in New Tab";
    openBtn.addEventListener("click", () => window.open(url, "_blank", "noopener"));
    fallback.appendChild(openBtn);
    fresh.appendChild(fallback);
    el.nativePdfWrap.innerHTML = "";
    el.nativePdfWrap.appendChild(fresh);
    el.nativePdfObj = fresh;
    return;
  }

  el.nativePdfWrap.classList.remove("visible");
  el.pdfViewport.style.display = "block";
  el.pdfEmpty.style.display = "none";
  el.pdfPages.style.display = state.twoUp ? "grid" : "flex";
  el.pdfPages.classList.toggle("two-up", state.twoUp);

  const prevScroll = el.pdfViewport.scrollTop;
  const frag = document.createDocumentFragment();
  for (let p = 1; p <= res.pageCount; p++) {
    const wrap = document.createElement("div");
    wrap.style.width = "100%";
    const lbl = document.createElement("div");
    lbl.className = "pdf-page-label";
    lbl.textContent = `Page ${p} of ${res.pageCount} · Select text · Ctrl+Drag to pan${res.hasSynctex ? " · Double-click for SyncTeX" : ""}`;
    const card = document.createElement("div");
    card.className = "pdf-page-card";
    card.dataset.page = String(p);
    const img = document.createElement("img");
    img.src = `/api/projects/${encodeURIComponent(state.projectId)}/pages/${p}.png?v=${res.buildId}`;
    img.alt = `PDF Page ${p}`;
    img.draggable = false;
    const textLayer = document.createElement("div");
    textLayer.className = "pdf-text-layer";
    textLayer.dataset.page = String(p);
    card.appendChild(img);
    card.appendChild(textLayer);
    card.addEventListener("dblclick", (e) => {
      if (Date.now() - state.lastPanDragAt < 140) return;
      handleReverseSynctex(p, card, e);
    });
    wrap.appendChild(lbl);
    wrap.appendChild(card);
    frag.appendChild(wrap);
  }
  el.pdfPages.innerHTML = "";
  el.pdfPages.appendChild(frag);
  applyPdfZoom();
  requestAnimationFrame(() => {
    el.pdfViewport.scrollTop = prevScroll;
    syncPdfPageScaleVars();
  });
  loadAndPopulateTextLayers(res);
}

let _measureCtx = null;
function getTextMeasureCtx() {
  if (!_measureCtx) {
    const c = document.createElement("canvas");
    _measureCtx = c.getContext("2d");
    if (_measureCtx) _measureCtx.font = '100px "Times New Roman", Georgia, serif';
  }
  return _measureCtx;
}

export function syncPdfPageScaleVars() {
  el.pdfPages.querySelectorAll(".pdf-page-card").forEach((card) => {
    const w = card.getBoundingClientRect().width;
    if (w > 40) card.style.setProperty("--page-w", w.toFixed(2) + "px");
  });
}

async function loadAndPopulateTextLayers(res) {
  if (!state.projectId || !res || !res.pdfReady) return;
  const key = `${state.projectId}:${res.buildId}`;
  let data = state.textLayerBuildId === key ? state.textLayerCache : null;
  if (!data) {
    try {
      data = await api(`/api/projects/${encodeURIComponent(state.projectId)}/pages/text-layer.json?v=${res.buildId}`);
      state.textLayerBuildId = key;
      state.textLayerCache = data;
    } catch (_) {
      return;
    }
  }
  if (!data || !data.pages || !state.build || state.build.buildId !== res.buildId) return;

  const ctx = getTextMeasureCtx();
  el.pdfPages.querySelectorAll(".pdf-text-layer").forEach((layer) => {
    const pgInfo = data.pages[layer.dataset.page];
    if (!pgInfo || !Array.isArray(pgInfo.spans)) return;
    const frag = document.createDocumentFragment();
    for (const s of pgInfo.spans) {
      const sp = document.createElement("span");
      sp.textContent = s.t;
      sp.style.left = s.x + "%";
      sp.style.top = s.y + "%";
      sp.style.setProperty("--fs", String(s.fs));
      if (ctx && s.fs > 0 && s.w > 0) {
        const measured100 = ctx.measureText(s.t).width;
        if (measured100 > 0) {
          const sx = Math.max(0.45, Math.min(2.2, s.w / (s.fs * measured100)));
          sp.style.transform = `scaleX(${sx.toFixed(4)})`;
        }
      }
      frag.appendChild(sp);
    }
    layer.innerHTML = "";
    layer.appendChild(frag);
  });
  syncPdfPageScaleVars();
}

export function updateHandCursor() {
  const active = state.handToolLocked || state.ctrlPanHeld || state.spacePanHeld;
  el.pdfViewport.classList.toggle("hand-mode", active);
  if (el.handToolBtn) el.handToolBtn.classList.toggle("btn-active", state.handToolLocked);
}

export function applyPdfZoom(anchorEvt = null) {
  if (state.twoUp) {
    el.pdfPages.style.width = "";
    el.pdfPages.style.maxWidth = "1320px";
    el.zoomFitBtn.textContent = "2-Up";
    requestAnimationFrame(syncPdfPageScaleVars);
    return;
  }
  const base = 780;
  const vp = el.pdfViewport;
  const oldW = el.pdfPages.getBoundingClientRect().width || base;
  const oldScrollTop = vp.scrollTop;
  const oldScrollLeft = vp.scrollLeft;

  let relX = 0.5;
  let relY = 0.5;
  if (anchorEvt) {
    const rect = vp.getBoundingClientRect();
    relX = (oldScrollLeft + (anchorEvt.clientX - rect.left)) / Math.max(1, vp.scrollWidth);
    relY = (oldScrollTop + (anchorEvt.clientY - rect.top)) / Math.max(1, vp.scrollHeight);
  }

  if (state.zoom === null) {
    el.pdfPages.style.width = "100%";
    el.pdfPages.style.maxWidth = base + "px";
    el.zoomFitBtn.textContent = "Fit";
  } else {
    el.pdfPages.style.width = Math.round(base * state.zoom) + "px";
    el.pdfPages.style.maxWidth = "none";
    el.zoomFitBtn.textContent = Math.round(state.zoom * 100) + "%";
  }

  if (anchorEvt) {
    const rect = vp.getBoundingClientRect();
    const newW = el.pdfPages.getBoundingClientRect().width || oldW;
    if (newW !== oldW) {
      vp.scrollLeft = Math.max(0, relX * vp.scrollWidth - (anchorEvt.clientX - rect.left));
      vp.scrollTop = Math.max(0, relY * vp.scrollHeight - (anchorEvt.clientY - rect.top));
    }
  }
  requestAnimationFrame(syncPdfPageScaleVars);
}

export function stepZoom(delta, anchorEvt = null) {
  if (state.twoUp) {
    state.twoUp = false;
    el.twoupBtn.classList.remove("btn-active");
    el.pdfPages.classList.remove("two-up");
    el.pdfPages.style.display = "flex";
  }
  const cur = state.zoom === null
    ? Math.round(((el.pdfPages.getBoundingClientRect().width || 780) / 780) * 100) / 100
    : state.zoom;
  state.zoom = Math.max(0.4, Math.min(3.0, Math.round((cur + delta) * 100) / 100));
  applyPdfZoom(anchorEvt);
  showZoomHud(`${Math.round(state.zoom * 100)}%`);
}

async function handleReverseSynctex(pageNum, card, evt) {
  if (!state.projectId) return;
  const rect = card.getBoundingClientRect();
  const xRatio = Math.max(0, Math.min(1, (evt.clientX - rect.left) / rect.width));
  const yRatio = Math.max(0, Math.min(1, (evt.clientY - rect.top) / rect.height));
  try {
    const r = await api(`/api/projects/${encodeURIComponent(state.projectId)}/synctex/reverse?page=${pageNum}&xRatio=${xRatio.toFixed(4)}&yRatio=${yRatio.toFixed(4)}`);
    if (r.found && r.line) {
      if (r.file && r.file !== state.currentFile && state.texFiles.includes(r.file)) await openFile(r.file);
      jumpToLine(r.line);
      showToast(`SyncTeX: ${r.file || state.currentFile}:${r.line}`);
    }
  } catch (_) {}
}

export async function handleForwardSynctex() {
  if (!state.projectId || !state.currentFile) return;
  try {
    const r = await api(`/api/projects/${encodeURIComponent(state.projectId)}/synctex/forward?file=${encodeURIComponent(state.currentFile)}&line=${state.activeLine}`);
    if (!r.found) { showToast("Compile first to generate SyncTeX map."); return; }
    const card = el.pdfPages.querySelector(`.pdf-page-card[data-page="${r.page}"]`);
    if (!card) return;
    const dot = document.createElement("div");
    dot.className = "synctex-dot";
    dot.style.left = (r.xRatio * 100) + "%";
    dot.style.top = (r.yRatio * 100) + "%";
    card.appendChild(dot);
    setTimeout(() => dot.remove(), 2300);
    card.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (_) {}
}

export function bindPreviewPanAndZoom() {
  el.pdfViewport.addEventListener("wheel", (e) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const raw = -e.deltaY;
      const step = Math.abs(raw) < 35 ? (raw * 0.008) : (raw > 0 ? 0.12 : -0.12);
      stepZoom(step, e);
    }
  }, { passive: false });

  let pdfPan = null;
  el.pdfViewport.addEventListener("mousedown", (e) => {
    if (e.target.closest("button, a, input, select")) return;
    const isMiddle = e.button === 1;
    const isMargin = e.button === 0 && !e.target.closest(".pdf-page-card");
    const wantsHand = isMiddle || isMargin || (e.button === 0 && (e.ctrlKey || e.metaKey || state.handToolLocked || state.spacePanHeld));
    if (!wantsHand) return;
    pdfPan = {
      startX: e.clientX,
      startY: e.clientY,
      scrollLeft: el.pdfViewport.scrollLeft,
      scrollTop: el.pdfViewport.scrollTop,
      moved: false,
    };
    el.pdfViewport.classList.add("panning");
    e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!pdfPan) return;
    const dx = e.clientX - pdfPan.startX;
    const dy = e.clientY - pdfPan.startY;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) pdfPan.moved = true;
    el.pdfViewport.scrollLeft = pdfPan.scrollLeft - dx;
    el.pdfViewport.scrollTop = pdfPan.scrollTop - dy;
  });
  const endPdfPan = () => {
    if (!pdfPan) return;
    if (pdfPan.moved) state.lastPanDragAt = Date.now();
    pdfPan = null;
    el.pdfViewport.classList.remove("panning");
  };
  window.addEventListener("mouseup", endPdfPan);
  window.addEventListener("blur", () => {
    endPdfPan();
    state.ctrlPanHeld = false;
    state.spacePanHeld = false;
    updateHandCursor();
  });
  window.addEventListener("keydown", (e) => {
    if ((e.key === "Control" || e.key === "Meta") && !state.ctrlPanHeld) {
      state.ctrlPanHeld = true;
      updateHandCursor();
    }
  });
  window.addEventListener("keyup", (e) => {
    if ((e.key === "Control" || e.key === "Meta") && state.ctrlPanHeld) {
      state.ctrlPanHeld = false;
      updateHandCursor();
    }
  });
}
