"""LaTeX toolchain discovery, hardened compiler, log parser, SyncTeX & Ghostscript renderer."""

import gzip
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import APP_DIR, BUILD_DIR_NAME, DATA_DIR, ROOT_DIR, STY_PACKAGE_MAP
from .security import (
    is_relative_to,
    safe_resolve,
    validate_tex_engine,
    validate_tex_main_file,
    validate_tex_package_name,
)


def find_tex_bin_dirs(extra_roots=()):
    dirs = []
    seen = set()

    def _add(p):
        sp = str(p)
        if p.is_dir() and sp not in seen:
            seen.add(sp)
            dirs.append(p)

    for base in tuple(extra_roots) + (DATA_DIR, ROOT_DIR, APP_DIR):
        tinytex_bin_root = Path(base) / "tinytex" / "bin"
        if tinytex_bin_root.is_dir():
            for sub in sorted(tinytex_bin_root.iterdir()):
                _add(sub)

    appdata = os.environ.get("APPDATA")
    if appdata:
        _add(Path(appdata) / "TinyTeX" / "bin" / "windows")
    for home_rel in (
        Path.home() / "Library" / "TinyTeX" / "bin" / "universal-darwin",
        Path.home() / ".TinyTeX" / "bin" / "x86_64-linux",
        Path.home() / ".TinyTeX" / "bin" / "aarch64-linux",
    ):
        _add(home_rel)

    if platform.system() == "Windows":
        for cand in (
            Path("C:/Program Files/MiKTeX/miktex/bin/x64"),
            Path.home() / "AppData/Local/Programs/MiKTeX/miktex/bin/x64",
        ):
            _add(cand)
        tl_root = Path("C:/texlive")
        if tl_root.is_dir():
            for yr in sorted(tl_root.iterdir(), reverse=True):
                _add(yr / "bin" / "windows")
    else:
        for cand in (Path("/Library/TeX/texbin"), Path("/usr/local/texlive/bin"), Path("/usr/bin")):
            _add(cand)

    return dirs


def find_executable(names, extra_dirs):
    is_win = platform.system() == "Windows"
    for d in extra_dirs:
        for name in names:
            cands = (name + ".exe", name + ".bat", name + ".cmd", name) if is_win else (name,)
            for c in cands:
                fp = d / c
                if fp.is_file():
                    return str(fp)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def detect_toolchain(extra_roots=()):
    bin_dirs = find_tex_bin_dirs(extra_roots=extra_roots)
    tools = {
        "pdflatex": find_executable(["pdflatex"], bin_dirs),
        "xelatex": find_executable(["xelatex"], bin_dirs),
        "lualatex": find_executable(["lualatex"], bin_dirs),
        "bibtex": find_executable(["bibtex"], bin_dirs),
        "biber": find_executable(["biber"], bin_dirs),
        "tlmgr": find_executable(["tlmgr"], bin_dirs),
        "rungs": find_executable(["rungs"], bin_dirs),
        "pdftoppm": find_executable(["pdftoppm"], bin_dirs),
        "gs": find_executable(["gswin64c", "gswin32c", "gs"], bin_dirs),
    }
    return tools, bin_dirs


def build_subprocess_env(tex_bin_dirs):
    env = os.environ.copy()
    if tex_bin_dirs:
        prefix = os.pathsep.join(str(d) for d in tex_bin_dirs)
        env["PATH"] = prefix + os.pathsep + env.get("PATH", "")
    return env


def parse_latex_log(log_text, default_file="main.tex"):
    errors = []
    warnings = []
    missing_files = []
    seen_missing = set()

    lines = (log_text or "").splitlines()
    n = len(lines)
    i = 0
    while i < n:
        line = lines[i]

        m_miss = re.search(r"File [`']([^`']+\.(?:sty|cls|ldf|def|cfg))' not found", line)
        if m_miss:
            fname = m_miss.group(1)
            if fname not in seen_missing:
                seen_missing.add(fname)
                missing_files.append({
                    "file": fname,
                    "suggestedPackage": STY_PACKAGE_MAP.get(fname, Path(fname).stem),
                })

        m_fle = re.match(r"^(.*?):(\d+):\s*(.+)$", line)
        if m_fle and not line.startswith("Output written"):
            raw_file, lineno_s, msg = m_fle.group(1).strip(), m_fle.group(2), m_fle.group(3).strip()
            if re.search(r"\.(tex|sty|cls|bib|ltx)$", raw_file, re.IGNORECASE):
                ctx = [lines[k] for k in range(i + 1, min(i + 4, n)) if lines[k].strip()]
                errors.append({
                    "file": Path(raw_file).name,
                    "fullPath": raw_file,
                    "line": int(lineno_s),
                    "message": msg,
                    "context": "\n".join(ctx),
                })
                i += 1
                continue

        if line.startswith("! "):
            msg = line[2:].strip()
            err_line = None
            ctx = []
            for k in range(i + 1, min(i + 8, n)):
                m_l = re.match(r"^l\.(\d+)\s*(.*)$", lines[k])
                if m_l:
                    err_line = int(m_l.group(1))
                    ctx.append(lines[k])
                    break
                if lines[k].strip():
                    ctx.append(lines[k])
            if not any(e["message"] == msg and e["line"] == err_line for e in errors):
                errors.append({
                    "file": default_file,
                    "fullPath": default_file,
                    "line": err_line,
                    "message": msg,
                    "context": "\n".join(ctx),
                })
            i += 1
            continue

        m_box = re.match(r"^((?:Overfull|Underfull) \\[hv]box .*?) at lines? (\d+)(?:--(\d+))?", line)
        if m_box:
            warnings.append({
                "file": default_file,
                "line": int(m_box.group(2)),
                "message": m_box.group(1).strip(),
                "kind": "box",
            })
            i += 1
            continue

        m_warn = re.match(r"^((?:LaTeX|Package [^\s]+|Class [^\s]+)\s+Warning:\s*.+)$", line)
        if m_warn:
            full_msg = m_warn.group(1).strip()
            j = i + 1
            while j < n and (lines[j].startswith("(") or lines[j].startswith("               ")):
                full_msg += " " + lines[j].strip()
                j += 1
            m_ln = re.search(r"on input line (\d+)", full_msg)
            warnings.append({
                "file": default_file,
                "line": int(m_ln.group(1)) if m_ln else None,
                "message": full_msg,
                "kind": "warning",
            })
            i = j
            continue

        i += 1

    page_count = 0
    m_out = re.search(r"Output written on .*?\((\d+)\s+pages?", log_text or "")
    if m_out:
        page_count = int(m_out.group(1))

    return {
        "errors": errors,
        "warnings": warnings,
        "missingFiles": missing_files,
        "pageCount": page_count,
    }


def parse_synctex_gz(synctex_path, project_root):
    if not synctex_path.is_file():
        return None
    try:
        with gzip.open(str(synctex_path), "rt", encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    except Exception:
        return None

    inputs = {}
    unit = 1.0
    mag = 1000.0
    x_offset = 0.0
    y_offset = 0.0
    pages = {}
    cur_page = None
    page_w_pt = 595.28
    page_h_pt = 841.89

    for line in raw.splitlines():
        if not line:
            continue
        if line.startswith("Input:"):
            parts = line.split(":", 2)
            if len(parts) == 3:
                tag, fpath = parts[1].strip(), parts[2].strip()
                try:
                    p = Path(fpath)
                    if p.is_absolute() and is_relative_to(p, project_root):
                        rel = p.resolve().relative_to(project_root.resolve()).as_posix()
                    else:
                        rel = fpath.replace("\\", "/").lstrip("./")
                except Exception:
                    rel = fpath.replace("\\", "/")
                inputs[tag] = rel
        elif line.startswith("Unit:"):
            try:
                unit = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("Magnification:"):
            try:
                mag = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("X Offset:"):
            try:
                x_offset = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("Y Offset:"):
            try:
                y_offset = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("{") and line[1:].isdigit():
            cur_page = int(line[1:])
            pages[cur_page] = []
        elif line.startswith("}") and line[1:].isdigit():
            cur_page = None
        elif cur_page is not None and line[0] in ("(", "[", "h", "v", "x", "k", "g"):
            m = re.match(r"^[(\[hvxkg](\d+),(\d+)(?:,\d+)?:(-?\d+),(-?\d+)", line)
            if m:
                tag, lineno = m.group(1), int(m.group(2))
                h_sp, v_sp = float(m.group(3)), float(m.group(4))
                scale = (unit * (mag / 1000.0)) / 65536.0
                x_pt = (h_sp + x_offset) * scale
                y_pt = (v_sp + y_offset) * scale
                fname = inputs.get(tag)
                if fname and lineno > 0 and 0 <= x_pt <= page_w_pt * 1.2 and 0 <= y_pt <= page_h_pt * 1.2:
                    pages[cur_page].append((fname, lineno, x_pt / page_w_pt, y_pt / page_h_pt))

    return {"inputs": inputs, "pages": pages}


def extract_pdf_text_layer(tools, tex_bin_dirs, pdf_path, pages_dir, rendered_pngs):
    """Extract normalized per-page selectable text spans via Ghostscript txtwrite."""
    gs_exe = tools.get("rungs") or tools.get("gs")
    if not gs_exe or not rendered_pngs:
        return False
    env = build_subprocess_env(tex_bin_dirs)
    kwargs = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
    try:
        proc = subprocess.run(
            [gs_exe, "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=txtwrite", "-dTextFormat=1", "-sOutputFile=-", str(pdf_path)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
            **kwargs
        )
        raw = (proc.stdout or b"").decode("utf-8", errors="replace")
        if "<page" not in raw:
            return False
        raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
        root = ET.fromstring("<doc>" + raw + "</doc>")
        pages_out = {}
        for idx, pg_el in enumerate(root.findall("page"), start=1):
            w_pt, h_pt = 595.28, 841.89
            if idx <= len(rendered_pngs):
                try:
                    hdr = rendered_pngs[idx - 1].read_bytes()[:24]
                    if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
                        w_px, h_px = struct.unpack(">II", hdr[16:24])
                        if w_px > 0 and h_px > 0:
                            w_pt = w_px * 72.0 / 200.0
                            h_pt = h_px * 72.0 / 200.0
                except Exception:
                    pass
            spans_out = []
            for sp in pg_el.findall(".//span"):
                parts = sp.attrib.get("bbox", "").split()
                if len(parts) < 4:
                    continue
                try:
                    x0, y_base, x1 = float(parts[0]), float(parts[1]), float(parts[2])
                    size = float(sp.attrib.get("size", "10") or "10")
                except ValueError:
                    continue
                text = "".join(c.attrib.get("c", "") for c in sp.findall("char"))
                if not text or not text.strip():
                    continue
                top_pt = max(0.0, y_base - size * 0.85)
                box_w = max(x1 - x0, size * 0.35)
                box_h = max(size * 1.18, 4.0)
                spans_out.append({
                    "x": round(x0 / w_pt * 100.0, 4),
                    "y": round(top_pt / h_pt * 100.0, 4),
                    "w": round(box_w / w_pt * 100.0, 4),
                    "h": round(box_h / h_pt * 100.0, 4),
                    "fs": round(size / w_pt, 6),
                    "t": text,
                })
            pages_out[str(idx)] = {"widthPt": round(w_pt, 2), "heightPt": round(h_pt, 2), "spans": spans_out}
        (pages_dir / "text_layer.json").write_text(json.dumps({"pages": pages_out}), encoding="utf-8")
        return bool(pages_out)
    except Exception:
        return False


def render_pdf_pages(tools, tex_bin_dirs, pdf_path, pages_dir):
    if pages_dir.is_dir():
        shutil.rmtree(str(pages_dir), ignore_errors=True)
    pages_dir.mkdir(parents=True, exist_ok=True)
    env = build_subprocess_env(tex_bin_dirs)
    out_pattern = str(pages_dir / "page_%d.png")
    kwargs = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}

    if tools.get("rungs"):
        cmd = [
            tools["rungs"], "-dNOPAUSE", "-dBATCH", "-q",
            "-sDEVICE=png16m", "-r200", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
            "-sOutputFile=" + out_pattern, str(pdf_path),
        ]
        subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, **kwargs)
    elif tools.get("pdftoppm"):
        cmd = [tools["pdftoppm"], "-png", "-r", "200", str(pdf_path), str(pages_dir / "page")]
        subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, **kwargs)
        for idx, png in enumerate(sorted(pages_dir.glob("page-*.png")), start=1):
            png.rename(pages_dir / "page_{}.png".format(idx))
    elif tools.get("gs"):
        cmd = [
            tools["gs"], "-dNOPAUSE", "-dBATCH", "-q",
            "-sDEVICE=png16m", "-r200", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
            "-sOutputFile=" + out_pattern, str(pdf_path),
        ]
        subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, **kwargs)
    else:
        return 0, False, False

    rendered = sorted(pages_dir.glob("page_*.png"), key=lambda p: int(re.search(r"(\d+)", p.stem).group(1)))
    has_text = extract_pdf_text_layer(tools, tex_bin_dirs, pdf_path, pages_dir, rendered) if rendered else False
    return len(rendered), len(rendered) > 0, has_text


def build_tex_command(exe, build_dir, main_file):
    """Build hardened TeX CLI arguments with -no-shell-escape to block arbitrary shell execution."""
    safe_main = validate_tex_main_file(main_file)
    return [
        exe,
        "-no-shell-escape",
        "-interaction=nonstopmode",
        "-file-line-error",
        "-synctex=1",
        "-output-directory=" + str(build_dir),
        "--",
        safe_main,
    ]


def compile_latex_project(root, tools, tex_bin_dirs, engine="pdflatex", main_file="main.tex", clean=False):
    engine = validate_tex_engine(engine)
    main_file = validate_tex_main_file(main_file)
    main_path = safe_resolve(root, main_file)
    if not main_path.is_file():
        raise FileNotFoundError("Main TeX file not found: {}".format(main_file))

    exe = tools.get(engine)
    if not exe:
        return {
            "success": False,
            "pdfReady": False,
            "error": "TeX engine '{}' not found. Open Settings -> Updates & Engine to install TinyTeX.".format(engine),
            "errors": [{"file": main_file, "line": 1, "message": "Engine '{}' not installed".format(engine), "context": ""}],
            "warnings": [],
            "missingFiles": [],
            "log": "",
            "pageCount": 0,
            "hasPageImages": False,
            "hasTextLayer": False,
            "hasSynctex": False,
            "durationMs": 0,
            "buildId": int(time.time() * 1000),
            "timestamp": time.strftime("%H:%M:%S"),
        }, None

    build_dir = root / BUILD_DIR_NAME
    if clean and build_dir.is_dir():
        shutil.rmtree(str(build_dir), ignore_errors=True)
    build_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    env = build_subprocess_env(tex_bin_dirs)
    jobname = main_path.stem
    sub_kwargs = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}

    def run_pass():
        cmd = build_tex_command(exe, build_dir, main_file)
        return subprocess.run(
            cmd, cwd=str(root), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", timeout=90, **sub_kwargs
        )

    proc = run_pass()
    full_output = proc.stdout or ""

    aux_path = build_dir / (jobname + ".aux")
    ran_bib = False
    if aux_path.is_file() and tools.get("bibtex"):
        aux_txt = aux_path.read_text(encoding="utf-8", errors="replace")
        if "\\bibdata{" in aux_txt:
            bib_env = dict(env)
            bib_env["BIBINPUTS"] = str(root) + os.pathsep + bib_env.get("BIBINPUTS", "")
            bib_env["BSTINPUTS"] = str(root) + os.pathsep + bib_env.get("BSTINPUTS", "")
            bproc = subprocess.run(
                [tools["bibtex"], jobname], cwd=str(build_dir), env=bib_env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", timeout=45, **sub_kwargs
            )
            full_output += "\n--- BibTeX ---\n" + (bproc.stdout or "")
            ran_bib = True

    log_path = build_dir / (jobname + ".log")
    log_txt = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else full_output
    needs_rerun = ran_bib or any(
        s in log_txt for s in (
            "Rerun to get",
            "Label(s) may have changed",
            "Citation(s) may have changed",
            "Table widths have changed",
            "Rerun LaTeX",
        )
    )
    passes = 1
    if needs_rerun and proc.returncode == 0:
        proc = run_pass()
        passes += 1
        if ran_bib:
            proc = run_pass()
            passes += 1
        log_txt = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else (proc.stdout or "")

    built_pdf = build_dir / (jobname + ".pdf")
    root_pdf = root / (jobname + ".pdf")
    parsed = parse_latex_log(log_txt, default_file=main_file)
    pdf_ready = built_pdf.is_file() and built_pdf.stat().st_size > 0
    success = (proc.returncode == 0) and pdf_ready

    page_count = parsed["pageCount"]
    has_page_images = False
    has_text_layer = False
    synctex_data = None
    if pdf_ready:
        try:
            shutil.copy2(str(built_pdf), str(root_pdf))
        except OSError:
            pass
        rendered_count, has_page_images, has_text_layer = render_pdf_pages(tools, tex_bin_dirs, built_pdf, build_dir / "pages")
        if rendered_count > 0:
            page_count = rendered_count
        synctex_file = build_dir / (jobname + ".synctex.gz")
        if synctex_file.is_file():
            synctex_data = parse_synctex_gz(synctex_file, root)

    duration_ms = int((time.time() - t0) * 1000)
    build_id = int(time.time() * 1000)
    result = {
        "success": success,
        "pdfReady": pdf_ready,
        "exitCode": proc.returncode,
        "engine": engine,
        "mainFile": main_file,
        "pdfName": jobname + ".pdf",
        "passes": passes,
        "pageCount": page_count,
        "hasPageImages": has_page_images,
        "hasTextLayer": has_text_layer,
        "hasSynctex": bool(synctex_data),
        "durationMs": duration_ms,
        "buildId": build_id,
        "timestamp": time.strftime("%H:%M:%S"),
        "errors": parsed["errors"],
        "warnings": parsed["warnings"],
        "missingFiles": parsed["missingFiles"],
        "log": log_txt[-60000:],
    }
    return result, synctex_data


def install_tex_package(tools, tex_bin_dirs, package_or_file):
    tlmgr = tools.get("tlmgr")
    if not tlmgr:
        return {"success": False, "output": "tlmgr not found in your TeX installation."}
    env = build_subprocess_env(tex_bin_dirs)
    sub_kwargs = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
    target = validate_tex_package_name(package_or_file)
    pkg = STY_PACKAGE_MAP.get(target)
    if not pkg:
        if "." in target:
            sproc = subprocess.run(
                [tlmgr, "search", "--global", "--file", "/" + target],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace", timeout=45, **sub_kwargs
            )
            m = re.search(r"^([a-zA-Z0-9_-]+):\s*$", sproc.stdout or "", re.MULTILINE)
            pkg = m.group(1) if m else Path(target).stem
        else:
            pkg = target
    pkg = validate_tex_package_name(pkg)
    proc = subprocess.run(
        [tlmgr, "install", "--", pkg],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", timeout=120, **sub_kwargs
    )
    return {"success": proc.returncode == 0, "package": pkg, "output": proc.stdout or ""}
