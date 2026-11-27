/**
 * Studio Settings, Unified Account Management (Gemini, Claude, ChatGPT, Google Drive),
 * Appearance & Accent Themes, In-App Updater, First-Run TinyTeX Setup, and Crash Reports.
 */

import {
  $,
  ICONS,
  PROVIDER_META,
  api,
  el,
  escapeHtml,
  getLlmLogoSvg,
  isSafeHttpUrl,
  showToast,
  state,
} from "./state.js";
import { compileProject } from "./preview.js";
import { applyAiConfigUI, cancelAccountSignIn, startAccountSignIn, submitAccountSignInCode } from "./ai.js";
import { openStorageModal } from "./storage.js";

const VALID_THEMES = new Set(["dark", "midnight", "light"]);
const VALID_ACCENTS = new Set(["vice", "emerald", "violet", "ocean", "amber"]);

const GDRIVE_LOGO_SVG = `<svg width="18" height="18" viewBox="0 0 87.3 78" aria-hidden="true">
  <path d="m6.6 66.85 3.85 6.65c.8 1.4 1.95 2.5 3.3 3.3l13.75-23.8h-27.5c0 1.55.4 3.1 1.2 4.5z" fill="#0066da"/>
  <path d="m43.65 25-13.75-23.8c-1.35.8-2.5 1.9-3.3 3.3l-25.4 44a9.06 9.06 0 0 0 -1.2 4.5h27.5z" fill="#00ac47"/>
  <path d="m73.55 76.8c1.35-.8 2.5-1.9 3.3-3.3l1.6-2.75 7.65-13.25c.8-1.4 1.2-2.95 1.2-4.5h-27.502l5.852 11.5z" fill="#ea4335"/>
  <path d="m43.65 25 13.75-23.8c-1.35-.8-2.9-1.2-4.5-1.2h-18.5c-1.6 0-3.15.45-4.5 1.2z" fill="#00832d"/>
  <path d="m59.8 53h-32.3l-13.75 23.8c1.35.8 2.9 1.2 4.5 1.2h50.8c1.6 0 3.15-.45 4.5-1.2z" fill="#2684fc"/>
  <path d="m73.4 26.5-12.7-22c-.8-1.4-1.95-2.5-3.3-3.3l-13.75 23.8 16.15 28h27.45c0-1.55-.4-3.1-1.2-4.5z" fill="#ffba00"/>
</svg>`;

const accountTestResults = {};

export function initTheme() {
  const savedTheme = localStorage.getItem("hontex-theme-v3") || localStorage.getItem("hontex-theme-v2") || "dark";
  const savedAccent = localStorage.getItem("hontex-accent-v1") || "emerald";
  setTheme(VALID_THEMES.has(savedTheme) ? savedTheme : "dark");
  setAccent(VALID_ACCENTS.has(savedAccent) ? savedAccent : "emerald");
}

export function setTheme(theme) {
  const safeTheme = VALID_THEMES.has(theme) ? theme : "dark";
  document.documentElement.setAttribute("data-theme", safeTheme);
  localStorage.setItem("hontex-theme-v3", safeTheme);
  $("theme-btn").innerHTML = safeTheme === "light" ? ICONS.moon : ICONS.sun;
  document.querySelectorAll("[data-pick-theme]").forEach((b) => {
    b.classList.toggle("active", b.dataset.pickTheme === safeTheme);
  });
}

export function setAccent(accent) {
  const safeAccent = VALID_ACCENTS.has(accent) ? accent : "emerald";
  document.documentElement.setAttribute("data-accent", safeAccent);
  localStorage.setItem("hontex-accent-v1", safeAccent);
  document.querySelectorAll("[data-pick-accent]").forEach((b) => {
    b.classList.toggle("active", b.dataset.pickAccent === safeAccent);
  });
}

export function updateSettingsTexUI() {
  const elSt = $("settings-tex-status");
  const btn = $("settings-install-tex-btn");
  if (!elSt || !state.env) return;
  if (state.env.tools && state.env.tools.pdflatex) {
    elSt.textContent = `Installed and ready (${(state.env.toolPaths && state.env.toolPaths.pdflatex) || "pdflatex"})`;
    if (btn) btn.style.display = "none";
  } else {
    elSt.textContent = "Not detected yet — click to install portable TinyTeX automatically.";
    if (btn) btn.style.display = "inline-flex";
  }
}

// --- Unified Account Management (Gemini, Claude, ChatGPT, Google Drive, Ollama) ---

function setAccountTestFeedback(accountId, kind, text) {
  accountTestResults[accountId] = kind ? { kind, text } : null;
  const node = document.querySelector(`[data-acct-msg="${accountId}"]`);
  if (!node) return;
  if (!kind || !text) {
    node.className = "account-test-msg";
    node.textContent = "";
    return;
  }
  node.className = `account-test-msg visible ${kind}`;
  node.textContent = text;
}

async function testSingleAccount(accountId, btn = null) {
  if (btn) { btn.disabled = true; btn.textContent = "Testing..."; }
  setAccountTestFeedback(accountId, "testing", "Checking connection...");
  try {
    if (accountId === "gdrive") {
      const r = await api("/api/gdrive/test", { method: "POST", body: "{}" });
      const who = r.email ? ` as ${r.email}` : "";
      setAccountTestFeedback(accountId, "ok", `✓ Connected${who} (${r.durationMs}ms)`);
      return true;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 35000);
    let r;
    try {
      r = await api("/api/ai/test", {
        method: "POST",
        body: JSON.stringify({ provider: accountId }),
        signal: ctrl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
    const via = r.authMode === "subscription" ? "Personal Account" : (r.authMode === "local" ? "Local" : "API Key");
    const st = (state.aiConfig && state.aiConfig.providers && state.aiConfig.providers[accountId]) || {};
    const who = (r.authMode === "subscription" && st.accountEmail) ? ` as ${st.accountEmail}` : "";
    const mdl = r.model && !["Account Default", "Subscription", "Default"].includes(r.model) ? ` · ${r.model}` : "";
    setAccountTestFeedback(accountId, "ok", `✓ Working${who} via ${via}${mdl} (${r.durationMs}ms)`);
    return true;
  } catch (err) {
    const msg = err && err.name === "AbortError" ? "Timed out after 35s." : (err && err.message ? err.message : "Connection failed");
    setAccountTestFeedback(accountId, "err", `✗ ${msg}`);
    return false;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "Test"; }
  }
}

export async function loadAccountsUI() {
  const listEl = $("accounts-list");
  if (!listEl) return;

  let aiCfg = state.aiConfig;
  let gdSt = state.gdriveStatus;
  try {
    [aiCfg, gdSt] = await Promise.all([
      api("/api/ai/config"),
      api(`/api/storage/drives?projectId=${encodeURIComponent(state.projectId || "")}`),
    ]);
    applyAiConfigUI(aiCfg);
    state.gdriveStatus = gdSt;
  } catch (_) {}

  const cards = [];

  const activeAiProvider = (aiCfg && aiCfg.provider) || "gemini";

  for (const pid of ["gemini", "claude", "chatgpt"]) {
    const meta = PROVIDER_META[pid];
    const st = (aiCfg && aiCfg.providers && aiCfg.providers[pid]) || {};
    const isSubSignedIn = !!(st.signedIn && st.authMode === "subscription");
    const isApiKeyActive = !!(st.authMode === "apikey" && st.hasApiKey);
    const isConnecting = !!st.connecting;
    const isActiveInChat = activeAiProvider === pid && (isSubSignedIn || isApiKeyActive);

    let badgeClass = "";
    let badgeLabel = "Not connected";
    if (isConnecting) {
      badgeClass = "ok";
      badgeLabel = st.connectStage || "Signing in...";
    } else if (isSubSignedIn) {
      badgeClass = "ok";
      badgeLabel = "Connected";
    } else if (isApiKeyActive) {
      badgeClass = "warn";
      badgeLabel = `API Key (${st.keyHint || "saved"})`;
    }

    // Simple, clear identity & connection details
    const detailParts = [];
    if (isSubSignedIn) {
      if (st.accountEmail) {
        const who = st.accountName && !st.accountEmail.toLowerCase().startsWith(st.accountName.toLowerCase())
          ? `${st.accountName} (${st.accountEmail})`
          : st.accountEmail;
        detailParts.push(`<strong>${escapeHtml(who)}</strong>`);
      } else {
        detailParts.push(escapeHtml(st.accountMethod || st.accountLabel || "Personal account"));
      }
      if (st.accountPlan) detailParts.push(escapeHtml(st.accountPlan));
      else if (st.accountEmail) detailParts.push(escapeHtml(st.accountMethod || st.accountLabel || "Personal account"));
      if (st.model) detailParts.push(`Model: ${escapeHtml(st.model)}`);
    } else if (isApiKeyActive) {
      detailParts.push(`Key ${escapeHtml(st.keyHint || "saved")}`);
      if (st.model) detailParts.push(`Model: ${escapeHtml(st.model)}`);
      if (st.accountEmail) detailParts.push(`Detected: ${escapeHtml(st.accountEmail)}`);
    } else if (st.accountEmail) {
      detailParts.push(`Detected on this PC: ${escapeHtml(st.accountEmail)}`);
    } else {
      detailParts.push(`Sign in with your ${escapeHtml(st.accountLabel || meta.name)} to chat in HonTex`);
    }

    const actions = [];
    if (!isSubSignedIn) {
      const lbl = isApiKeyActive ? `Switch to ${st.accountLabel || meta.name}` : (st.buttonLabel || `Sign in with ${meta.name}`);
      actions.push(`<button type="button" class="btn btn-sm btn-primary" data-acct-signin="${pid}" ${isConnecting ? "disabled" : ""}>${escapeHtml(lbl)}</button>`);
    }
    if (isSubSignedIn || isApiKeyActive) {
      actions.push(`<button type="button" class="btn btn-sm" data-acct-test="${pid}">Test</button>`);
    }
    if (isSubSignedIn) {
      actions.push(`<button type="button" class="btn btn-sm" data-acct-signout="${pid}">Sign Out</button>`);
    }
    if (st.hasApiKey) {
      actions.push(`<button type="button" class="btn btn-sm" data-acct-clearkey="${pid}">Remove Key</button>`);
    }

    const prevMsg = accountTestResults[pid];
    const msgCls = prevMsg ? `account-test-msg visible ${prevMsg.kind}` : "account-test-msg";
    const msgTxt = prevMsg ? escapeHtml(prevMsg.text) : "";
    const activePill = isActiveInChat ? `<span class="account-pill active-chat">Active</span>` : "";
    const pct = Math.max(0, Math.min(100, Number(st.connectPercent || 0)));
    const isIndet = isConnecting && (!!st.connectIndeterminate || (!st.connectDownloading && pct <= 10));
    const safeAuthUrl = (st.connectAuthUrl && isSafeHttpUrl(st.connectAuthUrl)) ? st.connectAuthUrl : "";
    const connectErr = st.connectError || "";
    let connectProgHtml = "";
    if (isConnecting && st.connectAwaitingCode) {
      connectProgHtml = `
        <div class="ai-code-box" data-acct-codebox="${pid}">
          <div class="ai-code-step"><strong>1.</strong> Sign in in the browser window that opened. <a class="ai-link" data-acct-auth-link="${pid}" href="${safeAuthUrl ? escapeHtml(safeAuthUrl) : "#"}" target="_blank" rel="noopener" style="display:${safeAuthUrl ? "inline" : "none"};">Open Sign-In Page &#8599;</a></div>
          <div class="ai-code-step"><strong>2.</strong> Paste the code from your browser here:</div>
          <div class="ai-code-row">
            <input type="text" data-acct-code-input="${pid}" autocomplete="off" spellcheck="false" placeholder="Paste sign-in code..." />
            <button type="button" class="btn btn-sm btn-primary" data-acct-code-submit="${pid}">Complete Sign-In</button>
            <button type="button" class="btn btn-sm" data-acct-cancel="${pid}">Cancel</button>
          </div>
          <div data-acct-code-err="${pid}" style="font-size:11.5px;color:var(--red);line-height:1.4;display:${connectErr ? "block" : "none"};">${escapeHtml(connectErr)}</div>
        </div>`;
    } else if (isConnecting) {
      const devHtml = st.connectDeviceCode
        ? `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;"><span style="font-size:11.5px;color:var(--text-muted);">Code:</span><span class="ai-device-code" style="padding:3px 9px;font-size:13px;">${escapeHtml(st.connectDeviceCode)}</span>${safeAuthUrl ? `<a class="ai-link" href="${escapeHtml(safeAuthUrl)}" target="_blank" rel="noopener">Open Sign-In Page &#8599;</a>` : ""}</div>`
        : "";
      connectProgHtml = `
        <div class="ai-progress-wrap" data-acct-progress="${pid}">
          ${devHtml}
          <div class="ai-progress-row">
            <span data-acct-stage="${pid}">${escapeHtml(st.connectStage || `Connecting to ${meta.name}...`)}</span>
            <span data-acct-pct="${pid}" class="ai-progress-pct">${(!isIndet && pct > 0) ? `${pct}%` : ""}</span>
          </div>
          <div class="progress-track progress-track-sm">
            <div data-acct-fill="${pid}" class="progress-fill${isIndet ? " indeterminate" : ""}" style="${isIndet ? "" : `width:${pct}%;`}"></div>
          </div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <div data-acct-detail="${pid}" class="ai-progress-hint">${escapeHtml(st.connectDetail || "First-time load/connecting can take a while.")}</div>
            <button type="button" class="btn btn-sm btn-ghost" data-acct-cancel="${pid}">Cancel</button>
          </div>
        </div>`;
    }

    cards.push(`
      <div class="account-card" data-acct-card="${pid}">
        <div class="account-row">
          <div class="account-id">
            <span class="llm-ico">${getLlmLogoSvg(pid, 18)}</span>
            <div style="min-width:0;">
              <div class="account-title-row">
                <span class="account-title">${escapeHtml(meta.fullName)}</span>
                <span class="account-pill ${badgeClass}">${escapeHtml(badgeLabel)}</span>
                ${activePill}
              </div>
              <div class="account-meta">${detailParts.join(' <span class="account-dot">&middot;</span> ')}</div>
            </div>
          </div>
          <div class="account-actions">${actions.join("")}</div>
        </div>
        ${connectProgHtml}
        <div class="${msgCls}" data-acct-msg="${pid}">${msgTxt}</div>
      </div>
    `);
  }

  // Google Drive Cloud Storage Card
  const gdConnected = !!(gdSt && gdSt.connected);
  const gdBadgeClass = gdConnected ? "ok" : "";
  const gdBadgeLabel = gdConnected ? "Connected" : "Not connected";
  const gdDetailParts = [];
  if (gdConnected) {
    if (gdSt.email) gdDetailParts.push(`<strong>${escapeHtml(gdSt.email)}</strong>`);
    gdDetailParts.push("Google Drive cloud sync");
  } else if (gdSt && gdSt.mirrorDir) {
    gdDetailParts.push(`Local folder mirror: ${escapeHtml(gdSt.mirrorDir)}`);
  } else {
    gdDetailParts.push("Back up and sync LaTeX projects to Google Drive");
  }
  const gdActions = gdConnected
    ? [
        `<button type="button" class="btn btn-sm" data-acct-test="gdrive">Test</button>`,
        `<button type="button" class="btn btn-sm" data-acct-gdrive-open="1">Sync Settings</button>`,
        `<button type="button" class="btn btn-sm" data-acct-gdrive-signout="1">Sign Out</button>`,
      ]
    : [
        `<button type="button" class="btn btn-sm btn-primary" data-acct-gdrive-signin="1">Sign in with Google</button>`,
      ];
  const gdPrev = accountTestResults.gdrive;
  cards.push(`
    <div class="account-card" data-acct-card="gdrive">
      <div class="account-row">
        <div class="account-id">
          <span class="llm-ico">${GDRIVE_LOGO_SVG}</span>
          <div style="min-width:0;">
            <div class="account-title-row">
              <span class="account-title">Google Drive</span>
              <span class="account-pill ${gdBadgeClass}">${escapeHtml(gdBadgeLabel)}</span>
            </div>
            <div class="account-meta">${gdDetailParts.join(' <span class="account-dot">&middot;</span> ')}</div>
          </div>
        </div>
        <div class="account-actions">${gdActions.join("")}</div>
      </div>
      <div class="${gdPrev ? `account-test-msg visible ${gdPrev.kind}` : "account-test-msg"}" data-acct-msg="gdrive">${gdPrev ? escapeHtml(gdPrev.text) : ""}</div>
    </div>
  `);

  // Local Ollama (only shown if locally running)
  const ollamaSt = aiCfg && aiCfg.providers && aiCfg.providers.ollama;
  if (ollamaSt && ollamaSt.running) {
    const olPrev = accountTestResults.ollama;
    cards.push(`
      <div class="account-card" data-acct-card="ollama">
        <div class="account-row">
          <div class="account-id">
            <span class="llm-ico">${getLlmLogoSvg("ollama", 18)}</span>
            <div>
              <div class="account-title">Local Ollama</div>
              <div style="margin-top:3px;"><span class="account-pill ok">Running (${(ollamaSt.models || []).length} models)</span></div>
            </div>
          </div>
          <div class="account-actions">
            <button type="button" class="btn btn-sm" data-acct-test="ollama">Test</button>
          </div>
        </div>
        <div class="${olPrev ? `account-test-msg visible ${olPrev.kind}` : "account-test-msg"}" data-acct-msg="ollama">${olPrev ? escapeHtml(olPrev.text) : ""}</div>
      </div>
    `);
  }

  listEl.innerHTML = cards.join("");

  // Bind card actions
  listEl.querySelectorAll("[data-acct-signin]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.acctSignin;
      setAccountTestFeedback(pid, null, "");
      await startAccountSignIn(pid);
      loadAccountsUI();
    });
  });
  listEl.querySelectorAll("[data-acct-code-submit]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.acctCodeSubmit;
      const inp = listEl.querySelector(`[data-acct-code-input="${pid}"]`);
      if (inp) await submitAccountSignInCode(pid, inp.value);
    });
  });
  listEl.querySelectorAll("[data-acct-code-input]").forEach((inp) => {
    inp.addEventListener("keydown", async (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        await submitAccountSignInCode(inp.dataset.acctCodeInput, inp.value);
      }
    });
  });
  listEl.querySelectorAll("[data-acct-cancel]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await cancelAccountSignIn(btn.dataset.acctCancel);
      loadAccountsUI();
    });
  });
  listEl.querySelectorAll("[data-acct-test]").forEach((btn) => {
    btn.addEventListener("click", () => testSingleAccount(btn.dataset.acctTest, btn));
  });
  listEl.querySelectorAll("[data-acct-signout]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.acctSignout;
      const res = await api("/api/ai/disconnect", { method: "POST", body: JSON.stringify({ provider: pid }) });
      if (res.config) applyAiConfigUI(res.config);
      setAccountTestFeedback(pid, null, "");
      showToast(`Signed out of ${(PROVIDER_META[pid] && PROVIDER_META[pid].name) || pid}`);
      loadAccountsUI();
    });
  });
  listEl.querySelectorAll("[data-acct-clearkey]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.acctClearkey;
      const res = await api("/api/ai/disconnect", {
        method: "POST",
        body: JSON.stringify({ provider: pid, clearApiKey: true }),
      });
      if (res.config) applyAiConfigUI(res.config);
      setAccountTestFeedback(pid, null, "");
      showToast(`Removed saved API key for ${(PROVIDER_META[pid] && PROVIDER_META[pid].name) || pid}`);
      loadAccountsUI();
    });
  });
  listEl.querySelectorAll("[data-acct-gdrive-signin], [data-acct-gdrive-open]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      el.settingsModal.classList.remove("visible");
      await openStorageModal();
      const gTab = document.querySelector('[data-sttab="gdrive"]');
      if (gTab) gTab.click();
    });
  });
  listEl.querySelectorAll("[data-acct-gdrive-signout]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api("/api/gdrive/config", { method: "POST", body: JSON.stringify({ disconnect: true }) });
      setAccountTestFeedback("gdrive", null, "");
      showToast("Signed out of Google Drive");
      loadAccountsUI();
    });
  });
}

export function refreshAccountsIfVisible(progressMsg = null) {
  if (!el.settingsModal.classList.contains("visible") || $("settab-accounts").style.display === "none") return;
  if (progressMsg && progressMsg.running && progressMsg.provider) {
    const pid = progressMsg.provider;
    // Never blow away an active code input while the user is typing; update link/error in-place
    if (progressMsg.awaitingCode && document.querySelector(`[data-acct-codebox="${pid}"]`)) {
      const linkEl = document.querySelector(`[data-acct-auth-link="${pid}"]`);
      if (linkEl && progressMsg.authUrl && isSafeHttpUrl(progressMsg.authUrl)) {
        linkEl.href = progressMsg.authUrl;
        linkEl.style.display = "inline";
      }
      const errEl = document.querySelector(`[data-acct-code-err="${pid}"]`);
      if (errEl) {
        errEl.textContent = progressMsg.error || "";
        errEl.style.display = progressMsg.error ? "block" : "none";
      }
      if (progressMsg.error) {
        const inp = document.querySelector(`[data-acct-code-input="${pid}"]`);
        if (inp) { inp.value = ""; inp.focus(); }
      }
      return;
    }
    if (!progressMsg.awaitingCode && !progressMsg.deviceCode) {
      const fill = document.querySelector(`[data-acct-fill="${pid}"]`);
      if (fill) {
        const pct = Math.max(0, Math.min(100, Number(progressMsg.percent || 0)));
        const isIndet = !!progressMsg.indeterminate || (!progressMsg.downloading && pct <= 10);
        fill.classList.toggle("indeterminate", isIndet);
        fill.style.width = isIndet ? "" : `${pct}%`;
        const stEl = document.querySelector(`[data-acct-stage="${pid}"]`);
        if (stEl && progressMsg.stage) stEl.textContent = progressMsg.stage;
        const pctEl = document.querySelector(`[data-acct-pct="${pid}"]`);
        if (pctEl) pctEl.textContent = (!isIndet && pct > 0) ? `${pct}%` : "";
        const detEl = document.querySelector(`[data-acct-detail="${pid}"]`);
        if (detEl) detEl.textContent = progressMsg.detail || "First-time load/connecting can take a while.";
        return;
      }
    }
  }
  loadAccountsUI();
}

export async function checkForUpdates(force = false) {
  try {
    const info = await api(`/api/updates/check${force ? "?force=1" : ""}`);
    state.updateInfo = info;
    if (info.updateAvailable) {
      el.updatePill.textContent = `Update v${info.latestVersion}`;
      el.updatePill.classList.add("visible");
      if ($("settings-update-desc")) {
        $("settings-update-desc").textContent = `Version v${info.latestVersion} is available (you are on v${info.currentVersion}).`;
      }
      if ($("settings-release-notes") && info.releaseNotes) {
        $("settings-release-notes").textContent = info.releaseNotes;
        $("settings-release-notes").style.display = "block";
      }
      if ($("install-update-btn")) {
        $("install-update-btn").style.display = info.downloadUrl && isSafeHttpUrl(info.downloadUrl) ? "inline-flex" : "none";
      }
    } else {
      el.updatePill.classList.remove("visible");
      if (force && $("settings-update-desc")) {
        $("settings-update-desc").textContent = info.checkError
          ? `Could not check releases right now (${info.checkError}).`
          : `You're up to date on HonTex v${info.currentVersion} (checked ${info.checkedAt}).`;
      }
    }
    return info;
  } catch (_) {
    return null;
  }
}

export async function loadCrashReportsUI() {
  const box = $("crash-reports-list");
  if (!box) return;
  try {
    const data = await api("/api/reports");
    const reps = data.reports || [];
    if (!reps.length) {
      box.innerHTML = `<div style="font-size:12px;color:var(--text-dim);padding:6px 2px;">No crashes or install failures recorded. Everything is running smoothly.</div>`;
      return;
    }
    box.innerHTML = reps.map((r) => {
      const safeHref = isSafeHttpUrl(r.issueUrl) ? r.issueUrl : "#";
      return `
        <div class="report-item">
          <div style="min-width:0;">
            <div style="font-size:12.5px;font-weight:600;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(r.title || r.kind)}</div>
            <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(r.kind)} &middot; v${escapeHtml(r.version)} &middot; ${escapeHtml(r.timestamp)}</div>
          </div>
          <a class="btn btn-sm" href="${escapeHtml(safeHref)}" target="_blank" rel="noopener" style="text-decoration:none;flex-shrink:0;">Send to GitHub &#8599;</a>
        </div>
      `;
    }).join("");
  } catch (_) {}
}

export function openSettingsModal(tab = "accounts") {
  el.settingsModal.classList.add("visible");
  document.querySelectorAll("[data-settab]").forEach((b) => b.classList.toggle("active", b.dataset.settab === tab));
  $("settab-accounts").style.display = tab === "accounts" ? "flex" : "none";
  $("settab-appearance").style.display = tab === "appearance" ? "flex" : "none";
  $("settab-updates").style.display = tab === "updates" ? "flex" : "none";
  $("settab-diagnostics").style.display = tab === "diagnostics" ? "flex" : "none";
  updateSettingsTexUI();
  if (tab === "accounts") loadAccountsUI();
  if (tab === "diagnostics") loadCrashReportsUI();
}

export function handleTexInstallProgress(st) {
  if ($("tex-setup-bar")) $("tex-setup-bar").style.width = `${Math.max(0, Math.min(100, Number(st.percent) || 0))}%`;
  if ($("tex-setup-stage")) $("tex-setup-stage").textContent = st.stage || "";
  const errBox = $("tex-setup-error");
  const repBtn = $("tex-setup-report-btn");
  const startBtn = $("tex-setup-start");

  if (st.error) {
    if (errBox) { errBox.textContent = st.error; errBox.classList.add("visible"); }
    if (repBtn && st.report && isSafeHttpUrl(st.report.issueUrl)) {
      repBtn.href = st.report.issueUrl;
      repBtn.style.display = "inline-flex";
    }
    if (startBtn) { startBtn.disabled = false; startBtn.textContent = "Retry Install"; }
  } else if (st.done) {
    if (errBox) errBox.classList.remove("visible");
    if (repBtn) repBtn.style.display = "none";
    if (startBtn) { startBtn.disabled = false; startBtn.textContent = "Done"; }
    showToast("LaTeX engine installed! Compiling your document...", 3500);
    api("/api/env").then((env) => {
      state.env = env;
      updateSettingsTexUI();
      el.texSetupModal.classList.remove("visible");
      compileProject(false);
    }).catch(() => {});
  }
}

export function bindSettingsAndCrashEvents() {
  $("theme-btn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    setTheme(cur === "light" ? "dark" : "light");
  });
  const acctBtn = $("accounts-btn");
  if (acctBtn) acctBtn.addEventListener("click", () => openSettingsModal("accounts"));
  const aiManageBtn = $("ai-manage-accounts-btn");
  if (aiManageBtn) {
    aiManageBtn.addEventListener("click", () => {
      el.aiSettingsPanel.classList.remove("visible");
      openSettingsModal("accounts");
    });
  }
  $("settings-btn").addEventListener("click", () => openSettingsModal("accounts"));
  const brandVerBtn = $("brand-version-tag");
  if (brandVerBtn) brandVerBtn.addEventListener("click", () => openSettingsModal("updates"));
  el.updatePill.addEventListener("click", () => openSettingsModal("updates"));
  $("settings-modal-close").addEventListener("click", () => el.settingsModal.classList.remove("visible"));
  $("settings-modal-done").addEventListener("click", () => el.settingsModal.classList.remove("visible"));

  const testAllBtn = $("test-all-accounts-btn");
  if (testAllBtn) {
    testAllBtn.addEventListener("click", async () => {
      const btns = Array.from(document.querySelectorAll("#accounts-list [data-acct-test]"));
      if (!btns.length) { showToast("No connected accounts to test yet"); return; }
      testAllBtn.disabled = true;
      testAllBtn.textContent = "Testing...";
      await Promise.all(btns.map((b) => testSingleAccount(b.dataset.acctTest, b)));
      testAllBtn.disabled = false;
      testAllBtn.textContent = "Test All Connected";
    });
  }

  document.querySelectorAll("[data-settab]").forEach((btn) => {
    btn.addEventListener("click", () => openSettingsModal(btn.dataset.settab));
  });
  document.querySelectorAll("[data-pick-theme]").forEach((btn) => {
    btn.addEventListener("click", () => {
      setTheme(btn.dataset.pickTheme);
      showToast(`Theme: ${btn.textContent.trim()}`);
    });
  });
  document.querySelectorAll("[data-pick-accent]").forEach((btn) => {
    btn.addEventListener("click", () => {
      setAccent(btn.dataset.pickAccent);
      showToast(`Accent: ${btn.textContent.trim()}`);
    });
  });

  $("check-updates-btn").addEventListener("click", async () => {
    const btn = $("check-updates-btn");
    btn.disabled = true;
    btn.textContent = "Checking...";
    const info = await checkForUpdates(true);
    btn.disabled = false;
    btn.textContent = "Check for Updates";
    if (info && info.updateAvailable) showToast(`HonTex v${info.latestVersion} is ready to install!`);
    else showToast("You are on the latest version");
  });

  $("install-update-btn").addEventListener("click", async () => {
    const btn = $("install-update-btn");
    btn.disabled = true;
    btn.textContent = "Downloading & Verifying...";
    try {
      const info = state.updateInfo || {};
      await api("/api/updates/apply", {
        method: "POST",
        body: JSON.stringify({ downloadUrl: info.downloadUrl || "", sha256: info.sha256 || "" }),
      });
      showToast("Update installed! Restarting HonTex...", 4500);
      setTimeout(() => window.location.reload(), 2400);
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Install & Restart";
      showToast("Update failed: " + err.message, 5000);
    }
  });

  $("settings-install-tex-btn").addEventListener("click", () => {
    el.settingsModal.classList.remove("visible");
    el.texSetupModal.classList.add("visible");
  });
  $("tex-setup-close").addEventListener("click", () => el.texSetupModal.classList.remove("visible"));
  $("tex-setup-later").addEventListener("click", () => el.texSetupModal.classList.remove("visible"));
  $("tex-setup-start").addEventListener("click", async () => {
    const btn = $("tex-setup-start");
    btn.disabled = true;
    btn.textContent = "Installing...";
    $("tex-setup-error").classList.remove("visible");
    $("tex-setup-report-btn").style.display = "none";
    try {
      await api("/api/setup/install-tex", { method: "POST", body: "{}" });
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Retry Install";
      $("tex-setup-error").textContent = err.message;
      $("tex-setup-error").classList.add("visible");
    }
  });

  $("create-bug-report-btn").addEventListener("click", async () => {
    try {
      const desc = prompt("Briefly describe what happened (optional):", "") || "Manual diagnostic report";
      const r = await api("/api/reports/create", {
        method: "POST",
        body: JSON.stringify({
          kind: "bug-report",
          title: desc.slice(0, 90),
          detail: desc,
          context: { activeFile: state.currentFile || "", pdfMode: state.pdfMode },
        }),
      });
      loadCrashReportsUI();
      if (r.report && isSafeHttpUrl(r.report.issueUrl)) {
        window.open(r.report.issueUrl, "_blank", "noopener");
      }
    } catch (err) {
      showToast("Could not create report: " + err.message, 4000);
    }
  });

  window.addEventListener("error", (ev) => {
    api("/api/reports/create", {
      method: "POST",
      body: JSON.stringify({
        kind: "ui-crash",
        title: (ev.message || "UI runtime error").slice(0, 100),
        detail: `${ev.message || ""}\n${ev.filename || ""}:${ev.lineno || 0}:${ev.colno || 0}\n${(ev.error && ev.error.stack) || ""}`,
      }),
    }).catch(() => {});
  });
  window.addEventListener("unhandledrejection", (ev) => {
    const reason = ev.reason ? (ev.reason.stack || ev.reason.message || String(ev.reason)) : "Unhandled promise rejection";
    if (/AbortError|Failed to fetch/i.test(reason)) return;
    api("/api/reports/create", {
      method: "POST",
      body: JSON.stringify({ kind: "ui-crash", title: reason.slice(0, 100), detail: reason }),
    }).catch(() => {});
  });
}
