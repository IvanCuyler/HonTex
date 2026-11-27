/**
 * Clean, Claude-Inspired AI Assistant Controller:
 * - Single-button "Sign in with <Account>" onboarding pinned at top when switching providers
 * - First-open background warmup loader (fetches live Antigravity models + pre-warms persistent session)
 * - Claude-style floating popover menus for Antigravity-accurate correlated Model, Effort, and Mode
 * - Live token streaming, incremental .tex diff context, surgical LaTeX diff apply & recompile
 */

import {
  $,
  PROVIDER_META,
  api,
  closeDiffModal,
  el,
  escapeHtml,
  getLlmLogoSvg,
  isSafeHttpUrl,
  openDiffModal,
  renderSimpleMarkdown,
  renderUnifiedDiffHtml,
  showToast,
  state,
} from "./state.js";
import {
  loadSnapshots,
  renderHighlightAndGutter,
  restoreSnapshot,
  saveCurrentFile,
  scheduleGutterSync,
  setDirty,
  updateSelectionHint,
} from "./editor.js";
import { applyBuildResult } from "./preview.js";

const connectLiveState = {};

const CHECK_SVG = `<svg class="ai-pop-check" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`;
const SEND_ARROW_SVG = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>`;

const EFFORT_SUBTITLES = {
  low: "Fastest responses for quick edits",
  medium: "Balanced speed and reasoning",
  high: "Thorough reasoning for tricky layouts",
  xhigh: "Maximum depth for complex documents",
  max: "Full extended reasoning budget",
  neon: "Highest capability orchestrator",
  carbon: "Balanced orchestrator",
  argon: "Fastest orchestrator",
};

const APP_MODES = [
  { key: "edit", label: "Edit", sub: "Propose surgical diffs for review" },
  { key: "auto", label: "Auto-Apply", sub: "Apply edits & recompile automatically" },
  { key: "ask", label: "Ask", sub: "Chat & review without editing files" },
];

export function setAiTestStatus(kind, htmlText) {
  if (!el.aiTestStatus) return;
  if (!kind || !htmlText) {
    el.aiTestStatus.className = "ai-test-status";
    el.aiTestStatus.innerHTML = "";
    return;
  }
  el.aiTestStatus.className = `ai-test-status visible ${kind}`;
  el.aiTestStatus.innerHTML = htmlText;
}

function closeAllPopovers() {
  for (const wrap of [el.aiModelWrap, el.aiEffortWrap, el.aiModeWrap]) {
    if (!wrap) continue;
    wrap.classList.remove("open");
    const btn = wrap.querySelector(".ai-pop-btn");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }
}

function togglePopover(wrap) {
  if (!wrap) return;
  const willOpen = !wrap.classList.contains("open");
  closeAllPopovers();
  if (willOpen) {
    wrap.classList.add("open");
    const btn = wrap.querySelector(".ai-pop-btn");
    if (btn) btn.setAttribute("aria-expanded", "true");
    // Clamp menu cleanly inside the viewport/drawer so it never overflows left or right
    const menu = wrap.querySelector(".ai-pop-menu");
    if (menu) {
      menu.style.left = "";
      menu.style.right = "";
      const rect = menu.getBoundingClientRect();
      const pad = 10;
      if (rect.right > window.innerWidth - pad) {
        menu.style.left = "auto";
        menu.style.right = "0px";
        const r2 = menu.getBoundingClientRect();
        if (r2.left < pad) {
          menu.style.right = `${Math.max(0, r2.right - (window.innerWidth - pad))}px`;
        }
      } else if (rect.left < pad) {
        menu.style.left = "0px";
        menu.style.right = "auto";
      }
    }
  }
}

function getActiveCatalog(pState) {
  if (pState && Array.isArray(pState.modelCatalog) && pState.modelCatalog.length) {
    return pState.modelCatalog;
  }
  const fallbackModels = (pState && pState.models) || [];
  return fallbackModels.map((m) => ({
    family: m,
    subtitle: "",
    efforts: [{ key: "medium", label: "Standard", modelId: m }],
  }));
}

function resolveCatalogSelection(pState, savedEffort = "low") {
  const catalog = getActiveCatalog(pState);
  if (!catalog.length) {
    return { family: null, effort: null, modelId: (pState && pState.model) || "" };
  }
  const curModel = (pState && pState.model) || "";
  if (curModel) {
    for (const fam of catalog) {
      const exact = (fam.efforts || []).find((e) => e.modelId === curModel);
      if (exact) {
        // For API-key models where multiple efforts share the same modelId, match savedEffort too
        const byEffort = (fam.efforts || []).find((e) => e.modelId === curModel && e.key === savedEffort);
        return { family: fam, effort: byEffort || exact, modelId: curModel };
      }
    }
  }
  // Default when no model chosen yet: prefer fast Argon/Flash/first family + matching savedEffort or low
  const defFam = catalog.find((f) => /argon/i.test(f.family)) || catalog[0];
  const efforts = defFam.efforts || [];
  const defEff = efforts.find((e) => e.key === savedEffort) || efforts.find((e) => e.key === "low") || efforts[0] || null;
  return { family: defFam, effort: defEff, modelId: (defEff && defEff.modelId) || curModel };
}

function setWarmIndicator(mode, title = "", sub = "") {
  if (el.aiWarmDot) {
    el.aiWarmDot.className = `ai-warm-dot${mode ? " " + mode : ""}`;
    el.aiWarmDot.title = mode === "ready" ? "Session warm & ready" : (mode === "warming" ? "Warming up session..." : "Not warmed up");
  }
  if (el.aiWarmupCard) {
    const show = mode === "warming";
    el.aiWarmupCard.style.display = show ? "flex" : "none";
    if (show) {
      if (el.aiWarmupTitle && title) el.aiWarmupTitle.textContent = title;
      if (el.aiWarmupSub && sub) el.aiWarmupSub.textContent = sub;
    }
  }
}

export async function runAiWarmup(forceModels = false) {
  const cfg = state.aiConfig || {};
  const prov = cfg.provider || "gemini";
  const pState = (cfg.providers && cfg.providers[prov]) || {};
  if (!pState.configured) {
    setWarmIndicator("");
    return;
  }
  if (state.aiWarmupPromise) return state.aiWarmupPromise;

  const meta = PROVIDER_META[prov] || PROVIDER_META.gemini;
  setWarmIndicator(
    "warming",
    `Preparing ${meta.name}...`,
    "First-time load/connecting can take a while",
  );
  const slowTimer = setTimeout(() => {
    if (state.aiWarmupPromise && el.aiWarmupSub) {
      el.aiWarmupSub.textContent = "Still loading — first-time load/connecting can take a while...";
    }
  }, 4500);

  const task = (async () => {
    try {
      const res = await api("/api/ai/warmup", {
        method: "POST",
        body: JSON.stringify({
          projectId: state.projectId,
          chatSessionId: state.aiChatSessionId,
          forceModels,
        }),
      });
      state.aiWarmedOnce = true;
      if (res && res.config) applyAiConfigUI(res.config);
      setWarmIndicator("ready");
    } catch (_) {
      setWarmIndicator("");
    } finally {
      clearTimeout(slowTimer);
      state.aiWarmupPromise = null;
    }
  })();

  state.aiWarmupPromise = task;
  return task;
}

let pendingInstallProvider = null;

function closeAiInstallModal() {
  pendingInstallProvider = null;
  if (el.aiInstallModal) el.aiInstallModal.classList.remove("visible");
}

function openAiInstallConsentModal(prov, info = null) {
  const modal = el.aiInstallModal;
  if (!modal) return false;
  const meta = PROVIDER_META[prov] || { name: prov, fullName: prov };
  const pState = (state.aiConfig && state.aiConfig.providers && state.aiConfig.providers[prov]) || {};
  const name = (info && info.name) || pState.installerName || `${meta.fullName} Sign-In Helper`;
  const summary = (info && info.summary) || pState.installerSummary || `Official ${meta.fullName} sign-in connector needed to connect your personal account.`;
  const command = (info && info.command) || pState.installerCommand || "";
  const pathHint = (info && info.pathHint) || pState.installerPathHint || "User local app directory";
  const docsUrl = (info && info.docsUrl) || pState.installerDocsUrl || "";

  pendingInstallProvider = prov;
  if ($("ai-install-logo")) $("ai-install-logo").innerHTML = getLlmLogoSvg(prov, 18);
  if ($("ai-install-title")) $("ai-install-title").textContent = `Download ${name}?`;
  if ($("ai-install-lead")) {
    $("ai-install-lead").innerHTML = `Signing in to your personal <strong>${escapeHtml(meta.fullName)}</strong> account requires a one-time download of <strong>${escapeHtml(name)}</strong> onto your computer.`;
  }
  if ($("ai-install-summary")) $("ai-install-summary").textContent = summary;
  if ($("ai-install-cmd")) $("ai-install-cmd").textContent = command || `Official ${meta.fullName} installer`;
  if ($("ai-install-path")) $("ai-install-path").textContent = pathHint;
  const docsEl = $("ai-install-docs");
  if (docsEl) {
    if (docsUrl && isSafeHttpUrl(docsUrl)) {
      docsEl.href = docsUrl;
      docsEl.style.display = "inline";
    } else {
      docsEl.style.display = "none";
    }
  }
  modal.classList.add("visible");
  return true;
}

export async function startAccountSignIn(prov, allowInstall = false) {
  const meta = PROVIDER_META[prov] || { name: prov, fullName: prov };
  const pState = (state.aiConfig && state.aiConfig.providers && state.aiConfig.providers[prov]) || {};
  if (!allowInstall && pState.cliInstalled === false) {
    openAiInstallConsentModal(prov);
    return;
  }

  connectLiveState[prov] = {
    running: true,
    stage: allowInstall ? `Downloading ${pState.installerName || meta.name} (one-time setup)...` : `Connecting to ${meta.name}...`,
    detail: allowInstall ? "First-time setup downloads required components and can take 1–2 minutes." : "First-time load/connecting can take a while.",
    percent: allowInstall ? 6 : 10,
    downloading: !!allowInstall,
    indeterminate: !allowInstall,
    error: "",
  };
  renderCurrentConnectCard();
  try {
    const res = await api("/api/ai/connect", {
      method: "POST",
      body: JSON.stringify({ provider: prov, allowInstall: !!allowInstall }),
    });
    if (res && res.needsInstallConsent) {
      delete connectLiveState[prov];
      renderCurrentConnectCard();
      openAiInstallConsentModal(prov, res.installer || null);
      return;
    }
    if (res.stage) {
      connectLiveState[prov] = {
        running: true,
        stage: res.stage,
        detail: res.detail || "First-time load/connecting can take a while.",
        percent: Number(res.percent || 5),
        downloading: !!res.downloading,
        indeterminate: res.indeterminate !== undefined ? !!res.indeterminate : true,
        error: "",
      };
      renderCurrentConnectCard();
    }
  } catch (err) {
    connectLiveState[prov] = { running: false, stage: "", detail: "", percent: 0, downloading: false, indeterminate: false, error: err.message };
    renderCurrentConnectCard();
    showToast("Sign-in failed: " + err.message, 4500);
  }
}

export async function submitAccountSignInCode(prov, code) {
  const trimmed = String(code || "").trim();
  if (!trimmed) {
    showToast("Paste the code from your browser first.");
    return false;
  }
  const prev = connectLiveState[prov] || {};
  connectLiveState[prov] = {
    ...prev,
    running: true,
    awaitingCode: false,
    verifyingCode: true,
    stage: "Verifying your sign-in code...",
    detail: "Just a moment while we complete sign-in.",
    percent: 94,
    indeterminate: true,
    error: "",
  };
  renderCurrentConnectCard();
  try {
    await api("/api/ai/connect/code", {
      method: "POST",
      body: JSON.stringify({ provider: prov, code: trimmed }),
    });
    return true;
  } catch (err) {
    connectLiveState[prov] = {
      ...prev,
      running: true,
      awaitingCode: true,
      verifyingCode: false,
      error: err.message,
    };
    renderCurrentConnectCard();
    showToast(err.message, 4500);
    return false;
  }
}

export async function cancelAccountSignIn(prov) {
  delete connectLiveState[prov];
  renderCurrentConnectCard();
  try {
    await api("/api/ai/connect/cancel", {
      method: "POST",
      body: JSON.stringify({ provider: prov }),
    });
  } catch (_) {}
}

export function handleAiConnectProgress(msg) {
  const prov = msg.provider;
  if (!prov) return;
  if (msg.cancelled) {
    delete connectLiveState[prov];
    if (state.aiConfig.provider === prov) renderCurrentConnectCard();
    return;
  }
  connectLiveState[prov] = {
    running: !!msg.running,
    stage: msg.stage || "",
    detail: msg.detail || "",
    percent: Number(msg.percent || 0),
    downloading: !!msg.downloading,
    indeterminate: !!msg.indeterminate,
    awaitingCode: !!msg.awaitingCode,
    authUrl: msg.authUrl || "",
    deviceCode: msg.deviceCode || "",
    verifyingCode: !!msg.verifyingCode,
    error: msg.error || "",
  };
  if (msg.connected) {
    delete connectLiveState[prov];
    const meta = PROVIDER_META[prov] || { name: prov };
    showToast(`Connected your ${meta.name} account!`, 3500);
    api("/api/ai/config").then((fresh) => {
      applyAiConfigUI(fresh);
      if (state.aiConfig.provider === prov) {
        runAiWarmup(true);
        el.aiPromptInput.focus();
      }
    }).catch(() => {});
    return;
  }
  if (msg.error && !msg.awaitingCode) {
    showToast(msg.error, 5000);
  }
  if (state.aiConfig.provider === prov) {
    renderCurrentConnectCard();
  }
}

function renderCurrentConnectCard() {
  const cfg = state.aiConfig || {};
  const prov = cfg.provider || "gemini";
  const meta = PROVIDER_META[prov] || PROVIDER_META.gemini;
  const pState = (cfg.providers && cfg.providers[prov]) || { configured: false, authMode: "subscription" };
  renderConnectCard(prov, meta, pState);
}

function renderComposerPopovers(prov, pState, cfg) {
  const catalog = getActiveCatalog(pState);
  const savedEffort = (cfg && cfg.effort) || "low";
  const savedMode = (cfg && cfg.appMode) || ((cfg && cfg.autoApply) ? "auto" : "edit");
  const { family: activeFam, effort: activeEff } = resolveCatalogSelection(pState, savedEffort);

  // 1. Model Dropdown (Claude-style floating popover)
  if (el.aiModelWrap && el.aiModelLabel && el.aiModelMenu) {
    const showModel = !!(pState.configured && catalog.length > 0);
    el.aiModelWrap.style.display = showModel ? "block" : "none";
    el.aiModelLabel.textContent = (activeFam && activeFam.family) || pState.model || "Auto";

    const itemsHtml = catalog.map((fam) => {
      const isSel = activeFam && fam.family === activeFam.family;
      return `
        <button type="button" class="ai-pop-item ${isSel ? "selected" : ""}" data-pick-family="${escapeHtml(fam.family)}" role="option" aria-selected="${isSel}">
          <div class="ai-pop-item-info">
            <span class="ai-pop-item-title">${escapeHtml(fam.family)}</span>
            ${fam.subtitle ? `<span class="ai-pop-item-sub">${escapeHtml(fam.subtitle)}</span>` : ""}
          </div>
          ${CHECK_SVG}
        </button>
      `;
    }).join("");
    el.aiModelMenu.innerHTML = `<div class="ai-pop-heading">Model</div>${itemsHtml}`;

    el.aiModelMenu.querySelectorAll("[data-pick-family]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const famName = btn.dataset.pickFamily;
        const targetFam = catalog.find((f) => f.family === famName);
        if (!targetFam || !targetFam.efforts || !targetFam.efforts.length) return;
        // Correlate effort cleanly: keep same effort key if supported, else clamp to nearest supported tier!
        const curKey = (activeEff && activeEff.key) || savedEffort;
        const effRank = ["low", "medium", "high", "xhigh", "max"];
        let chosen = targetFam.efforts.find((e) => e.key === curKey);
        if (!chosen) {
          const curIdx = effRank.indexOf(curKey);
          if (curIdx >= 0) {
            for (let k = curIdx; k >= 0 && !chosen; k--) {
              chosen = targetFam.efforts.find((e) => e.key === effRank[k]);
            }
          }
        }
        if (!chosen) chosen = targetFam.efforts[0];
        closeAllPopovers();
        const reqBody = {
          provider: prov,
          model: chosen.modelId,
          chatSessionId: state.aiChatSessionId,
        };
        if (["low", "medium", "high", "xhigh", "max"].includes(chosen.key)) {
          reqBody.effort = chosen.key;
        }
        try {
          const saved = await api("/api/ai/config", { method: "POST", body: JSON.stringify(reqBody) });
          applyAiConfigUI(saved);
          showToast(`${targetFam.family} (${chosen.label})`);
        } catch (err) {
          showToast("Model switch failed: " + err.message, 4000);
        }
      });
    });
  }

  // 2. Effort / Tier Dropdown (strictly correlated to active model family!)
  if (el.aiEffortWrap && el.aiEffortLabel && el.aiEffortMenu) {
    const efforts = (activeFam && activeFam.efforts) || [];
    const showEffort = !!(pState.configured && efforts.length > 1);
    el.aiEffortWrap.style.display = showEffort ? "block" : "none";
    el.aiEffortLabel.textContent = (activeEff && activeEff.label) || "Low";

    const effHtml = efforts.map((eff) => {
      const isSel = activeEff && eff.key === activeEff.key && eff.modelId === activeEff.modelId;
      const sub = EFFORT_SUBTITLES[eff.key] || "";
      return `
        <button type="button" class="ai-pop-item ${isSel ? "selected" : ""}" data-pick-effort="${escapeHtml(eff.key)}" data-pick-modelid="${escapeHtml(eff.modelId)}" role="option" aria-selected="${isSel}">
          <div class="ai-pop-item-info">
            <span class="ai-pop-item-title">${escapeHtml(eff.label)}</span>
            ${sub ? `<span class="ai-pop-item-sub">${escapeHtml(sub)}</span>` : ""}
          </div>
          ${CHECK_SVG}
        </button>
      `;
    }).join("");
    el.aiEffortMenu.innerHTML = `<div class="ai-pop-heading">Reasoning Effort</div>${effHtml}`;

    el.aiEffortMenu.querySelectorAll("[data-pick-effort]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const effKey = btn.dataset.pickEffort;
        const mdlId = btn.dataset.pickModelid;
        closeAllPopovers();
        const reqBody = {
          provider: prov,
          model: mdlId,
          chatSessionId: state.aiChatSessionId,
        };
        if (["low", "medium", "high", "xhigh", "max"].includes(effKey)) {
          reqBody.effort = effKey;
        }
        try {
          const saved = await api("/api/ai/config", { method: "POST", body: JSON.stringify(reqBody) });
          applyAiConfigUI(saved);
          showToast(`Effort: ${btn.querySelector(".ai-pop-item-title").textContent}`);
        } catch (err) {
          showToast("Effort switch failed: " + err.message, 4000);
        }
      });
    });
  }

  // 3. Application Mode Dropdown (Edit / Auto-Apply / Ask)
  if (el.aiModeWrap && el.aiModeLabel && el.aiModeMenu) {
    const curModeObj = APP_MODES.find((m) => m.key === savedMode) || APP_MODES[0];
    el.aiModeLabel.textContent = curModeObj.label;

    const modeHtml = APP_MODES.map((m) => {
      const isSel = m.key === curModeObj.key;
      return `
        <button type="button" class="ai-pop-item ${isSel ? "selected" : ""}" data-pick-mode="${escapeHtml(m.key)}" role="option" aria-selected="${isSel}">
          <div class="ai-pop-item-info">
            <span class="ai-pop-item-title">${escapeHtml(m.label)}</span>
            <span class="ai-pop-item-sub">${escapeHtml(m.sub)}</span>
          </div>
          ${CHECK_SVG}
        </button>
      `;
    }).join("");
    el.aiModeMenu.innerHTML = `<div class="ai-pop-heading">Application Mode</div>${modeHtml}`;

    el.aiModeMenu.querySelectorAll("[data-pick-mode]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mKey = btn.dataset.pickMode;
        closeAllPopovers();
        try {
          const saved = await api("/api/ai/config", {
            method: "POST",
            body: JSON.stringify({ provider: prov, appMode: mKey }),
          });
          applyAiConfigUI(saved);
          const obj = APP_MODES.find((x) => x.key === mKey);
          showToast(`Mode: ${(obj && obj.label) || mKey}`);
        } catch (err) {
          showToast("Mode change failed: " + err.message, 4000);
        }
      });
    });
  }
}

export function applyAiConfigUI(cfg) {
  state.aiConfig = cfg;
  const prov = cfg.provider || "gemini";
  const meta = PROVIDER_META[prov] || PROVIDER_META.gemini;
  const pState = (cfg.providers && cfg.providers[prov]) || {
    configured: false, authMode: "subscription", models: [], model: "", modelCatalog: [],
  };
  const isSub = pState.authMode === "subscription";

  // Topbar button & drawer header with native provider logo
  el.aiBtnLogo.innerHTML = getLlmLogoSvg(prov, 14);
  el.aiBtnLabel.textContent = meta.name;
  el.aiHeaderLogo.innerHTML = getLlmLogoSvg(prov, 16);
  el.aiHeaderName.textContent = meta.name;
  el.aiPromptInput.placeholder = `Ask ${meta.name} to edit your LaTeX...`;

  if (!state.aiWarmupPromise) {
    if (pState.configured && (pState.warmed || cfg.warmed)) {
      setWarmIndicator("ready");
    } else {
      setWarmIndicator("");
    }
  }

  // Claude-style correlated Model, Effort, and Mode popovers
  renderComposerPopovers(prov, pState, cfg);

  // Quiet Account Settings panel (gear icon)
  const statusEl = $("ai-account-status");
  const signInBtn = $("ai-account-signin-btn");
  const signOutBtn = $("ai-account-signout-btn");
  const useAccBtn = $("ai-use-account-btn");
  if (statusEl) {
    if (pState.configured && isSub) {
      statusEl.textContent = pState.accountEmail
        ? `Signed in as ${pState.accountEmail}`
        : `Connected to your ${pState.accountLabel || meta.name}`;
    } else if (pState.configured && pState.authMode === "apikey") {
      statusEl.textContent = `Connected via API key (${pState.keyHint || "saved"})`;
    } else if (prov === "ollama" && pState.configured) {
      statusEl.textContent = "Connected to local Ollama";
    } else {
      statusEl.textContent = `Not signed in to ${meta.name}`;
    }
  }
  if (signInBtn) {
    signInBtn.textContent = pState.configured ? "Switch Account" : (pState.buttonLabel || `Sign in with ${meta.name}`);
    signInBtn.style.display = prov === "ollama" ? "none" : "inline-flex";
  }
  if (signOutBtn) {
    signOutBtn.style.display = (pState.configured && isSub) ? "inline-flex" : "none";
  }
  if (useAccBtn) {
    useAccBtn.style.display = (!isSub && pState.supportsApiKey) ? "inline-flex" : "none";
  }

  el.aiModelInput.value = pState.model || "";
  el.aiBaseUrlInput.value = pState.baseUrl || "";
  el.aiKeyInput.value = "";
  el.aiKeyField.style.display = pState.supportsApiKey ? "block" : "none";
  el.aiBaseUrlField.style.display = (prov === "ollama" || prov === "chatgpt" || prov === "claude") ? "block" : "none";
  el.aiKeyHint.textContent = pState.hasApiKey
    ? (pState.source === "env" ? "(env var)" : `(saved ${pState.keyHint})`)
    : "";

  // Clean 3-provider bar (+ Ollama only if locally running so there's zero clutter)
  const ollamaRunning = !!(cfg.providers && cfg.providers.ollama && cfg.providers.ollama.running);
  const order = ollamaRunning
    ? ["gemini", "claude", "chatgpt", "ollama"]
    : ["gemini", "claude", "chatgpt"];

  el.aiProviderBar.innerHTML = order
    .filter((id) => PROVIDER_META[id] && cfg.providers && cfg.providers[id])
    .map((id) => {
      const m = PROVIDER_META[id];
      const st = cfg.providers[id];
      const active = id === prov ? "active" : "";
      const dot = st.configured ? `<span class="prov-dot" title="Signed in"></span>` : "";
      return `<button type="button" class="prov-pill ${active}" data-switch-prov="${escapeHtml(id)}"><span class="llm-ico">${getLlmLogoSvg(id, 13)}</span><span>${escapeHtml(m.name)}</span>${dot}</button>`;
    }).join("");

  el.aiProviderBar.querySelectorAll("[data-switch-prov]").forEach((btn) => {
    btn.addEventListener("click", () => switchAiProvider(btn.dataset.switchProv));
  });

  if (el.fixErrorsAiBtn.style.display !== "none") {
    el.fixErrorsAiBtn.innerHTML = `<span class="llm-ico">${getLlmLogoSvg(prov, 12)}</span><span>Fix with ${escapeHtml(meta.name)}</span>`;
  }

  renderConnectCard(prov, meta, pState);
}

function renderConnectCard(prov, meta, pState) {
  if (pState.configured) {
    el.aiConnectCard.style.display = "none";
    el.aiConnectCard.dataset.busyMode = "";
    return;
  }
  el.aiConnectCard.style.display = "flex";

  const live = connectLiveState[prov] || (pState.connecting ? {
    running: true,
    stage: pState.connectStage,
    detail: pState.connectDetail || "First-time load/connecting can take a while.",
    percent: Number(pState.connectPercent || 0),
    downloading: !!pState.connectDownloading,
    indeterminate: !!pState.connectIndeterminate,
    awaitingCode: !!pState.connectAwaitingCode,
    authUrl: pState.connectAuthUrl || "",
    deviceCode: pState.connectDeviceCode || "",
    verifyingCode: !!pState.connectVerifyingCode,
    error: "",
  } : null);
  const isBusy = !!(live && live.running);
  const awaitingCode = isBusy && !!(live && live.awaitingCode);
  const verifyingCode = isBusy && !!(live && live.verifyingCode);
  const authUrl = (live && live.authUrl && isSafeHttpUrl(live.authUrl)) ? live.authUrl : "";
  const deviceCode = (live && live.deviceCode) || "";
  const stageText = (live && live.stage) || "";
  const detailText = (live && live.detail) || "First-time load/connecting can take a while.";
  const pct = Math.max(0, Math.min(100, Number((live && live.percent) || 0)));
  const isDownloading = !!(live && live.downloading);
  const isIndet = isBusy && (!!(live && live.indeterminate) || (!isDownloading && pct <= 10));
  const errText = (live && live.error) || "";

  const modeKey = !isBusy ? "idle" : (awaitingCode ? `${prov}:code` : (deviceCode ? `${prov}:device` : `${prov}:prog`));

  // Smooth in-place progress update while busy in progress mode (never steals focus from code input!)
  if (isBusy && !awaitingCode && !deviceCode && el.aiConnectCard.dataset.busyMode === modeKey && $("ai-connect-progress-fill")) {
    const btnLbl = $("ai-connect-btn-label");
    if (btnLbl) btnLbl.textContent = verifyingCode ? "Verifying..." : (isDownloading ? "Setting up..." : "Connecting...");
    const stageEl = $("ai-connect-stage");
    if (stageEl) stageEl.textContent = stageText || `Connecting to ${meta.name}...`;
    const pctEl = $("ai-connect-pct");
    if (pctEl) pctEl.textContent = (!isIndet && pct > 0) ? `${pct}%` : "";
    const fillEl = $("ai-connect-progress-fill");
    if (fillEl) {
      fillEl.classList.toggle("indeterminate", isIndet);
      fillEl.style.width = isIndet ? "" : `${pct}%`;
    }
    const detailEl = $("ai-connect-detail");
    if (detailEl) detailEl.textContent = detailText;
    return;
  }

  // If already displaying code box for this provider and only authUrl/error refreshed, update cleanly without wiping typed text
  if (awaitingCode && el.aiConnectCard.dataset.busyMode === modeKey && $("ai-code-input")) {
    const linkEl = $("ai-auth-open-link");
    if (linkEl && authUrl) {
      linkEl.href = authUrl;
      linkEl.style.display = "inline-flex";
    }
    const errEl = $("ai-code-err");
    if (errEl) {
      errEl.textContent = errText;
      errEl.style.display = errText ? "block" : "none";
    }
    if (errText) {
      const inp = $("ai-code-input");
      if (inp) { inp.value = ""; inp.focus(); }
    }
    return;
  }

  el.aiConnectCard.dataset.busyMode = modeKey;
  const headline = pState.headline || `Connect ${meta.name}`;
  const desc = pState.description || `Sign in with your ${meta.fullName} account to connect to your personal ${meta.name}.`;
  const btnLabel = pState.buttonLabel || `Sign in with ${meta.name}`;
  const detectedHint = pState.accountEmail
    ? `<div style="font-size:11px;color:var(--text-dim);">Account detected on this PC: <strong>${escapeHtml(pState.accountEmail)}</strong></div>`
    : "";

  if (awaitingCode) {
    const openLink = authUrl
      ? `<a id="ai-auth-open-link" class="btn btn-sm" href="${escapeHtml(authUrl)}" target="_blank" rel="noopener" style="text-decoration:none;align-self:flex-start;">Open Sign-In Page &#8599;</a>`
      : `<a id="ai-auth-open-link" class="btn btn-sm" href="#" target="_blank" rel="noopener" style="text-decoration:none;align-self:flex-start;display:none;">Open Sign-In Page &#8599;</a>`;

    el.aiConnectCard.innerHTML = `
      <div class="ai-connect-head">
        <span class="llm-ico">${getLlmLogoSvg(prov, 20)}</span>
        <span>Finish ${escapeHtml(meta.name)} Sign-In</span>
      </div>
      <div class="ai-code-box">
        <div class="ai-code-step"><strong>1.</strong> Sign in with your ${escapeHtml(pState.accountLabel || meta.name)} in the browser tab that opened.</div>
        ${openLink}
        <div class="ai-code-step" style="margin-top:4px;"><strong>2.</strong> Copy the code shown in your browser and paste it here:</div>
        <div class="ai-code-row">
          <input id="ai-code-input" type="text" autocomplete="off" spellcheck="false" placeholder="Paste sign-in code..." />
        </div>
        <div style="display:flex;gap:6px;margin-top:2px;">
          <button id="ai-code-submit" type="button" class="btn btn-primary" style="flex:1;justify-content:center;">Complete Sign-In</button>
          <button id="ai-connect-cancel" type="button" class="btn">Cancel</button>
        </div>
        <div id="ai-code-err" style="font-size:11.5px;color:var(--red);line-height:1.4;display:${errText ? "block" : "none"};">${escapeHtml(errText)}</div>
      </div>
    `;

    const codeInput = $("ai-code-input");
    const submitBtn = $("ai-code-submit");
    const cancelBtn = $("ai-connect-cancel");
    const doSubmit = () => submitAccountSignInCode(prov, codeInput ? codeInput.value : "");
    if (submitBtn) submitBtn.addEventListener("click", doSubmit);
    if (codeInput) {
      codeInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); doSubmit(); }
      });
      setTimeout(() => codeInput.focus(), 40);
    }
    if (cancelBtn) cancelBtn.addEventListener("click", () => cancelAccountSignIn(prov));
    return;
  }

  const deviceBlock = deviceCode
    ? `<div class="ai-code-box">
        <div class="ai-code-step">Enter this one-time code in the browser tab that opened:</div>
        <div class="ai-device-code">${escapeHtml(deviceCode)}</div>
        ${authUrl ? `<a class="btn btn-sm" href="${escapeHtml(authUrl)}" target="_blank" rel="noopener" style="text-decoration:none;align-self:flex-start;">Open Sign-In Page &#8599;</a>` : ""}
      </div>`
    : "";

  const progressBlock = isBusy
    ? `<div class="ai-progress-wrap">
        <div class="ai-progress-row">
          <span id="ai-connect-stage">${escapeHtml(stageText || `Connecting to ${meta.name}...`)}</span>
          <span id="ai-connect-pct" class="ai-progress-pct">${(!isIndet && pct > 0) ? `${pct}%` : ""}</span>
        </div>
        <div class="progress-track progress-track-sm">
          <div id="ai-connect-progress-fill" class="progress-fill${isIndet ? " indeterminate" : ""}" style="${isIndet ? "" : `width:${pct}%;`}"></div>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div id="ai-connect-detail" class="ai-progress-hint">${escapeHtml(detailText)}</div>
          <button id="ai-connect-cancel" type="button" class="btn btn-sm btn-ghost" style="flex-shrink:0;">Cancel</button>
        </div>
        ${authUrl && !deviceCode ? `<a class="ai-link" href="${escapeHtml(authUrl)}" target="_blank" rel="noopener">Open sign-in page in browser &#8599;</a>` : ""}
      </div>`
    : `<div class="ai-progress-hint">First-time setup &amp; connecting can take a while.</div>`;

  el.aiConnectCard.innerHTML = `
    <div class="ai-connect-head">
      <span class="llm-ico">${getLlmLogoSvg(prov, 20)}</span>
      <span>${escapeHtml(headline)}</span>
    </div>
    <div class="ai-connect-sub">${escapeHtml(desc)}</div>
    ${detectedHint}
    <button id="inline-account-signin" type="button" class="btn btn-primary" style="width:100%;justify-content:center;padding:8px 12px;" ${isBusy ? "disabled" : ""}>
      ${isBusy ? `<span class="spin" style="margin-right:6px;"></span><span id="ai-connect-btn-label">${verifyingCode ? "Verifying..." : (isDownloading ? "Setting up..." : "Connecting...")}</span>` : `<span class="llm-ico">${getLlmLogoSvg(prov, 14)}</span><span>${escapeHtml(btnLabel)}</span>`}
    </button>
    ${deviceBlock}
    ${progressBlock}
    ${errText ? `<div style="font-size:11.5px;color:var(--red);line-height:1.4;">${escapeHtml(errText)}</div>` : ""}
  `;

  const signBtn = $("inline-account-signin");
  if (signBtn) {
    signBtn.addEventListener("click", () => startAccountSignIn(prov));
  }
  const cancelBtn = $("ai-connect-cancel");
  if (cancelBtn) {
    cancelBtn.addEventListener("click", () => cancelAccountSignIn(prov));
  }
}

export async function switchAiProvider(prov) {
  closeAllPopovers();
  setAiTestStatus(null, "");
  state.aiChatSessionId = "chat-" + Date.now();
  try {
    const saved = await api("/api/ai/config", { method: "POST", body: JSON.stringify({ provider: prov }) });
    applyAiConfigUI(saved);
    const pState = (saved.providers && saved.providers[prov]) || {};
    if (pState.configured && !pState.warmed) {
      runAiWarmup(false);
    }
  } catch (err) {
    showToast("Failed to switch provider: " + err.message, 4000);
  }
}

function appendAiMessage(role, text, proposal = null, providerId = null, errMeta = null) {
  const prov = providerId || state.aiConfig.provider || "gemini";
  const meta = PROVIDER_META[prov] || PROVIDER_META.gemini;

  const outer = document.createElement("div");
  outer.className = "ai-msg-wrap";

  if (role === "assistant") {
    const head = document.createElement("div");
    head.className = "ai-msg-meta";
    const modelTag = proposal && proposal.model && !["Account Default", "Subscription", "Default"].includes(proposal.model)
      ? ` · ${escapeHtml(proposal.model)}`
      : "";
    const ctxMap = { unchanged: " · cached file", diff: " · diff only", window: " · excerpt" };
    const ctxTag = (proposal && proposal.contextMode && ctxMap[proposal.contextMode]) || "";
    head.innerHTML = `<span class="llm-ico">${getLlmLogoSvg(prov, 13)}</span><span>${escapeHtml(meta.name)}${modelTag}${ctxTag}</span>`;
    outer.appendChild(head);
  }

  const bubble = document.createElement("div");
  bubble.className = `ai-msg ${role === "user" ? "ai-msg-user" : "ai-msg-bot"}`;
  if (role === "user") {
    bubble.textContent = text;
  } else {
    bubble.innerHTML = renderSimpleMarkdown(text);
  }

  if (errMeta && prov !== "ollama") {
    const pState = (state.aiConfig.providers && state.aiConfig.providers[prov]) || {};
    const showSignIn = errMeta.authRequired || pState.authMode === "apikey";
    if (showSignIn) {
      const authBar = document.createElement("div");
      authBar.style.cssText = "display:flex;gap:6px;margin-top:8px;justify-content:flex-end;flex-wrap:wrap;";
      const signInBtn = document.createElement("button");
      signInBtn.type = "button";
      signInBtn.className = "btn btn-sm btn-primary";
      signInBtn.textContent = pState.buttonLabel || `Sign in with ${meta.name}`;
      signInBtn.addEventListener("click", () => startAccountSignIn(prov));
      authBar.appendChild(signInBtn);
      bubble.appendChild(authBar);
    }
  }

  if (proposal && proposal.proposedContent) {
    const diffEl = document.createElement("div");
    diffEl.className = "ai-diff-mini";
    diffEl.innerHTML = renderUnifiedDiffHtml(proposal.diff || "(Updated LaTeX ready)");
    bubble.appendChild(diffEl);

    const bar = document.createElement("div");
    bar.style.cssText = "display:flex;gap:6px;margin-top:8px;justify-content:flex-end;align-items:center;";
    const fullDiffBtn = document.createElement("button");
    fullDiffBtn.className = "btn btn-sm";
    fullDiffBtn.textContent = "Expand Diff";
    fullDiffBtn.addEventListener("click", () => {
      openDiffModal(
        `Proposed Edit: ${state.currentFile}`,
        proposal.diff || "",
        proposal.applied ? null : () => applyAiProposal(proposal.proposedContent),
      );
    });
    bar.appendChild(fullDiffBtn);

    if (proposal.applied && proposal.snapshot) {
      const badge = document.createElement("span");
      badge.className = "pill pill-ok";
      badge.textContent = "Applied";
      const undoBtn = document.createElement("button");
      undoBtn.className = "btn btn-sm";
      undoBtn.textContent = "Undo";
      undoBtn.addEventListener("click", () => restoreSnapshot(proposal.snapshot.id, state.currentFile));
      bar.appendChild(badge);
      bar.appendChild(undoBtn);
    } else {
      const applyBtn = document.createElement("button");
      applyBtn.className = "btn btn-sm btn-primary";
      applyBtn.textContent = "Apply & Recompile";
      applyBtn.addEventListener("click", () => applyAiProposal(proposal.proposedContent, applyBtn));
      bar.appendChild(applyBtn);
    }
    bubble.appendChild(bar);
  }

  outer.appendChild(bubble);
  el.aiMessages.appendChild(outer);
  el.aiBody.scrollTop = el.aiBody.scrollHeight;
}

export async function applyAiProposal(newContent, btn = null) {
  if (!state.projectId || !state.currentFile) return;
  if (btn) { btn.disabled = true; btn.textContent = "Applying..."; }
  try {
    const res = await api("/api/ai/apply", {
      method: "POST",
      body: JSON.stringify({ projectId: state.projectId, file: state.currentFile, content: newContent }),
    });
    state.savedContent = newContent;
    el.textarea.value = newContent;
    setDirty(false);
    renderHighlightAndGutter();
    if (res.build) applyBuildResult(res.build);
    await loadSnapshots();
    closeDiffModal();
    if (btn) btn.textContent = "Applied";
    showToast("Edit applied & PDF recompiled (backup saved in History)");
  } catch (err) {
    if (btn) { btn.disabled = false; btn.textContent = "Apply & Recompile"; }
    showToast("Apply failed: " + err.message, 4000);
  }
}

export async function sendAiPrompt(overridePrompt = null) {
  if (state.aiBusy || !state.projectId || !state.currentFile) return;
  const prompt = (overridePrompt !== null ? overridePrompt : el.aiPromptInput.value).trim();
  if (!prompt) return;

  closeAllPopovers();
  const cfg = state.aiConfig || {};
  const prov = cfg.provider || "gemini";
  const meta = PROVIDER_META[prov] || PROVIDER_META.gemini;
  const pState = (cfg.providers && cfg.providers[prov]) || {};
  if (!pState.configured) {
    el.aiConnectCard.scrollIntoView({ behavior: "smooth", block: "start" });
    showToast(`Sign in to ${meta.name} first`);
    return;
  }

  if (state.dirty && !state.isBinary) await saveCurrentFile();
  const selection = el.textarea.value.slice(el.textarea.selectionStart, el.textarea.selectionEnd);
  el.aiPromptInput.value = "";

  appendAiMessage("user", prompt);
  state.aiBusy = true;
  el.aiSendBtn.disabled = true;
  el.aiSendBtn.innerHTML = `<span class="spin"></span>`;

  const outer = document.createElement("div");
  outer.className = "ai-msg-wrap";
  const head = document.createElement("div");
  head.className = "ai-msg-meta";
  head.innerHTML = `<span class="llm-ico">${getLlmLogoSvg(prov, 13)}</span><span>${escapeHtml(meta.name)}</span>`;
  const bubble = document.createElement("div");
  bubble.className = "ai-msg ai-msg-bot";
  bubble.innerHTML = `<span class="spin" style="vertical-align:-2px;margin-right:6px;"></span><span style="color:var(--text-muted);">Thinking...</span>`;
  outer.appendChild(head);
  outer.appendChild(bubble);
  el.aiMessages.appendChild(outer);
  el.aiBody.scrollTop = el.aiBody.scrollHeight;

  let errMeta = null;
  try {
    // If initial background warmup is still finishing, wait for it so the prompt runs on the warm session
    if (state.aiWarmupPromise) {
      await state.aiWarmupPromise;
    }
    const freshCfg = state.aiConfig || {};
    const freshPState = (freshCfg.providers && freshCfg.providers[prov]) || pState;
    const appMode = freshCfg.appMode || (freshCfg.autoApply ? "auto" : "edit");
    const effort = freshCfg.effort || "low";
    const resolved = resolveCatalogSelection(freshPState, effort);

    const payloadBody = JSON.stringify({
      projectId: state.projectId,
      file: state.currentFile,
      prompt,
      selection,
      includeErrors: true,
      history: state.aiHistory,
      autoApply: appMode === "auto",
      appMode,
      effort,
      model: resolved.modelId || freshPState.model || "",
      chatSessionId: state.aiChatSessionId,
    });
    const resp = await fetch("/api/ai/chat-stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-HonTex-Requested-With": "1",
      },
      body: payloadBody,
    });
    let finalRes = null;
    if (resp.status === 404) {
      finalRes = await api("/api/ai/chat", { method: "POST", body: payloadBody });
    } else {
      if (!resp.ok || !resp.body) {
        const errData = await resp.json().catch(() => ({}));
        errMeta = { authRequired: !!errData.authRequired, kind: errData.errorKind || "error" };
        throw new Error(errData.error || `HTTP ${resp.status}`);
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let sseBuf = "";
      let rawStreamed = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        sseBuf += decoder.decode(value, { stream: true });
        const parts = sseBuf.split("\n\n");
        sseBuf = parts.pop() || "";
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith("data:")) continue;
          let evt;
          try { evt = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
          if (evt.type === "delta" && evt.text) {
            rawStreamed += evt.text;
            const fenceIdx = rawStreamed.search(/```latex-(patch|replace)/);
            if (fenceIdx !== -1) {
              const prose = rawStreamed.slice(0, fenceIdx).trim();
              bubble.innerHTML = (prose ? renderSimpleMarkdown(prose) : "") +
                `<div style="margin-top:6px;font-size:11.5px;color:var(--text-muted);display:flex;align-items:center;gap:6px;"><span class="spin"></span><span>Drafting LaTeX edit...</span></div>`;
            } else {
              bubble.innerHTML = renderSimpleMarkdown(rawStreamed);
            }
            el.aiBody.scrollTop = el.aiBody.scrollHeight;
          } else if (evt.type === "done" && evt.result) {
            finalRes = evt.result;
          } else if (evt.type === "error") {
            errMeta = { authRequired: !!evt.authRequired, kind: evt.errorKind || "error" };
            throw new Error(evt.error || "Stream failed");
          }
        }
      }
    }

    if (!finalRes) throw new Error("Empty response from AI");
    outer.remove();
    state.aiHistory.push({ role: "user", content: prompt });
    state.aiHistory.push({ role: "assistant", content: finalRes.reply });
    if (finalRes.applied && finalRes.proposedContent) {
      state.savedContent = finalRes.proposedContent;
      el.textarea.value = finalRes.proposedContent;
      setDirty(false);
      renderHighlightAndGutter();
      if (finalRes.build) applyBuildResult(finalRes.build);
      loadSnapshots();
    }
    appendAiMessage("assistant", finalRes.reply, finalRes, finalRes.provider);
  } catch (err) {
    outer.remove();
    appendAiMessage("assistant", "Error: " + err.message, null, prov, errMeta);
    if (errMeta && errMeta.authRequired) {
      api("/api/ai/config").then((fresh) => applyAiConfigUI(fresh)).catch(() => {});
    }
  } finally {
    state.aiBusy = false;
    el.aiSendBtn.disabled = false;
    el.aiSendBtn.innerHTML = SEND_ARROW_SVG;
  }
}

export function toggleAiDrawer(forceState = null) {
  const open = forceState !== null ? forceState : !el.aiDrawer.classList.contains("visible");
  el.aiDrawer.classList.toggle("visible", open);
  el.aiToggleBtn.classList.toggle("active", open);
  closeAllPopovers();
  if (open) {
    updateSelectionHint();
    api("/api/ai/config").then((fresh) => {
      applyAiConfigUI(fresh);
      const prov = fresh.provider || "gemini";
      const pState = (fresh.providers && fresh.providers[prov]) || {};
      if (pState.configured && (!state.aiWarmedOnce || !pState.warmed)) {
        runAiWarmup(false);
      }
    }).catch(() => {});
    setTimeout(() => el.aiPromptInput.focus(), 60);
  }
  scheduleGutterSync();
}

export function bindAiEvents() {
  el.aiToggleBtn.addEventListener("click", () => toggleAiDrawer());
  $("ai-close-btn").addEventListener("click", () => toggleAiDrawer(false));
  $("ai-clear-btn").addEventListener("click", () => {
    closeAllPopovers();
    state.aiHistory = [];
    state.aiChatSessionId = "chat-" + Date.now();
    el.aiMessages.innerHTML = "";
    api("/api/ai/reset-session", {
      method: "POST",
      body: JSON.stringify({ projectId: state.projectId, chatSessionId: state.aiChatSessionId }),
    }).then(() => runAiWarmup(false)).catch(() => {});
    showToast("Started new chat");
  });
  $("ai-settings-btn").addEventListener("click", () => {
    closeAllPopovers();
    const opening = !el.aiSettingsPanel.classList.contains("visible");
    el.aiSettingsPanel.classList.toggle("visible", opening);
    if (!opening) setAiTestStatus(null, "");
  });
  $("ai-settings-cancel").addEventListener("click", () => {
    el.aiSettingsPanel.classList.remove("visible");
    setAiTestStatus(null, "");
  });

  // Claude-style popover triggers & click-outside/Escape dismissal
  if (el.aiModelTrigger) {
    el.aiModelTrigger.addEventListener("click", (e) => { e.stopPropagation(); togglePopover(el.aiModelWrap); });
  }
  if (el.aiEffortTrigger) {
    el.aiEffortTrigger.addEventListener("click", (e) => { e.stopPropagation(); togglePopover(el.aiEffortWrap); });
  }
  if (el.aiModeTrigger) {
    el.aiModeTrigger.addEventListener("click", (e) => { e.stopPropagation(); togglePopover(el.aiModeWrap); });
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".ai-pop-wrap")) closeAllPopovers();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeAllPopovers();
  });

  $("ai-account-signin-btn").addEventListener("click", () => {
    el.aiSettingsPanel.classList.remove("visible");
    startAccountSignIn(state.aiConfig.provider);
  });

  // Explicit download consent modal actions (Gemini, Claude, ChatGPT)
  if ($("ai-install-close")) $("ai-install-close").addEventListener("click", closeAiInstallModal);
  if ($("ai-install-cancel")) $("ai-install-cancel").addEventListener("click", closeAiInstallModal);
  if ($("ai-install-confirm")) {
    $("ai-install-confirm").addEventListener("click", () => {
      const prov = pendingInstallProvider;
      closeAiInstallModal();
      if (prov) startAccountSignIn(prov, true);
    });
  }
  if ($("ai-install-apikey")) {
    $("ai-install-apikey").addEventListener("click", async () => {
      const prov = pendingInstallProvider || state.aiConfig.provider || "gemini";
      closeAiInstallModal();
      if (el.settingsModal) el.settingsModal.classList.remove("visible");
      if (!el.aiDrawer.classList.contains("visible")) toggleAiDrawer(true);
      if (state.aiConfig.provider !== prov) await switchAiProvider(prov);
      el.aiSettingsPanel.classList.add("visible");
      const adv = $("ai-advanced-details");
      if (adv) adv.open = true;
      setTimeout(() => { if (el.aiKeyInput) el.aiKeyInput.focus(); }, 60);
    });
  }
  $("ai-account-signout-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/ai/disconnect", {
        method: "POST",
        body: JSON.stringify({ provider: state.aiConfig.provider }),
      });
      if (res.config) applyAiConfigUI(res.config);
      el.aiSettingsPanel.classList.remove("visible");
      showToast("Signed out");
    } catch (err) {
      showToast("Sign out failed: " + err.message, 4000);
    }
  });
  $("ai-use-account-btn").addEventListener("click", async () => {
    const saved = await api("/api/ai/config", {
      method: "POST",
      body: JSON.stringify({ provider: state.aiConfig.provider, authMode: "subscription" }),
    });
    applyAiConfigUI(saved);
    el.aiSettingsPanel.classList.remove("visible");
  });

  $("ai-settings-save").addEventListener("click", async () => {
    try {
      const saved = await api("/api/ai/config", {
        method: "POST",
        body: JSON.stringify({
          provider: state.aiConfig.provider,
          model: el.aiModelInput.value.trim(),
          apiKey: el.aiKeyInput.value.trim(),
          baseUrl: el.aiBaseUrlInput.value.trim(),
        }),
      });
      applyAiConfigUI(saved);
      el.aiSettingsPanel.classList.remove("visible");
      setAiTestStatus(null, "");
      showToast("Settings saved");
    } catch (err) {
      setAiTestStatus("err", `&#10007; Save failed: ${escapeHtml(err.message)}`);
    }
  });
  $("ai-test-btn").addEventListener("click", async () => {
    const btn = $("ai-test-btn");
    const prov = state.aiConfig.provider || "gemini";
    const meta = PROVIDER_META[prov] || { name: prov, fullName: prov };
    btn.disabled = true;
    btn.textContent = "Testing...";
    setAiTestStatus("testing", `<span class="spin" style="vertical-align:-2px;margin-right:6px;"></span>Checking <strong>${escapeHtml(meta.name)}</strong>...`);
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 35000);
      let r;
      try {
        r = await api("/api/ai/test", {
          method: "POST",
          body: JSON.stringify({ provider: prov }),
          signal: ctrl.signal,
        });
      } finally {
        clearTimeout(timer);
      }
      const ms = r.durationMs ? ` in ${r.durationMs}ms` : "";
      setAiTestStatus("ok", `&#10003; Connected to <strong>${escapeHtml(meta.name)}</strong>${ms}`);
      showToast(`Connected to ${meta.name}${ms}`);
    } catch (err) {
      const msg = err && err.name === "AbortError" ? "Connection timed out." : (err && err.message ? err.message : "Failed");
      setAiTestStatus("err", `&#10007; ${escapeHtml(msg)}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Test Connection";
    }
  });

  el.fixErrorsAiBtn.addEventListener("click", () => {
    toggleAiDrawer(true);
    sendAiPrompt("Fix the current LaTeX compilation errors in this document.");
  });
  el.aiSendBtn.addEventListener("click", () => sendAiPrompt());
  el.aiPromptInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendAiPrompt();
    }
  });
  document.querySelectorAll(".ai-chip").forEach((chip) => {
    chip.addEventListener("click", () => sendAiPrompt(chip.dataset.aiprompt));
  });
}
