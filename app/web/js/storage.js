/**
 * Local Save Location, Folder Mirror, and Sleek PKCE Google Drive Sync UI.
 */

import { $, api, escapeHtml, isSafeHttpUrl, showToast, state } from "./state.js";
import { saveCurrentFile } from "./editor.js";

const DISK_ICO_SVG = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="12" x2="2" y2="12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><line x1="6" y1="16" x2="6.01" y2="16"/><line x1="10" y1="16" x2="10.01" y2="16"/></svg>`;
const GDRIVE_ICO_SVG = `<svg width="13" height="13" viewBox="0 0 87.3 78" aria-hidden="true"><path d="m6.6 66.85 3.85 6.65c.8 1.4 1.95 2.5 3.3 3.3l13.75-23.8h-27.5c0 1.55.4 3.1 1.2 4.5z" fill="#0066da"/><path d="m43.65 25-13.75-23.8c-1.35.8-2.5 1.9-3.3 3.3l-25.4 44a9.06 9.06 0 0 0 -1.2 4.5h27.5z" fill="#00ac47"/><path d="m73.55 76.8c1.35-.8 2.5-1.9 3.3-3.3l1.6-2.75 7.65-13.25c.8-1.4 1.2-2.95 1.2-4.5h-27.502l5.852 11.5z" fill="#ea4335"/><path d="m43.65 25 13.75-23.8c-1.35-.8-2.9-1.2-4.5-1.2h-18.5c-1.6 0-3.15.45-4.5 1.2z" fill="#00832d"/><path d="m59.8 53h-32.3l-13.75 23.8c1.35.8 2.9 1.2 4.5 1.2h50.8c1.6 0 3.15-.45 4.5-1.2z" fill="#2684fc"/><path d="m73.4 26.5-12.7-22c-.8-1.4-1.95-2.5-3.3-3.3l-13.75 23.8 16.15 28h27.45c0-1.55-.4-3.1-1.2-4.5z" fill="#ffba00"/></svg>`;

function isGoogleDriveSaved(p) {
  if (!p) return false;
  if (p.gdriveAutoSync) return true;
  const sp = String(p.syncPath || "").toLowerCase();
  return !!(p.autoSync && (sp.includes("google drive") || sp.includes("my drive")));
}

export function updateStorageBadge() {
  const p = state.project;
  if (!p) return;
  const folderName = (p.path || "").replace(/\\/g, "/").split("/").filter(Boolean).pop() || "Local";
  const isDrive = isGoogleDriveSaved(p);
  const hasMirror = !!(p.autoSync && p.syncPath);
  const icoEl = $("storage-pill-ico");
  if (icoEl) icoEl.innerHTML = isDrive ? GDRIVE_ICO_SVG : DISK_ICO_SVG;
  $("storage-pill-text").textContent = isDrive
    ? `${folderName} · Drive`
    : (hasMirror ? `${folderName} · Mirror` : folderName);
  $("storage-btn").title = isDrive ? "Synced to Google Drive" : "Saved locally on disk";
}

export function renderGdriveStatus(st) {
  state.gdriveStatus = st;
  if (st.clientId && $("gdrive-client-id")) $("gdrive-client-id").value = st.clientId;
  const devDetails = $("gdrive-dev-details");
  if (devDetails) devDetails.style.display = st.hasBuiltInClientId ? "none" : "block";

  if (st.connected) {
    $("gdrive-status-title").textContent = st.email ? `Signed in as ${st.email}` : "Connected to Google Drive";
    $("gdrive-signin-row").style.display = "none";
    $("gdrive-connected-actions").style.display = "flex";
    if (st.folderUrl && isSafeHttpUrl(st.folderUrl)) {
      $("gdrive-open-link").href = st.folderUrl;
      $("gdrive-open-link").style.display = "inline-flex";
    } else {
      $("gdrive-open-link").style.display = "none";
    }
  } else {
    $("gdrive-status-title").textContent = "Sync with Google Drive";
    $("gdrive-signin-row").style.display = "flex";
    $("gdrive-connected-actions").style.display = "none";
  }
}

export async function refreshStorageStatus() {
  try {
    const st = await api(`/api/storage/drives?projectId=${encodeURIComponent(state.projectId || "")}`);
    const drives = st.detectedDrives || [];
    const wrap = $("detected-drives-wrap");
    const chips = $("detected-drives-chips");
    if (drives.length) {
      wrap.style.display = "flex";
      chips.innerHTML = drives.map((d) =>
        `<button type="button" class="drive-chip" data-dpath="${escapeHtml(d.path)}">${escapeHtml(d.label)}</button>`
      ).join("");
      chips.querySelectorAll(".drive-chip").forEach((b) => {
        b.addEventListener("click", () => {
          const sep = b.dataset.dpath.includes("\\") ? "\\" : "/";
          const projSlug = ((state.project && state.project.name) || "Project").replace(/[^a-zA-Z0-9 _-]+/g, "").trim();
          $("mirror-path-input").value = `${b.dataset.dpath}${sep}HonTex${sep}${projSlug}`;
        });
      });
    } else {
      wrap.style.display = "none";
    }
    renderGdriveStatus(st);
  } catch (_) {}
}

function setStorageTab(tab) {
  const target = tab === "local" ? "local" : "gdrive";
  document.querySelectorAll("[data-sttab]").forEach((b) => b.classList.toggle("active", b.dataset.sttab === target));
  $("sttab-local").style.display = target === "local" ? "flex" : "none";
  $("sttab-gdrive").style.display = target === "gdrive" ? "flex" : "none";
}

export async function openStorageModal(tab = null) {
  $("storage-modal").classList.add("visible");
  $("storage-full-path").textContent = state.currentFullPath || (state.project && state.project.path) || "";
  $("mirror-path-input").value = (state.project && state.project.syncPath) || "";
  $("mirror-auto-toggle").checked = !!(state.project && state.project.autoSync);
  $("gdrive-auto-toggle").checked = !!(state.project && state.project.gdriveAutoSync);
  if (tab) setStorageTab(tab);
  await refreshStorageStatus();
}

export function bindStorageEvents() {
  $("storage-btn").addEventListener("click", () => openStorageModal(isGoogleDriveSaved(state.project) ? "gdrive" : "local"));
  $("sidebar-storage-btn").addEventListener("click", () => openStorageModal("local"));
  const gdriveTopBtn = $("gdrive-topbar-btn");
  if (gdriveTopBtn) gdriveTopBtn.addEventListener("click", () => openStorageModal("gdrive"));
  $("storage-modal-close").addEventListener("click", () => $("storage-modal").classList.remove("visible"));
  $("storage-modal-done").addEventListener("click", () => $("storage-modal").classList.remove("visible"));

  // Auto-refresh Google Drive sign-in state when the user returns from the browser OAuth tab
  window.addEventListener("focus", () => {
    if ($("storage-modal").classList.contains("visible")) {
      refreshStorageStatus();
    }
  });

  document.querySelectorAll("[data-sttab]").forEach((btn) => {
    btn.addEventListener("click", () => setStorageTab(btn.dataset.sttab));
  });

  $("open-explorer-btn").addEventListener("click", async () => {
    if (!state.projectId) return;
    try {
      await api(`/api/projects/${encodeURIComponent(state.projectId)}/open-folder`, {
        method: "POST",
        body: JSON.stringify({ file: state.currentFile || "" }),
      });
    } catch (err) {
      showToast("Could not open folder: " + err.message, 4000);
    }
  });

  $("copy-full-path-btn").addEventListener("click", async () => {
    const txt = state.currentFullPath || (state.project && state.project.path) || "";
    try {
      await navigator.clipboard.writeText(txt);
      showToast("Copied exact file path");
    } catch (_) {
      prompt("File path:", txt);
    }
  });

  $("mirror-now-btn").addEventListener("click", async () => {
    const dest = $("mirror-path-input").value.trim();
    if (!dest) { showToast("Enter a destination folder first"); return; }
    const btn = $("mirror-now-btn");
    btn.disabled = true;
    btn.textContent = "Mirroring...";
    try {
      if (state.dirty) await saveCurrentFile();
      const r = await api(`/api/projects/${encodeURIComponent(state.projectId)}/mirror`, {
        method: "POST",
        body: JSON.stringify({ syncPath: dest, autoSync: $("mirror-auto-toggle").checked }),
      });
      if (state.project) {
        state.project.syncPath = dest;
        state.project.autoSync = $("mirror-auto-toggle").checked;
        updateStorageBadge();
      }
      showToast(`Mirrored ${r.filesCopied} files to ${r.destination}`);
    } catch (err) {
      showToast("Mirror failed: " + err.message, 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = "Mirror Now";
    }
  });

  $("gdrive-save-btn").addEventListener("click", async () => {
    try {
      const st = await api("/api/gdrive/config", {
        method: "POST",
        body: JSON.stringify({ clientId: ($("gdrive-client-id").value || "").trim() }),
      });
      renderGdriveStatus(st);
      showToast("Saved Google Client ID — click Sign in with Google above");
    } catch (err) {
      showToast("Error: " + err.message, 4000);
    }
  });

  $("gdrive-oauth-btn").addEventListener("click", async () => {
    try {
      const cid = ($("gdrive-client-id") && $("gdrive-client-id").value || "").trim();
      if (cid) {
        await api("/api/gdrive/config", { method: "POST", body: JSON.stringify({ clientId: cid }) });
      }
      const r = await api("/api/gdrive/auth-url");
      if (!r.url || !isSafeHttpUrl(r.url)) throw new Error("Invalid OAuth URL returned");
      window.open(r.url, "_blank", "noopener");
      showToast("Finish signing in with Google in your browser, then return here");
    } catch (err) {
      const devDetails = $("gdrive-dev-details");
      if (devDetails) devDetails.open = true;
      showToast(err.message, 4500);
    }
  });

  $("gdrive-upload-btn").addEventListener("click", async () => {
    const btn = $("gdrive-upload-btn");
    btn.disabled = true;
    btn.textContent = "Syncing...";
    try {
      if (state.dirty) await saveCurrentFile();
      const r = await api(`/api/projects/${encodeURIComponent(state.projectId)}/gdrive/upload`, {
        method: "POST",
        body: JSON.stringify({ gdriveAutoSync: $("gdrive-auto-toggle").checked }),
      });
      if (state.project) {
        state.project.gdriveAutoSync = $("gdrive-auto-toggle").checked;
        updateStorageBadge();
      }
      if (r.folderUrl && isSafeHttpUrl(r.folderUrl)) {
        $("gdrive-open-link").href = r.folderUrl;
        $("gdrive-open-link").style.display = "inline-flex";
      }
      showToast(`Synced ${r.filesUploaded} files to Google Drive!`);
    } catch (err) {
      showToast("Google Drive sync failed: " + err.message, 4500);
    } finally {
      btn.disabled = false;
      btn.textContent = "Sync Now";
    }
  });

  $("gdrive-disconnect-btn").addEventListener("click", async () => {
    const st = await api("/api/gdrive/config", { method: "POST", body: JSON.stringify({ disconnect: true }) });
    renderGdriveStatus(st);
    showToast("Signed out of Google Drive");
  });
}
