/**
 * Local Save Location, Folder Mirror, and Sleek PKCE Google Drive Sync UI.
 */

import { $, api, escapeHtml, isSafeHttpUrl, showToast, state } from "./state.js";
import { saveCurrentFile } from "./editor.js";

export function updateStorageBadge() {
  const p = state.project;
  if (!p) return;
  const folderName = (p.path || "").replace(/\\/g, "/").split("/").filter(Boolean).pop() || "Local";
  const hasDrive = p.gdriveAutoSync || (p.autoSync && p.syncPath);
  $("storage-pill-text").textContent = hasDrive ? `Local (${folderName}) + Sync` : `Local · ${folderName}`;
  $("storage-btn").title = `Saved locally at ${p.path} — click to open folder or sync to Google Drive`;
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

export async function openStorageModal() {
  $("storage-modal").classList.add("visible");
  $("storage-full-path").textContent = state.currentFullPath || (state.project && state.project.path) || "";
  $("mirror-path-input").value = (state.project && state.project.syncPath) || "";
  $("mirror-auto-toggle").checked = !!(state.project && state.project.autoSync);
  $("gdrive-auto-toggle").checked = !!(state.project && state.project.gdriveAutoSync);
  await refreshStorageStatus();
}

export function bindStorageEvents() {
  $("storage-btn").addEventListener("click", openStorageModal);
  $("sidebar-storage-btn").addEventListener("click", openStorageModal);
  $("storage-modal-close").addEventListener("click", () => $("storage-modal").classList.remove("visible"));
  $("storage-modal-done").addEventListener("click", () => $("storage-modal").classList.remove("visible"));

  // Auto-refresh Google Drive sign-in state when the user returns from the browser OAuth tab
  window.addEventListener("focus", () => {
    if ($("storage-modal").classList.contains("visible")) {
      refreshStorageStatus();
    }
  });

  document.querySelectorAll("[data-sttab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-sttab]").forEach((b) => b.classList.toggle("active", b === btn));
      $("sttab-local").style.display = btn.dataset.sttab === "local" ? "flex" : "none";
      $("sttab-gdrive").style.display = btn.dataset.sttab === "gdrive" ? "flex" : "none";
    });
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
