"""Core HonTexApp coordinator: projects, files, snapshots, live disk watcher, and service facade."""

import base64
import difflib
import io
import json
import mimetypes
import os
import queue
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from . import ai as ai_mod
from . import gdrive as gdrive_mod
from . import tex as tex_mod
from .config import (
    IGNORED_DIRS,
    LATEX_SOURCE_EXTS,
    MAX_UPDATE_ZIP_BYTES,
    MAX_UPLOAD_DECODED_BYTES,
    SNAP_DIR_NAME,
    TEMPLATES,
    get_data_paths,
)
from .maintenance import MaintenanceService
from .security import is_text_file, safe_extract_zip, safe_resolve, sha256_bytes, slugify, validate_tex_engine, validate_tex_main_file


class HonTexApp:
    """Thread-safe application state coordinator (supports isolated data_dir for testing)."""

    def __init__(self, data_dir=None, start_watcher=True):
        self.lock = threading.RLock()
        self.paths = get_data_paths(data_dir)
        self.tools, self.tex_bin_dirs = tex_mod.detect_toolchain(extra_roots=(self.paths["data_dir"],))

        self.projects = {}
        self.active_project_id = None
        self.active_file = None
        self.update_prefs = {"autoUpdate": False, "dontBother": False}
        self.build_states = {}
        self.synctex_cache = {}
        self.file_snapshots_mem = {}
        self.known_ui_hashes = {}
        self.tree_fingerprints = {}
        self.ai_activity = []
        self.sse_clients = []
        self.sse_lock = threading.Lock()
        self.compile_locks = {}
        self.server_ref = None
        self._stop_watcher = threading.Event()
        self._live_gemini_models = None
        self._live_gemini_models_probed = False
        self._ai_connect_states = {}
        self._ai_auth_sessions = {}

        self.gdrive = gdrive_mod.GoogleDriveConnector(self.paths["gdrive_config"])
        self.maintenance = MaintenanceService(
            paths=self.paths,
            get_tools_fn=lambda: self.tools,
            refresh_tools_fn=self.refresh_toolchain,
            broadcast_fn=self.broadcast_sse,
            get_server_fn=lambda: self.server_ref,
        )

        self._load_config()
        self._ai_context_cache = {}
        self._session_mgr = ai_mod.WarmSessionManager()
        self._live_claude_models = []
        self._live_openai_models = []
        self._init_file_baselines()
        if start_watcher:
            self._start_watcher()

    def close(self):
        self._stop_watcher.set()
        for sess in list(self._ai_auth_sessions.values()):
            try:
                sess.cancel()
            except Exception:
                pass
        self._ai_auth_sessions.clear()
        try:
            self._session_mgr.close()
        except Exception:
            pass

    def refresh_toolchain(self):
        self.tools, self.tex_bin_dirs = tex_mod.detect_toolchain(extra_roots=(self.paths["data_dir"],))
        return self.tools, self.tex_bin_dirs

    # --- Config & Co-Editing State ---

    def _load_config(self):
        self.paths["projects"].mkdir(parents=True, exist_ok=True)
        cfg_path = self.paths["config"]
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                for p in data.get("projects", []):
                    if Path(p["path"]).is_dir():
                        self.projects[p["id"]] = p
                self.active_project_id = data.get("activeProjectId")
                up = data.get("updatePrefs")
                if isinstance(up, dict):
                    self.update_prefs = {
                        "autoUpdate": bool(up.get("autoUpdate", False)),
                        "dontBother": bool(up.get("dontBother", False)),
                    }
            except Exception:
                pass
        if not self.projects:
            self.create_project_from_template("Starter Document", "starter")
        if self.active_project_id not in self.projects and self.projects:
            self.active_project_id = next(iter(self.projects))
            self._save_config()

    def _save_config(self):
        payload = {
            "activeProjectId": self.active_project_id,
            "projects": list(self.projects.values()),
            "updatePrefs": dict(self.update_prefs),
        }
        self.paths["config"].write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._write_agent_state()

    def get_update_prefs(self):
        with self.lock:
            return {
                "autoUpdate": bool(self.update_prefs.get("autoUpdate", False)),
                "dontBother": bool(self.update_prefs.get("dontBother", False)),
            }

    def save_update_prefs(self, updates):
        if not isinstance(updates, dict):
            raise ValueError("Invalid update preferences payload")
        with self.lock:
            if "autoUpdate" in updates:
                self.update_prefs["autoUpdate"] = bool(updates["autoUpdate"])
                if self.update_prefs["autoUpdate"]:
                    self.update_prefs["dontBother"] = False
            if "dontBother" in updates:
                self.update_prefs["dontBother"] = bool(updates["dontBother"])
                if self.update_prefs["dontBother"]:
                    self.update_prefs["autoUpdate"] = False
            self._save_config()
            return dict(self.update_prefs)

    def _write_agent_state(self):
        proj = self.projects.get(self.active_project_id) if self.active_project_id else None
        bs = self.build_states.get(self.active_project_id, {}) if self.active_project_id else {}
        state = {
            "activeProjectId": self.active_project_id,
            "activeProjectName": proj["name"] if proj else None,
            "activeProjectPath": proj["path"] if proj else None,
            "mainFile": proj["mainFile"] if proj else None,
            "activeFile": self.active_file or (proj["mainFile"] if proj else None),
            "lastCompile": {
                "success": bs.get("success"),
                "buildId": bs.get("buildId"),
                "pageCount": bs.get("pageCount"),
                "durationMs": bs.get("durationMs"),
                "errorCount": len(bs.get("errors", [])),
                "warningCount": len(bs.get("warnings", [])),
                "errors": bs.get("errors", [])[:10],
                "timestamp": bs.get("timestamp"),
            } if bs else None,
        }
        try:
            self.paths["state"].write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _get_compile_lock(self, project_id):
        with self.lock:
            if project_id not in self.compile_locks:
                self.compile_locks[project_id] = threading.Lock()
            return self.compile_locks[project_id]

    def broadcast_sse(self, event_dict):
        payload = "data: " + json.dumps(event_dict) + "\n\n"
        with self.sse_lock:
            dead = []
            for q in self.sse_clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.sse_clients.remove(q)

    # --- Live Disk Watcher ---

    def _scan_project_files(self, project_root):
        results = {}
        if not project_root.is_dir():
            return results
        for root, dirs, files in os.walk(str(project_root)):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".hontex"))
            root_p = Path(root)
            for fname in sorted(files):
                if fname.startswith(".hontex"):
                    continue
                fp = root_p / fname
                rel = fp.relative_to(project_root).as_posix()
                try:
                    st = fp.stat()
                    results[rel] = (st.st_mtime_ns, st.st_size, fp)
                except OSError:
                    pass
        return results

    def _init_file_baselines(self):
        with self.lock:
            for pid, proj in self.projects.items():
                root = Path(proj["path"])
                scanned = self._scan_project_files(root)
                self.tree_fingerprints[pid] = tuple(sorted(scanned.keys()))
                for rel, (mtime_ns, size, fp) in scanned.items():
                    if fp.suffix.lower() in LATEX_SOURCE_EXTS and size < 2_000_000:
                        try:
                            raw = fp.read_bytes()
                            h = sha256_bytes(raw)
                            txt = raw.decode("utf-8", errors="replace") if size < 500_000 else None
                            self.file_snapshots_mem[(pid, rel)] = (mtime_ns, size, h, txt)
                        except OSError:
                            pass

    def _start_watcher(self):
        threading.Thread(target=self._watch_loop, daemon=True).start()

    def _watch_loop(self):
        while not self._stop_watcher.wait(0.35):
            try:
                with self.lock:
                    watch_ids = list(self.projects.keys())
                for pid in watch_ids:
                    proj = self.projects.get(pid)
                    if not proj:
                        continue
                    root = Path(proj["path"])
                    if not root.is_dir():
                        continue
                    scanned = self._scan_project_files(root)
                    new_tree = tuple(sorted(scanned.keys()))
                    old_tree = self.tree_fingerprints.get(pid)
                    if old_tree is not None and new_tree != old_tree:
                        self.tree_fingerprints[pid] = new_tree
                        self.broadcast_sse({"type": "tree-changed", "projectId": pid})

                    for rel, (mtime_ns, size, fp) in scanned.items():
                        if fp.suffix.lower() not in LATEX_SOURCE_EXTS or size > 2_000_000:
                            continue
                        key = (pid, rel)
                        prev = self.file_snapshots_mem.get(key)
                        if prev and prev[0] == mtime_ns and prev[1] == size:
                            continue
                        try:
                            raw = fp.read_bytes()
                        except OSError:
                            continue
                        new_hash = sha256_bytes(raw)
                        old_hash = prev[2] if prev else None
                        old_txt = prev[3] if (prev and len(prev) > 3) else None
                        new_txt = raw.decode("utf-8", errors="replace") if size < 500_000 else None
                        self.file_snapshots_mem[key] = (mtime_ns, size, new_hash, new_txt)
                        if old_hash is None or new_hash == old_hash or self.known_ui_hashes.get(key) == new_hash:
                            continue

                        snap_id = None
                        lines_changed = 0
                        if old_txt is not None:
                            try:
                                snap_dir = self._snap_dir(pid)
                                snap_id = "{}-ext".format(time.strftime("%Y%m%d-%H%M%S"))
                                rec = {
                                    "id": snap_id,
                                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                                    "label": "Before AI / external edit ({})".format(rel),
                                    "source": "auto-external",
                                    "files": {rel: old_txt},
                                }
                                (snap_dir / (snap_id + ".json")).write_text(json.dumps(rec), encoding="utf-8")
                                old_l, new_l = old_txt.splitlines(), (new_txt or "").splitlines()
                                lines_changed = sum(1 for a, b in zip(old_l, new_l) if a != b) + abs(len(old_l) - len(new_l))
                            except Exception:
                                pass

                        content = new_txt if new_txt is not None else raw.decode("utf-8", errors="replace")
                        event_rec = {
                            "timestamp": time.strftime("%H:%M:%S"),
                            "projectId": pid,
                            "path": rel,
                            "snapshotId": snap_id,
                            "linesChanged": lines_changed,
                            "source": "Antigravity / Disk",
                        }
                        self.ai_activity.insert(0, event_rec)
                        self.ai_activity = self.ai_activity[:25]
                        self.broadcast_sse({
                            "type": "external-file-changed",
                            "projectId": pid,
                            "path": rel,
                            "hash": new_hash,
                            "content": content,
                            "snapshotId": snap_id,
                            "linesChanged": lines_changed,
                            "timestamp": event_rec["timestamp"],
                        })
            except Exception:
                pass

    # --- Project CRUD & File IO ---

    def list_projects(self):
        with self.lock:
            out = []
            for pid, p in self.projects.items():
                item = dict(p)
                bs = self.build_states.get(pid)
                item["lastBuild"] = {
                    "success": bs["success"],
                    "pageCount": bs["pageCount"],
                    "durationMs": bs["durationMs"],
                    "buildId": bs["buildId"],
                } if bs else None
                out.append(item)
            return out

    def create_project_from_template(self, name, template_id):
        tpl = TEMPLATES.get(template_id, TEMPLATES["blank"])
        base_slug = slugify(name)
        pid, idx = base_slug, 2
        while pid in self.projects or (self.paths["projects"] / pid).exists():
            pid = "{}-{}".format(base_slug, idx)
            idx += 1
        proj_dir = self.paths["projects"] / pid
        proj_dir.mkdir(parents=True, exist_ok=True)
        for rel, content in tpl["files"].items():
            fp = safe_resolve(proj_dir, rel)
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        proj = {
            "id": pid,
            "name": (name or "").strip() or pid,
            "path": str(proj_dir.resolve()),
            "mainFile": tpl["mainFile"],
            "engine": "pdflatex",
            "autoCompile": False,
        }
        with self.lock:
            self.projects[pid] = proj
            self.active_project_id = pid
            self._save_config()
            self._init_file_baselines()
        return proj

    def add_existing_project(self, name, folder_path):
        p = Path(folder_path).expanduser().resolve()
        if not p.is_dir():
            raise ValueError("Folder does not exist: {}".format(folder_path))
        for existing in self.projects.values():
            if Path(existing["path"]).resolve() == p:
                self.active_project_id = existing["id"]
                self._save_config()
                return existing
        tex_files = sorted(p.glob("*.tex"))
        main_file = tex_files[0].name if tex_files else "main.tex"
        for tf in tex_files:
            if tf.name.lower() in ("main.tex", "cv.tex", "paper.tex", "thesis.tex"):
                main_file = tf.name
                break
        base_slug = slugify(name or p.name)
        pid, idx = base_slug, 2
        while pid in self.projects:
            pid = "{}-{}".format(base_slug, idx)
            idx += 1
        proj = {
            "id": pid,
            "name": (name or p.name).strip(),
            "path": str(p),
            "mainFile": main_file,
            "engine": "pdflatex",
            "autoCompile": False,
        }
        with self.lock:
            self.projects[pid] = proj
            self.active_project_id = pid
            self._save_config()
            self._init_file_baselines()
        return proj

    def import_project_from_zip(self, name, zip_bytes, filename="project.zip"):
        if not zip_bytes:
            raise ValueError("Empty zip archive")
        if len(zip_bytes) > MAX_UPLOAD_DECODED_BYTES:
            raise ValueError("Zip archive exceeds maximum allowed size (25 MB)")

        raw_name = (name or "").strip()
        if not raw_name:
            raw_name = Path(filename or "Imported Project").stem.strip() or "Imported Project"

        base_slug = slugify(raw_name)
        with self.lock:
            pid, idx = base_slug, 2
            while pid in self.projects or (self.paths["projects"] / pid).exists():
                pid = "{}-{}".format(base_slug, idx)
                idx += 1

        proj_dir = self.paths["projects"] / pid
        stage_dir = Path(tempfile.mkdtemp(prefix="hontex_zip_import_"))
        try:
            try:
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    safe_extract_zip(zf, stage_dir, max_bytes=MAX_UPDATE_ZIP_BYTES)
            except zipfile.BadZipFile:
                raise ValueError("Selected file is not a valid .zip archive")

            macosx = stage_dir / "__MACOSX"
            if macosx.exists():
                shutil.rmtree(str(macosx), ignore_errors=True)

            # Unwrap a single top-level wrapper folder (common in Overleaf/GitHub exports)
            entries = [e for e in stage_dir.iterdir() if e.name not in (".DS_Store", "Thumbs.db")]
            src_root = entries[0] if (len(entries) == 1 and entries[0].is_dir()) else stage_dir

            proj_dir.mkdir(parents=True, exist_ok=True)
            file_count = 0
            for item in src_root.iterdir():
                if item.name in IGNORED_DIRS or item.name in (".DS_Store", "Thumbs.db", "__MACOSX"):
                    continue
                dst = proj_dir / item.name
                if item.is_dir():
                    shutil.copytree(str(item), str(dst), dirs_exist_ok=True)
                else:
                    shutil.copy2(str(item), str(dst))
            for _ in proj_dir.rglob("*"):
                if _.is_file():
                    file_count += 1

            if file_count == 0:
                shutil.rmtree(str(proj_dir), ignore_errors=True)
                raise ValueError("Zip archive contains no files")

            # Detect main .tex file (prefer standard names or \documentclass at root, then nested)
            root_tex = sorted(proj_dir.glob("*.tex"))
            all_tex = sorted(proj_dir.rglob("*.tex"))
            main_file = "main.tex"
            if root_tex:
                main_file = root_tex[0].name
                for tf in root_tex:
                    if tf.name.lower() in ("main.tex", "cv.tex", "paper.tex", "thesis.tex", "report.tex"):
                        main_file = tf.name
                        break
                else:
                    for tf in root_tex:
                        try:
                            if "\\documentclass" in tf.read_text(encoding="utf-8", errors="replace")[:4000]:
                                main_file = tf.name
                                break
                        except OSError:
                            pass
            elif all_tex:
                main_file = all_tex[0].relative_to(proj_dir).as_posix()
                for tf in all_tex:
                    try:
                        if "\\documentclass" in tf.read_text(encoding="utf-8", errors="replace")[:4000]:
                            main_file = tf.relative_to(proj_dir).as_posix()
                            break
                    except OSError:
                        pass

            proj = {
                "id": pid,
                "name": raw_name,
                "path": str(proj_dir.resolve()),
                "mainFile": main_file,
                "engine": "pdflatex",
                "autoCompile": False,
            }
            with self.lock:
                self.projects[pid] = proj
                self.active_project_id = pid
                self._save_config()
                self._init_file_baselines()
            return proj, file_count
        except Exception:
            if proj_dir.exists():
                shutil.rmtree(str(proj_dir), ignore_errors=True)
            raise
        finally:
            shutil.rmtree(str(stage_dir), ignore_errors=True)

    def update_project(self, pid, updates):
        with self.lock:
            proj = self.projects.get(pid)
            if not proj:
                raise KeyError("Project not found")
            if "engine" in updates:
                updates["engine"] = validate_tex_engine(updates["engine"])
            if "mainFile" in updates:
                updates["mainFile"] = validate_tex_main_file(updates["mainFile"])
            for k in ("name", "mainFile", "engine", "autoCompile", "syncPath", "autoSync", "gdriveAutoSync"):
                if k in updates:
                    proj[k] = updates[k]
            if updates.get("activate"):
                self.active_project_id = pid
            self._save_config()
            return dict(proj)

    def remove_project(self, pid):
        with self.lock:
            if pid not in self.projects:
                raise KeyError("Project not found")
            del self.projects[pid]
            if self.active_project_id == pid:
                self.active_project_id = next(iter(self.projects), None)
            self._save_config()

    def get_file_tree(self, pid):
        proj = self.projects[pid]
        root = Path(proj["path"])
        tex_files = []

        def build_node(directory):
            entries = []
            try:
                children = sorted(directory.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except OSError:
                return entries
            for child in children:
                if child.name in IGNORED_DIRS or child.name.startswith(".hontex"):
                    continue
                rel = child.relative_to(root).as_posix()
                if child.is_dir():
                    entries.append({"name": child.name, "path": rel, "type": "dir", "children": build_node(child)})
                else:
                    if child.suffix.lower() == ".tex":
                        tex_files.append(rel)
                    try:
                        st = child.stat()
                        size, mtime = st.st_size, st.st_mtime
                    except OSError:
                        size, mtime = 0, 0
                    entries.append({
                        "name": child.name, "path": rel, "type": "file",
                        "size": size, "mtime": mtime, "ext": child.suffix.lower(),
                        "isText": is_text_file(child),
                    })
            return entries

        return {"tree": build_node(root), "texFiles": tex_files, "project": proj}

    def read_project_file(self, pid, rel_path):
        proj = self.projects[pid]
        root = Path(proj["path"])
        fp = safe_resolve(root, rel_path)
        if not fp.is_file():
            raise FileNotFoundError(rel_path)
        self.active_project_id = pid
        self.active_file = rel_path
        self._write_agent_state()

        raw = fp.read_bytes()
        h = sha256_bytes(raw)
        st = fp.stat()
        txt_cache = raw.decode("utf-8", errors="replace") if (is_text_file(fp) and st.st_size < 500_000) else None
        self.file_snapshots_mem[(pid, rel_path)] = (st.st_mtime_ns, st.st_size, h, txt_cache)
        if is_text_file(fp):
            return {
                "path": rel_path, "isBinary": False,
                "content": raw.decode("utf-8", errors="replace"),
                "hash": h, "size": st.st_size, "mtime": st.st_mtime, "fullPath": str(fp),
            }
        return {
            "path": rel_path, "isBinary": True,
            "mime": mimetypes.guess_type(str(fp))[0] or "application/octet-stream",
            "hash": h, "size": st.st_size, "mtime": st.st_mtime, "fullPath": str(fp),
        }

    def write_project_file(self, pid, rel_path, content):
        proj = self.projects[pid]
        root = Path(proj["path"])
        fp = safe_resolve(root, rel_path)
        fp.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8")
        h = sha256_bytes(raw)
        key = (pid, rel_path)
        self.known_ui_hashes[key] = h
        fp.write_bytes(raw)
        st = fp.stat()
        self.file_snapshots_mem[key] = (st.st_mtime_ns, st.st_size, h, content if st.st_size < 500_000 else None)
        if proj.get("autoSync") and proj.get("syncPath"):
            try:
                self.mirror_project(pid, proj["syncPath"])
            except Exception:
                pass
        return {"path": rel_path, "hash": h, "size": st.st_size, "mtime": st.st_mtime}

    # --- Storage Mirror & Google Drive ---

    def mirror_project(self, pid, target_dir):
        proj = self.projects[pid]
        root = Path(proj["path"])
        return gdrive_mod.mirror_project_files(root, target_dir, self._scan_project_files(root))

    def gdrive_upload_project(self, pid):
        proj = self.projects[pid]
        root = Path(proj["path"])
        return self.gdrive.upload_project(pid, proj["name"], root, self._scan_project_files(root))

    # --- Snapshots ---

    def _snap_dir(self, pid):
        d = Path(self.projects[pid]["path"]) / SNAP_DIR_NAME
        d.mkdir(parents=True, exist_ok=True)
        return d

    def create_snapshot(self, pid, label="Manual snapshot", source="manual"):
        root = Path(self.projects[pid]["path"])
        snap_dir = self._snap_dir(pid)
        snap_id = "{}-{}".format(time.strftime("%Y%m%d-%H%M%S"), int((time.time() % 1) * 1000))
        files_map = {}
        for rel, (_, size, fp) in self._scan_project_files(root).items():
            if fp.suffix.lower() in LATEX_SOURCE_EXTS and size < 1_000_000:
                try:
                    files_map[rel] = fp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
        record = {
            "id": snap_id,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": label or "Snapshot",
            "source": source,
            "files": files_map,
        }
        (snap_dir / (snap_id + ".json")).write_text(json.dumps(record), encoding="utf-8")
        for old in sorted(snap_dir.glob("*.json"))[:-40]:
            try:
                old.unlink()
            except OSError:
                pass
        return {"id": snap_id, "timestamp": record["timestamp"], "label": record["label"], "source": source, "fileCount": len(files_map)}

    def list_snapshots(self, pid):
        out = []
        for sf in sorted(self._snap_dir(pid).glob("*.json"), reverse=True):
            try:
                rec = json.loads(sf.read_text(encoding="utf-8"))
                out.append({
                    "id": rec["id"], "timestamp": rec["timestamp"],
                    "label": rec.get("label", "Snapshot"), "source": rec.get("source", "manual"),
                    "fileCount": len(rec.get("files", {})), "files": sorted(rec.get("files", {}).keys()),
                })
            except Exception:
                pass
        return out

    def diff_snapshot(self, pid, snap_id, rel_path):
        snap_file = safe_resolve(self._snap_dir(pid), snap_id + ".json")
        if not snap_file.is_file():
            raise FileNotFoundError("Snapshot not found")
        rec = json.loads(snap_file.read_text(encoding="utf-8"))
        old_text = rec.get("files", {}).get(rel_path, "")
        cur_fp = safe_resolve(Path(self.projects[pid]["path"]), rel_path)
        cur_text = cur_fp.read_text(encoding="utf-8", errors="replace") if cur_fp.is_file() else ""
        diff_lines = list(difflib.unified_diff(
            old_text.splitlines(keepends=True), cur_text.splitlines(keepends=True),
            fromfile="{} ({})".format(rel_path, rec["timestamp"]), tofile="{} (current)".format(rel_path), n=3,
        ))
        return {"diff": "".join(diff_lines), "snapshotContent": old_text, "currentContent": cur_text}

    def restore_snapshot(self, pid, snap_id, rel_path=None):
        snap_file = safe_resolve(self._snap_dir(pid), snap_id + ".json")
        if not snap_file.is_file():
            raise FileNotFoundError("Snapshot not found")
        rec = json.loads(snap_file.read_text(encoding="utf-8"))
        self.create_snapshot(pid, label="Auto backup before restore ({})".format(snap_id), source="pre-restore")
        restored = []
        files_map = rec.get("files", {})
        targets = [rel_path] if rel_path else list(files_map.keys())
        for t in targets:
            if t in files_map:
                self.write_project_file(pid, t, files_map[t])
                restored.append(t)
        return {"restored": restored}

    # --- AI Facade ---

    def get_public_ai_config(self, refresh_live=False):
        cfg = ai_mod.load_ai_config(self.paths["ai_config"])
        clis = ai_mod.detect_ai_clis()
        ollama_url = cfg["baseUrls"].get("ollama") or "http://127.0.0.1:11434"
        ollama_models = ai_mod.probe_ollama_models(ollama_url)
        is_win = os.name == "nt"

        gem_key, _ = ai_mod.resolve_provider_key(cfg, "gemini")
        if gem_key and cfg["authModes"].get("gemini") == "apikey":
            if refresh_live:
                live_gem = ai_mod.fetch_live_gemini_models(gem_key, force=True)
                if live_gem:
                    self._live_gemini_models = live_gem
            elif not self._live_gemini_models_probed:
                self._live_gemini_models_probed = True
                def _bg(k=gem_key):
                    live = ai_mod.fetch_live_gemini_models(k)
                    if live:
                        self._live_gemini_models = live
                threading.Thread(target=_bg, daemon=True).start()
        gem_models = self._live_gemini_models or ai_mod.AI_PROVIDER_MODELS["gemini"]
        agy_flat = list(ai_mod._LIVE_AGY_MODELS_CACHE.get("flat") or [])

        providers = {}
        for p in ("gemini", "claude", "chatgpt"):
            spec = ai_mod.CLI_SPECS[p]
            cli_path = clis.get(p)
            key, key_source = ai_mod.resolve_provider_key(cfg, p)
            auth_mode = cfg["authModes"].get(p, "subscription")
            if p == "gemini":
                p_models = (agy_flat or ai_mod.AI_PROVIDER_MODELS["gemini"]) if auth_mode == "subscription" else gem_models
                live_api = gem_models
            elif p == "claude":
                p_models = self._live_claude_models or ai_mod.AI_PROVIDER_MODELS["claude"]
                live_api = self._live_claude_models
            else:
                p_models = self._live_openai_models or ai_mod.AI_PROVIDER_MODELS["chatgpt"]
                live_api = self._live_openai_models
            cur_model = cfg["models"].get(p, "")
            if auth_mode == "apikey" and not cur_model and p_models:
                cur_model = p_models[0]

            signed_in = ai_mod.is_account_connected(p, cfg, cli_path)
            conn_st = self._ai_connect_states.get(p) or {}
            configured = signed_in if auth_mode == "subscription" else bool(key)
            ident = ai_mod.get_account_identity(p) if (signed_in or cli_path) else {"email": "", "name": "", "plan": "", "method": ""}
            catalog = ai_mod.get_model_catalog(
                p, auth_mode=auth_mode, live_api_models=live_api if auth_mode == "apikey" else None
            )
            providers[p] = {
                "configured": configured,
                "signedIn": signed_in,
                "warmed": self._session_mgr.is_warm(p),
                "authMode": auth_mode,
                "supportsApiKey": True,
                "buttonLabel": spec["buttonLabel"],
                "headline": spec["headline"],
                "description": spec["description"],
                "vendorName": spec["vendorName"],
                "accountLabel": spec["accountLabel"],
                "accountEmail": ident.get("email", ""),
                "accountName": ident.get("name", ""),
                "accountPlan": ident.get("plan", ""),
                "accountMethod": ident.get("method", ""),
                "connecting": bool(conn_st.get("running")),
                "connectStage": conn_st.get("stage", ""),
                "connectDetail": conn_st.get("detail", ""),
                "connectPercent": int(conn_st.get("percent") or 0),
                "connectDownloading": bool(conn_st.get("downloading")),
                "connectIndeterminate": bool(conn_st.get("indeterminate")),
                "connectAwaitingCode": bool(conn_st.get("awaitingCode")),
                "connectAuthUrl": conn_st.get("authUrl", ""),
                "connectDeviceCode": conn_st.get("deviceCode", ""),
                "connectVerifyingCode": bool(conn_st.get("verifyingCode")),
                "connectError": conn_st.get("error", ""),
                "cliInstalled": bool(cli_path),
                "installerName": spec.get("installerName", spec["displayName"]),
                "installerSummary": spec.get("installerSummary", ""),
                "installerCommand": spec["installHintWin"] if is_win else spec["installHintPosix"],
                "installerPathHint": spec["installerPathHintWin"] if is_win else spec["installerPathHintPosix"],
                "installerDocsUrl": spec.get("docsUrl", ""),
                "hasApiKey": bool(key),
                "source": "subscription" if auth_mode == "subscription" else key_source,
                "keyHint": ("..." + key[-4:]) if len(key) >= 6 else "",
                "model": cur_model,
                "models": p_models,
                "modelCatalog": catalog,
                "baseUrl": cfg["baseUrls"].get(p, ""),
            }

        providers["ollama"] = {
            "configured": len(ollama_models) > 0,
            "signedIn": len(ollama_models) > 0,
            "warmed": self._session_mgr.is_warm("ollama"),
            "authMode": "local",
            "supportsApiKey": False,
            "buttonLabel": "Connect Local Ollama",
            "headline": "Local Ollama",
            "description": "Run local offline models on your PC.",
            "vendorName": "Ollama",
            "accountLabel": "Local Machine",
            "connecting": False,
            "connectStage": "",
            "hasApiKey": False,
            "source": "local" if ollama_models else "offline",
            "keyHint": "",
            "model": cfg["models"].get("ollama") or (ollama_models[0] if ollama_models else "qwen2.5-coder:7b"),
            "models": ollama_models or ai_mod.AI_PROVIDER_MODELS["ollama"],
            "modelCatalog": ai_mod.get_model_catalog("ollama", auth_mode="local", ollama_models=ollama_models),
            "baseUrl": ollama_url,
            "running": len(ollama_models) > 0,
        }

        active = ai_mod.normalize_provider_id(cfg.get("provider", "gemini"))
        if active not in providers:
            active = "gemini"
        return {
            "provider": active,
            "autoApply": bool(cfg.get("autoApply", False)),
            "appMode": cfg.get("appMode", "auto" if cfg.get("autoApply") else "edit"),
            "effort": cfg.get("effort", "low"),
            "fastMode": bool(cfg.get("fastMode", True)),
            "warmed": self._session_mgr.is_warm(active),
            "providers": providers,
            "detectedClis": [k for k, v in clis.items() if v],
        }

    def ai_warmup(self, pid=None, chat_session_id="", force_models=False, provider=None):
        """Run background setup tasks on open/switch for ANY provider: fetch live models + pre-warm session."""
        t0 = time.time()
        cfg = ai_mod.load_ai_config(self.paths["ai_config"])
        prov = ai_mod.normalize_provider_id(provider or cfg.get("provider", "gemini"))
        auth_mode = cfg.get("authModes", {}).get(prov, "subscription")
        proj_id = pid if (pid and pid in self.projects) else self.active_project_id
        proj_root = Path(self.projects[proj_id]["path"]) if (proj_id and proj_id in self.projects) else None
        mdl = (cfg.get("models") or {}).get(prov, "")
        eff = cfg.get("effort", "low")
        clis = ai_mod.detect_ai_clis()
        warm_info = {"warm": False, "reused": False}
        errors = []

        # Only warm if provider is actually configured (signed in, has API key, or local Ollama running)
        can_warm = False
        if prov == "ollama":
            can_warm = True
        elif auth_mode == "apikey":
            k, _ = ai_mod.resolve_provider_key(cfg, prov)
            can_warm = bool(k)
        else:
            can_warm = ai_mod.is_account_connected(prov, cfg, clis.get(prov))

        if can_warm:
            try:
                res = self._session_mgr.warmup_provider(
                    prov, cfg, model=mdl, effort=eff, cwd=proj_root,
                    chat_session_id=chat_session_id, force_models=force_models,
                )
                warm_info.update(res or {})
                live_models = warm_info.get("models") or []
                if live_models and auth_mode == "apikey":
                    if prov == "gemini":
                        self._live_gemini_models = live_models
                    elif prov == "claude":
                        self._live_claude_models = live_models
                    elif prov == "chatgpt":
                        self._live_openai_models = live_models
            except Exception as exc:
                errors.append(str(exc))

        return {
            "ok": True,
            "provider": prov,
            "warmed": bool(warm_info.get("warm")),
            "reused": bool(warm_info.get("reused")),
            "durationMs": int((time.time() - t0) * 1000),
            "warnings": errors,
            "config": self.get_public_ai_config(),
        }

    def ai_reset_session(self, pid=None, chat_session_id="", provider=None):
        self._session_mgr.close(provider=provider)
        self._ai_context_cache.clear()
        return {"ok": True}

    def save_ai_config(self, updates):
        ai_mod.save_ai_config(self.paths["ai_config"], updates)
        pub = self.get_public_ai_config()
        # Quietly re-warm ANY configured provider in the background when model or effort changes
        if "model" in updates or "effort" in updates:
            active = pub.get("provider", "gemini")
            p_state = (pub.get("providers") or {}).get(active) or {}
            if p_state.get("configured"):
                sess_id = str(updates.get("chatSessionId") or "")
                def _rewarm(p=active, sid=sess_id):
                    try:
                        self.ai_warmup(pid=self.active_project_id, chat_session_id=sid, provider=p)
                    except Exception:
                        pass
                threading.Thread(target=_rewarm, daemon=True).start()
        return pub

    def start_ai_connect(self, provider, allow_install=False):
        prov = ai_mod.normalize_provider_id(provider)
        if prov not in ai_mod.CLI_SPECS:
            raise ValueError("Unsupported AI provider: {}".format(provider))
        cur = self._ai_connect_states.get(prov) or {}
        if cur.get("running"):
            return {"ok": True, "provider": prov, "running": True, "stage": cur.get("stage", "Connecting...")}

        spec = ai_mod.CLI_SPECS[prov]
        cli_path = ai_mod.find_cli_executable(spec["binary"])
        if not cli_path and not allow_install:
            is_win = os.name == "nt"
            return {
                "ok": False,
                "needsInstallConsent": True,
                "provider": prov,
                "installer": {
                    "name": spec.get("installerName", spec["displayName"]),
                    "summary": spec.get("installerSummary", ""),
                    "command": spec["installHintWin"] if is_win else spec["installHintPosix"],
                    "pathHint": spec["installerPathHintWin"] if is_win else spec["installerPathHintPosix"],
                    "docsUrl": spec.get("docsUrl", ""),
                    "vendorName": spec["vendorName"],
                    "displayName": spec["displayName"],
                },
            }

        init_state = {
            "provider": prov,
            "running": True,
            "connected": False,
            "stage": "Downloading {} (one-time setup)...".format(spec.get("installerName") or spec["vendorName"]) if not cli_path else "Starting {} sign-in...".format(spec["vendorName"]),
            "detail": "First-time setup downloads required components and can take 1–2 minutes." if not cli_path else "First-time load/connecting can take a while.",
            "percent": 6 if not cli_path else 10,
            "downloading": not bool(cli_path),
            "indeterminate": bool(cli_path),
            "error": "",
        }
        self._ai_connect_states[prov] = init_state
        self.broadcast_sse({"type": "ai-connect-progress", **init_state})

        def _on_progress(st):
            self._ai_connect_states[prov] = dict(st)
            self.broadcast_sse({"type": "ai-connect-progress", **st})

        old_sess = self._ai_auth_sessions.pop(prov, None)
        if old_sess:
            try:
                old_sess.cancel()
            except Exception:
                pass

        def _on_sess(sess):
            self._ai_auth_sessions[prov] = sess

        def _worker():
            try:
                ai_mod.connect_account_flow(
                    prov, self.paths["ai_config"],
                    on_progress=_on_progress,
                    allow_install=allow_install,
                    on_session_created=_on_sess,
                )
            except Exception as exc:
                err_st = {
                    "provider": prov,
                    "running": False,
                    "connected": False,
                    "stage": "",
                    "detail": "",
                    "percent": 0,
                    "downloading": False,
                    "indeterminate": False,
                    "awaitingCode": False,
                    "authUrl": "",
                    "deviceCode": "",
                    "verifyingCode": False,
                    "error": str(exc),
                }
                self._ai_connect_states[prov] = err_st
                self.broadcast_sse({"type": "ai-connect-progress", **err_st})
            finally:
                self._ai_auth_sessions.pop(prov, None)

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, **init_state}

    def submit_ai_connect_code(self, provider, code):
        prov = ai_mod.normalize_provider_id(provider)
        sess = self._ai_auth_sessions.get(prov)
        if not sess:
            raise ValueError("No active sign-in waiting for a code. Click Sign In to start again.")
        return sess.submit_code(code)

    def cancel_ai_connect(self, provider):
        prov = ai_mod.normalize_provider_id(provider)
        sess = self._ai_auth_sessions.pop(prov, None)
        if sess:
            try:
                sess.cancel()
            except Exception:
                pass
        self._ai_connect_states.pop(prov, None)
        self.broadcast_sse({
            "type": "ai-connect-progress",
            "provider": prov,
            "running": False,
            "connected": False,
            "cancelled": True,
            "stage": "",
            "detail": "",
            "percent": 0,
            "downloading": False,
            "indeterminate": False,
            "awaitingCode": False,
            "authUrl": "",
            "deviceCode": "",
            "verifyingCode": False,
            "error": "",
        })
        return {"ok": True, "provider": prov, "cancelled": True}

    def disconnect_ai_account(self, provider, clear_api_key=False):
        res = ai_mod.disconnect_account(provider, self.paths["ai_config"], clear_api_key=clear_api_key)
        self._ai_connect_states.pop(res["provider"], None)
        res["config"] = self.get_public_ai_config()
        return res

    def install_ai_cli(self, provider):
        res = ai_mod.install_ai_cli(provider)
        res["config"] = self.get_public_ai_config()
        return res

    def launch_ai_cli_login(self, provider):
        return ai_mod.launch_cli_login(provider)

    def _build_ai_messages(self, pid, rel_file, cur_content, prompt, selection="", include_errors=True, history=None, prev_content=None, context_meta=None):
        bs = self.build_states.get(pid)
        errs = (bs.get("errors") or []) if (include_errors and bs) else None
        return ai_mod.build_ai_messages(
            rel_file, cur_content, prompt, selection=selection, errors=errs, history=history,
            prev_content=prev_content, context_meta=context_meta,
        )

    def _resolve_effective_app_mode(self, cfg, app_mode=None, auto_apply=None):
        if app_mode in ai_mod.ALLOWED_APP_MODES:
            return app_mode
        if auto_apply is not None:
            return "auto" if bool(auto_apply) else ("ask" if cfg.get("appMode") == "ask" else "edit")
        saved = cfg.get("appMode")
        if saved in ai_mod.ALLOWED_APP_MODES:
            return saved
        return "auto" if cfg.get("autoApply") else "edit"

    def _finalize_ai_reply(self, pid, rel_file, cur_content, reply, prov, mdl, meta_out, effective_mode, context_mode="full", effort="low", cache_key=None):
        actual_mdl = meta_out.get("model") or mdl or "Account Default"
        if effective_mode == "ask":
            proposed, diff_text, clean_reply = None, "", reply
        else:
            proposed, diff_text, clean_reply = ai_mod.apply_latex_proposal(cur_content, reply)
        applied, snap, build_res = False, None, None
        if proposed is not None and effective_mode == "auto":
            snap = self.create_snapshot(pid, label="Before {} edit ({})".format(prov, rel_file), source="auto-ai")
            self.write_project_file(pid, rel_file, proposed)
            build_res = self.compile_project(pid)
            applied = True
            self.ai_activity.insert(0, {
                "timestamp": time.strftime("%H:%M:%S"), "projectId": pid, "path": rel_file,
                "snapshotId": snap["id"], "linesChanged": 0, "source": prov,
            })
        if cache_key:
            self._ai_context_cache[cache_key] = proposed if (applied and proposed is not None) else cur_content
            if len(self._ai_context_cache) > 40:
                self._ai_context_cache.pop(next(iter(self._ai_context_cache)), None)
        return {
            "reply": clean_reply, "hasProposal": proposed is not None,
            "proposedContent": proposed, "diff": diff_text,
            "applied": applied, "snapshot": snap, "build": build_res,
            "provider": prov, "model": actual_mdl,
            "authMode": meta_out.get("authMode", "subscription"),
            "appMode": effective_mode,
            "effort": effort,
            "contextMode": context_mode,
        }

    def _run_ai_turn(self, pid, rel_file, prompt, on_delta=None, selection="", include_errors=True, history=None, auto_apply=None, app_mode=None, effort=None, model=None, chat_session_id=""):
        proj_root = Path(self.projects[pid]["path"])
        fp = safe_resolve(proj_root, rel_file)
        cur_content = fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else ""
        cfg = ai_mod.load_ai_config(self.paths["ai_config"])
        prov = ai_mod.normalize_provider_id(cfg.get("provider", "gemini"))
        auth_mode = (cfg.get("authModes") or {}).get(prov, "subscription")
        mdl = model if model is not None else cfg.get("models", {}).get(prov, "")
        eff = effort if effort in ai_mod.ALLOWED_EFFORTS else cfg.get("effort", "low")
        effective_mode = self._resolve_effective_app_mode(cfg, app_mode=app_mode, auto_apply=auto_apply)
        cache_key = (pid, rel_file, str(chat_session_id)) if chat_session_id else None
        prev_content = self._ai_context_cache.get(cache_key) if (cache_key and history) else None
        ctx_meta = {}
        sys_prompt = ai_mod.LATEX_AI_ASK_PROMPT if effective_mode == "ask" else ai_mod.LATEX_AI_SYSTEM_PROMPT
        meta_out = {}

        # Fast path: unified warm persistent sessions across ALL subscription CLIs (Gemini, Claude, ChatGPT)!
        spec = ai_mod.CLI_SPECS.get(prov)
        use_warm_cli = (
            prov in ("gemini", "claude", "chatgpt")
            and auth_mode == "subscription"
            and bool(spec and ai_mod.find_cli_executable(spec["binary"]))
        )
        try:
            if use_warm_cli:
                reusing = self._session_mgr.has_prior_turns(
                    prov, model=mdl, effort=eff, cwd=proj_root, chat_session_id=chat_session_id,
                )
                msgs = self._build_ai_messages(
                    pid, rel_file, cur_content, prompt, selection, include_errors,
                    history=[] if reusing else history,
                    prev_content=prev_content, context_meta=ctx_meta,
                )
                if reusing:
                    mode_hint = (
                        "[MODE: Ask (read-only) — explain clearly without latex-patch blocks]"
                        if effective_mode == "ask"
                        else "[MODE: Edit — output compact ```latex-patch``` SEARCH/REPLACE blocks for edits]"
                    )
                    turn_payload = mode_hint + "\n\n" + msgs[-1]["content"]
                else:
                    turn_payload = ai_mod._format_cli_prompt(msgs, sys_prompt)
                reply = self._session_mgr.send_turn(
                    turn_payload, provider=prov, model=mdl, effort=eff, cwd=proj_root,
                    chat_session_id=chat_session_id, on_delta=on_delta, meta_out=meta_out,
                )
            else:
                msgs = self._build_ai_messages(
                    pid, rel_file, cur_content, prompt, selection, include_errors, history,
                    prev_content=prev_content, context_meta=ctx_meta,
                )
                if on_delta:
                    reply = ai_mod.stream_llm_provider(
                        cfg, msgs, sys_prompt, on_delta, model_override=mdl, effort_override=eff, cwd=proj_root, meta_out=meta_out,
                    )
                else:
                    reply = ai_mod.call_llm_provider(
                        cfg, msgs, sys_prompt, model_override=mdl, effort_override=eff, cwd=proj_root, meta_out=meta_out,
                    )
        except ai_mod.AIProviderError as pe:
            if pe.auth_required and auth_mode == "subscription":
                ai_mod.mark_account_connected(self.paths["ai_config"], prov, False)
            raise
        return self._finalize_ai_reply(
            pid, rel_file, cur_content, reply, prov, mdl, meta_out, effective_mode,
            context_mode=ctx_meta.get("contextMode", "full"), effort=eff, cache_key=cache_key,
        )

    def ai_chat(self, pid, rel_file, prompt, selection="", include_errors=True, history=None, auto_apply=None, app_mode=None, effort=None, model=None, chat_session_id=""):
        return self._run_ai_turn(
            pid, rel_file, prompt, on_delta=None, selection=selection, include_errors=include_errors,
            history=history, auto_apply=auto_apply, app_mode=app_mode, effort=effort,
            model=model, chat_session_id=chat_session_id,
        )

    def ai_chat_stream(self, pid, rel_file, prompt, on_delta, selection="", include_errors=True, history=None, auto_apply=None, app_mode=None, effort=None, model=None, chat_session_id=""):
        return self._run_ai_turn(
            pid, rel_file, prompt, on_delta=on_delta, selection=selection, include_errors=include_errors,
            history=history, auto_apply=auto_apply, app_mode=app_mode, effort=effort,
            model=model, chat_session_id=chat_session_id,
        )

    def ai_test(self, provider=None, model=None):
        cfg = ai_mod.load_ai_config(self.paths["ai_config"])
        prov = ai_mod.normalize_provider_id(provider or cfg.get("provider") or "gemini")
        used_model = model if model is not None else ((cfg.get("models") or {}).get(prov) or "")
        t0 = time.time()
        meta_out = {}
        reply = ai_mod.call_llm_provider(
            cfg, [{"role": "user", "content": "Reply with exactly: OK"}],
            "You are a connectivity test. Reply with OK.",
            provider_override=prov, model_override=used_model, timeout=30, meta_out=meta_out,
        )
        return {
            "ok": True,
            "provider": prov,
            "model": meta_out.get("model") or used_model or "Account Default",
            "authMode": meta_out.get("authMode", "subscription"),
            "reply": (reply or "OK")[:80],
            "durationMs": int((time.time() - t0) * 1000),
        }

    def ai_handoff(self, pid, rel_file, prompt, selection="", cursor_line=1):
        proj = self.projects[pid]
        fp = safe_resolve(Path(proj["path"]), rel_file)
        bs = self.build_states.get(pid) or {}
        record = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "projectId": pid, "projectName": proj["name"],
            "file": rel_file, "fullPath": str(fp), "cursorLine": cursor_line,
            "selection": selection, "prompt": prompt, "errors": bs.get("errors", [])[:8],
        }
        self.paths["handoff"].write_text(json.dumps(record, indent=2), encoding="utf-8")
        lines = ["In HonTex (`{}` around line {}): {}".format(fp, cursor_line, prompt.strip())]
        if selection:
            lines.append("\nSelected LaTeX:\n```latex\n{}\n```".format(selection.strip()))
        if bs.get("errors"):
            err_lines = ["L{}: {}".format(e.get("line") or "?", e.get("message")) for e in bs["errors"][:5]]
            lines.append("\nCurrent compile errors:\n- " + "\n- ".join(err_lines))
        return {"clipboardPrompt": "\n".join(lines), "handoffPath": str(self.paths["handoff"])}

    # --- Compilation & SyncTeX ---

    def compile_project(self, pid, engine=None, main_file=None, clean=False):
        with self._get_compile_lock(pid):
            proj = self.projects[pid]
            root = Path(proj["path"])
            eng = engine or proj.get("engine") or "pdflatex"
            mf = main_file or proj.get("mainFile") or "main.tex"
            if not self.tools.get(eng):
                self.refresh_toolchain()
            result, synctex_data = tex_mod.compile_latex_project(root, self.tools, self.tex_bin_dirs, engine=eng, main_file=mf, clean=clean)
            if synctex_data:
                self.synctex_cache[pid] = synctex_data
            self.build_states[pid] = result
            self._write_agent_state()
            if proj.get("autoSync") and proj.get("syncPath"):
                threading.Thread(target=lambda: self.mirror_project(pid, proj["syncPath"]), daemon=True).start()
            if proj.get("gdriveAutoSync"):
                threading.Thread(target=self._bg_gdrive_upload, args=(pid,), daemon=True).start()
            self.broadcast_sse({
                "type": "compile-finished", "projectId": pid, "buildId": result["buildId"],
                "success": result["success"], "pageCount": result["pageCount"], "durationMs": result["durationMs"],
            })
            return result

    def _bg_gdrive_upload(self, pid):
        try:
            self.gdrive_upload_project(pid)
        except Exception:
            pass

    def install_tex_package(self, package_or_file):
        return tex_mod.install_tex_package(self.tools, self.tex_bin_dirs, package_or_file)

    def synctex_forward(self, pid, rel_file, line_no):
        st = self.synctex_cache.get(pid)
        if not st:
            return {"found": False}
        norm_target = rel_file.replace("\\", "/").lower()
        target_name = Path(norm_target).name
        best, best_dist = None, 10**9
        for page_num, nodes in st["pages"].items():
            for fname, ln, xr, yr in nodes:
                fn_low = fname.replace("\\", "/").lower()
                if fn_low == norm_target or Path(fn_low).name == target_name:
                    d = abs(ln - line_no)
                    if d < best_dist:
                        best_dist = d
                        best = {"found": True, "page": page_num, "xRatio": round(xr, 4), "yRatio": round(yr, 4), "matchedLine": ln}
        return best or {"found": False}

    def synctex_reverse(self, pid, page_num, x_ratio, y_ratio):
        st = self.synctex_cache.get(pid)
        if not st or page_num not in st["pages"]:
            return {"found": False}
        best, best_dist = None, 10**9
        for fname, ln, xr, yr in st["pages"][page_num]:
            dist = ((yr - y_ratio) * 3.0) ** 2 + (xr - x_ratio) ** 2
            if dist < best_dist:
                best_dist = dist
                best = {"found": True, "file": fname, "line": ln}
        return best or {"found": False}
