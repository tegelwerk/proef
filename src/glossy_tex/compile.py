"""Compile a project with the local TeX installation, and SyncTeX both ways.

latexmk runs pdflatex and BibTeX (or biber) as often as needed. Shell escape
is off. Output goes to .build/ inside the project, with SyncTeX data, so a
point in the PDF maps back to source and a source line maps to the PDF.
Without latexmk, pdflatex and bibtex are run in the usual order.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from glossy.latex import synctex_edit

from .projects import Project

_locks: dict[str, threading.Lock] = {}
FILE_LINE = re.compile(r"^(?P<file>[^\s:][^:]*?\.(?:tex|sty|cls|bbl)):(?P<line>\d+): (?P<msg>.+)$")
WARNING = re.compile(r"^(?:LaTeX|Package \w+|Class \w+) Warning: (?P<msg>.+?)(?: on input line (?P<line>\d+))?\.?$")


def tools() -> dict[str, bool]:
    return {t: bool(shutil.which(t)) for t in ("latexmk", "pdflatex", "bibtex", "biber", "synctex")}


def _commands(p: Project) -> list[list[str]]:
    main = p.main
    if shutil.which("latexmk"):
        return [["latexmk", "-pdf", "-synctex=1", "-interaction=nonstopmode", "-file-line-error",
                 "-no-shell-escape", "-outdir=.build", main]]  # fmt: skip
    tex = ["pdflatex", "-synctex=1", "-interaction=nonstopmode", "-file-line-error", "-no-shell-escape",
           "-output-directory=.build", main]  # fmt: skip
    cmds = [tex]
    if re.search(r"\\bibliography\{", (p.root / main).read_text(errors="replace")):
        cmds.append(["bibtex", str(Path(".build") / Path(main).stem)])
    return cmds + [tex, tex]


def parse_log(log: str, root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    errors, warnings = [], []
    lines = log.splitlines()
    for k, ln in enumerate(lines):
        m = FILE_LINE.match(ln)
        if m:
            f = m.group("file")
            rel = f[2:] if f.startswith("./") else f
            with contextlib.suppress(ValueError):
                rel = str(Path(f).resolve().relative_to(root.resolve())) if Path(f).is_absolute() else rel
            # the next line or two often carry the context ("l.12 \foo")
            ctx = " ".join(x.strip() for x in lines[k + 1 : k + 3] if x.strip().startswith("l."))
            errors.append({"file": rel, "line": int(m.group("line")), "message": m.group("msg"), "context": ctx})
            continue
        w = WARNING.match(ln.strip())
        if w:
            warnings.append({"message": w.group("msg"), "line": int(w.group("line")) if w.group("line") else None})
    return errors, warnings


def compile_project(p: Project, timeout: float = 180) -> dict[str, Any]:
    lock = _locks.setdefault(str(p.root), threading.Lock())
    if not lock.acquire(timeout=timeout):
        return {"ok": False, "error": "another compile of this project is still running"}
    try:
        if not shutil.which("pdflatex") and not shutil.which("latexmk"):
            return {"ok": False, "error": "no TeX installation found (pdflatex/latexmk not on PATH)"}
        p.build.mkdir(exist_ok=True)
        t0 = time.time()
        out = []
        code = 0
        for cmd in _commands(p):
            try:
                r = subprocess.run(cmd, cwd=p.root, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "error": f"compile took longer than {timeout:.0f} s",
                    "seconds": round(time.time() - t0, 2),
                }
            out.append(r.stdout[-4000:] + r.stderr[-2000:])
            code = code or r.returncode
        logf = p.build / (Path(p.main).stem + ".log")
        log = logf.read_text(errors="replace") if logf.exists() else "\n".join(out)
        errors, warnings = parse_log(log, p.root)
        pdf_ok = p.pdf.exists() and p.pdf.stat().st_mtime >= t0 - 1
        return {
            "ok": pdf_ok and not errors,
            "pdf": pdf_ok,
            "seconds": round(time.time() - t0, 2),
            "errors": errors,
            "warnings": warnings[:200],
            "log_tail": "\n".join(log.splitlines()[-60:]),
            "exit_code": code,
        }
    finally:
        lock.release()


def pdf_to_source(p: Project, page: int, x: float, y: float) -> list[dict[str, Any]]:
    """A point on a page (PDF points from the top left) -> project files and lines."""
    if not p.pdf.exists():
        return []
    out = []
    for h in synctex_edit(p.pdf, page, x, y):
        try:
            rel = p.rel(h.file)
        except ValueError:
            continue  # a class or package file outside the project
        out.append({"path": rel, "line": h.line, "column": h.column})
    return out


def source_to_pdf(p: Project, rel: str, line: int, column: int = 0) -> list[dict[str, Any]]:
    """A source line -> boxes on PDF pages (points from the top left)."""
    if not p.pdf.exists() or not shutil.which("synctex"):
        return []
    f = p.path(rel)
    r = subprocess.run(
        ["synctex", "view", "-i", f"{line}:{column}:{f}", "-o", p.pdf.name],
        cwd=p.build,
        capture_output=True,
        text=True,
        timeout=30,
    )
    boxes, cur = [], {}
    for ln in r.stdout.splitlines():
        k, _, v = ln.partition(":")
        if k in ("Page", "h", "v", "W", "H"):
            cur[k] = float(v)
            if k == "H":
                # v is the baseline; the box spans from v - H to v
                boxes.append(
                    {"page": int(cur["Page"]), "x": cur["h"], "y": cur["v"] - cur["H"], "w": cur["W"], "h": cur["H"]}
                )
                cur = {}
    return boxes
