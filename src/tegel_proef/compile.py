# ruff: noqa: E501  (log patterns read better unbroken)
"""Compile a project with the local TeX installation, and SyncTeX both ways.

latexmk runs pdflatex and BibTeX (or biber) as often as needed. Shell escape
is off. Output goes to .build/ inside the project, with SyncTeX data, so a
point in the PDF maps back to source and a source line maps to the PDF.
Without latexmk, pdflatex and bibtex are run in the usual order.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from tegel_proef.latex import synctex_edit

from .projects import Project

_locks: dict[str, threading.Lock] = {}
FILE_LINE = re.compile(r"^(?P<file>[^\s:][^:]*?\.(?:tex|sty|cls|bbl)):(?P<line>\d+): (?P<msg>.+)$")
WARNING = re.compile(r"^(?:LaTeX|Package \w+|Class \w+) Warning: (?P<msg>.+?)(?: on input line (?P<line>\d+))?\.?$")


def tools() -> dict[str, bool]:
    return {t: bool(shutil.which(t)) for t in ("latexmk", "pdflatex", "bibtex", "biber", "synctex")}


def workdir(p: Project) -> Path:
    """TeX runs in the main file's folder, as latexmk or make would there: a class,
    style, .bst or \\input next to main.tex (jsr-paper/iucr.cls) is found."""
    return (p.root / p.main).parent


def _env(p: Project) -> dict[str, str]:
    """... and the project root is searched too, for files named from the root."""
    root = str(p.root.resolve())
    env = dict(os.environ)
    for var in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
        # a trailing separator keeps TeX's own search path after ours
        env[var] = os.pathsep.join([".", root, env.get(var, "")])
    return env


def _commands(p: Project) -> list[list[str]]:
    main = Path(p.main).name
    out = os.path.relpath(p.build, workdir(p))
    if shutil.which("latexmk"):
        return [["latexmk", "-pdf", "-synctex=1", "-interaction=nonstopmode", "-file-line-error",
                 "-no-shell-escape", f"-outdir={out}", main]]  # fmt: skip
    tex = ["pdflatex", "-synctex=1", "-interaction=nonstopmode", "-file-line-error", "-no-shell-escape",
           f"-output-directory={out}", main]  # fmt: skip
    cmds = [tex]
    if BIBFILES.search((p.root / p.main).read_text(errors="replace")):
        cmds.append(["bibtex", str(Path(out) / Path(main).stem)])
    return cmds + [tex, tex]


# \bibliography{refs}, or the IUCr class's \referencelist[refs]
BIBFILES = re.compile(r"\\(?:bibliography\{([^}]*)\}|referencelist\[([^\]]*)\])")
BOX = re.compile(
    r"^(?P<kind>Overfull|Underfull) \\[hv]box (?P<what>\([^)]*\))?.*? (?:at lines? (?P<line>\d+)(?:--(?P<end>\d+))?|has occurred while \\output is active)"
)
KEY = re.compile(r"(?P<what>Citation|Reference) [`'‘](?P<key>[^'’]+)['’]")
_OPEN_CLOSE = re.compile(r"\((?P<path>[^\s()]*)|\)")


def _problem_id(*parts: Any) -> str:
    import hashlib

    return hashlib.sha1("|".join(str(x) for x in parts).encode()).hexdigest()[:10]


def parse_log(log: str, root: Path, base: Path | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Errors (with file and line, from -file-line-error) and warnings. TeX names no file
    for a warning, so the file is the innermost project .tex file open at that point of
    the log (TeX writes "(./file.tex" when it opens a file and ")" when it closes it).
    Each problem has an id, a kind and, for undefined citations and references, the key."""
    errors, warnings = [], []
    lines = log.splitlines()
    stack: list[str] = []

    where = (base or root).resolve()  # the folder TeX ran in: log paths are relative to it

    def rel_of(f: str) -> str:
        rel = f[2:] if f.startswith("./") else f
        with contextlib.suppress(ValueError):
            rel = str((where / f).resolve().relative_to(root.resolve()))
        return rel

    def current() -> str | None:
        for f in reversed(stack):
            if f.endswith(".tex") and (root / rel_of(f)).is_file():
                return rel_of(f)
        return None

    for k, ln in enumerate(lines):
        if ln.startswith("!pdfTeX error:"):  # fatal, with no file:line; TeX wraps the log at 79
            text = ln
            for x in lines[k + 1 : k + 4]:
                if not x.strip() or x.startswith(" ==>"):
                    break
                text += x
            msg = re.sub(r"^!pdfTeX error:\s*(?:pdflatex\s*)?", "", text).strip()
            src, line = current(), None
            fm = re.search(r"\(file ([^)]+)\)", msg)
            if fm and src:  # the line that names the file, for a figure
                name = Path(fm.group(1)).name
                for n, txt in enumerate((root / src).read_text(errors="replace").splitlines(), 1):
                    if name in txt:
                        line = n
                        break
            errors.append(
                {
                    "id": _problem_id("e", src, line, msg),
                    "kind": "error",
                    "file": src,
                    "line": line,
                    "message": msg,
                    "context": "",
                    "log": text,
                }  # fmt: skip
            )
            continue
        m = FILE_LINE.match(ln)
        if m:
            rel = rel_of(m.group("file"))
            # the next lines carry the context ("l.12 \foo" and the rest of the message)
            ctx = " ".join(x.strip() for x in lines[k + 1 : k + 3] if x.strip().startswith("l."))
            more_lines = []
            for x in lines[k + 1 : k + 8]:
                if not x.strip():
                    break
                more_lines.append(x.rstrip())
            more = "\n".join(more_lines)
            errors.append(
                {
                    "id": _problem_id("e", rel, m.group("line"), m.group("msg")),
                    "kind": "error",
                    "file": rel,
                    "line": int(m.group("line")),
                    "message": m.group("msg"),
                    "context": ctx,
                    "log": more,
                }  # fmt: skip
            )
            continue
        w = WARNING.match(ln.strip())
        if w:
            msg = w.group("msg")
            # a warning's text can run on to the next line
            if not w.group("line") and k + 1 < len(lines) and "input line" in lines[k + 1]:
                msg = (msg + " " + lines[k + 1].strip()).rstrip(".")
                w2 = re.search(r"input line (\d+)", lines[k + 1])
                line = int(w2.group(1)) if w2 else None
            else:
                line = int(w.group("line")) if w.group("line") else None
            msg = re.sub(r"\s*on input line \d+\.?$", "", msg)
            row = {
                "id": _problem_id("w", current(), line, msg),
                "kind": "warning",
                "file": current(),
                "line": line,
                "message": msg,
            }
            km = KEY.search(msg)
            if km:
                row.update({"key": km.group("key"), "key_kind": km.group("what").lower()})
            warnings.append(row)
        b = BOX.match(ln.strip())
        if b and b.group("line"):
            msg = f"{b.group('kind')} box {b.group('what') or ''}".strip()
            line = int(b.group("line"))
            warnings.append(
                {
                    "id": _problem_id("b", current(), line, msg),
                    "kind": "box",
                    "file": current(),
                    "line": line,
                    "line_end": int(b.group("end") or line),
                    "message": msg,
                }  # fmt: skip
            )
        for t in _OPEN_CLOSE.finditer(ln):
            if t.group(0) == ")":
                if stack:
                    stack.pop()
            else:
                stack.append(t.group("path"))
    return errors, warnings


PNG = b"\x89PNG\r\n\x1a\n"
MAGIC = {".png": [PNG], ".pdf": [b"%PDF"], ".jpg": [b"\xff\xd8\xff"], ".jpeg": [b"\xff\xd8\xff"]}
GRAPHIC = re.compile(
    r"(?:Cannot determine size of graphic in|File `|\(file)\s*(?P<path>[^\s'`)]+?\.(?:png|pdf|jpe?g|eps))"
)


def _file_trouble(path: Path) -> str | None:
    """Why a file TeX could not use might be unusable: empty, or not what its name says
    (a cloud-storage placeholder, a Git LFS pointer, an export that failed)."""
    if not path.is_file():
        return None
    size = path.stat().st_size
    if size == 0:
        return "is empty (0 bytes)"
    head = path.open("rb").read(64)
    if head.startswith(b"version https://git-lfs"):
        return "is a Git LFS pointer, not the file itself (run git lfs pull)"
    magic = MAGIC.get(path.suffix.lower())
    if magic and not any(head.startswith(m) for m in magic):
        return f"is not a valid {path.suffix[1:].upper()} file ({size} bytes)"
    return None


def _explain(p: Project, errors: list[dict[str, Any]]) -> None:
    """Add the likely cause to errors about figures that exist but cannot be read."""
    for e in errors:
        m = GRAPHIC.search(e.get("message", "") + " " + e.get("log", ""))
        if not m:
            continue
        for base in (workdir(p), p.root):
            why = _file_trouble(base / m.group("path"))
            if why:
                e["message"] += f" -- {m.group('path')} {why}"
                break


BLG_FATAL = re.compile(
    r"^(I couldn't open (?:database|style) file .*|I found no (?:\\bibdata|\\bibstyle|database files).*"
    r"|I was expecting .*|Illegal, .*|.*---line (\d+) of file (\S+).*)$"
)


def bibtex_problems(p: Project) -> list[dict[str, Any]]:
    """Errors from bibtex's own log (.blg), which the LaTeX log does not show, and
    bibliography files that hold no entries."""
    out: list[dict[str, Any]] = []
    main = (p.root / p.main).read_text(errors="replace") if (p.root / p.main).is_file() else ""
    for m in BIBFILES.finditer(main):
        for name in (n.strip() for n in (m.group(1) or m.group(2)).split(",") if n.strip()):
            bib = workdir(p) / (name if name.endswith(".bib") else name + ".bib")
            if not bib.is_file():
                bib = p.root / bib.name
            if bib.is_file() and "@" not in bib.read_text(errors="replace"):
                rel = p.rel(bib)
                why = _file_trouble(bib) or "has no entries"
                msg = f"bibliography {rel} {why}: every citation stays undefined"
                out.append({"id": _problem_id("b", rel, msg), "kind": "error", "file": rel, "line": 1, "message": msg})
    blg = p.build / (Path(p.main).stem + ".blg")
    if blg.is_file():
        lines = blg.read_text(errors="replace").splitlines()
        for k, ln in enumerate(lines):
            f = BLG_FATAL.match(ln.strip())
            if not f:
                continue
            msg, file, line = ln.strip(), None, None
            if f.group(2):  # "---line 12 of file references.bib": the message is the line before
                msg = (lines[k - 1].strip() + " " if k else "") + ln.strip()
                line = int(f.group(2))
                cand = workdir(p) / f.group(3)
                with contextlib.suppress(ValueError):
                    file = p.rel(cand) if cand.is_file() else None
            out.append(
                {
                    "id": _problem_id("b", file, line, msg),
                    "kind": "error",
                    "file": file,
                    "line": line,
                    "message": f"bibtex: {msg}",
                }  # fmt: skip
            )
    return out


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
                r = subprocess.run(
                    cmd, cwd=workdir(p), env=_env(p), capture_output=True, text=True, errors="replace", timeout=timeout
                )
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
        errors, warnings = parse_log(log, p.root, workdir(p))
        _explain(p, errors)
        errors += bibtex_problems(p)
        # a fresh PDF, or latexmk found it up to date (nothing changed) and succeeded
        pdf_ok = p.pdf.exists() and (p.pdf.stat().st_mtime >= t0 - 1 or code == 0)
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
        errors="replace",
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
