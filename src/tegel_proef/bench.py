"""Which model to use for voice edits: run the same edit tasks through each
router alias and score the replies.

The tasks are remarks an author might make about the sample paper (the
``article`` template): spelling, shortening, adding a citation, a caption
change, deleting a sentence, a question that needs no edit. Each is sent
exactly as the editor sends it (span, numbered source window, instruction) and
scored on:

- valid: the reply parsed and every edit applied once (the editor's own rule);
- right: the result passes the task's checks;
- intact: LaTeX commands, citations and labels outside the request survive;
- seconds per reply.

Run it on your own machine with your keys: ``proef bench --router
router.yaml``. Nothing is written to any project.
"""

from __future__ import annotations

import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tegel_proef import latex as lx

from .llm import Complete
from .projects import ProjectStore

Check = Callable[[str, str], bool]  # (old file text, new file text) -> ok


@dataclass
class Task:
    name: str
    file: str
    instruction: str
    quote: str | None = None  # text the author selected
    figure_label: str | None = None  # or: a figure, by its label
    expect_edit: bool = True
    checks: list[Check] = field(default_factory=list)


def _has(s: str) -> Check:
    return lambda old, new: s in new


def _lacks(s: str) -> Check:
    return lambda old, new: s not in new


def _count_same(pattern: str, delta: int = 0) -> Check:
    return lambda old, new: len(re.findall(pattern, new)) == len(re.findall(pattern, old)) + delta


INTRO = "Voice annotation lets an expert name tissues while pointing at them."

TASKS = [
    Task(
        "spelling",
        "sections/anatomy.tex",
        "this should say fibres",
        quote="fibers",
        checks=[_has("fibres"), _lacks("sclerenchyma fibers")],
    ),  # fmt: skip
    Task(
        "agreement",
        "sections/anatomy.tex",
        "this should say fibres, and fix the verb to agree",
        quote="A cap of sclerenchyma fibers sits outside the phloem of most bundles.",
        checks=[_has("fibres sit "), _lacks("fibres sits")],
    ),  # fmt: skip
    Task(
        "shorten",
        "main.tex",
        "make this sentence shorter",
        quote=INTRO,
        checks=[lambda o, n: INTRO not in n and len(n) < len(o), lambda o, n: "voice" in n.lower()],
    ),  # fmt: skip
    Task(
        "cite",
        "sections/anatomy.tex",
        "add a citation to Evert at the end of this sentence",
        quote="separated by a thin cambium",
        checks=[lambda o, n: bool(re.search(r"\\cite\{[^}]*evert", n))],
    ),  # fmt: skip
    Task(
        "expand-acronym",
        "main.tex",
        "spell out micro-CT here as micro computed tomography, keeping the abbreviation in parentheses",
        quote="Micro-CT gives three-dimensional views",
        checks=[lambda o, n: "computed tomography" in n.lower(), _has("CT")],
    ),  # fmt: skip
    Task(
        "american",
        "sections/anatomy.tex",
        "use American spelling here",
        quote="toward the centre",
        checks=[_has("toward the center")],
    ),  # fmt: skip
    Task(
        "delete",
        "main.tex",
        "delete this sentence",
        quote="Ring artifacts\nand drying cracks are not anatomy and are labelled as artifacts.",
        checks=[_lacks("drying cracks"), _has("Volumes were reconstructed"), _has("The field of view")],
    ),  # fmt: skip
    Task(
        "emphasis",
        "sections/anatomy.tex",
        "make this bold instead of italic",
        quote="phloem",
        checks=[lambda o, n: bool(re.search(r"\\textbf\{phloem\}", n))],
    ),  # fmt: skip
    Task(
        "caption",
        "sections/anatomy.tex",
        "this figure needs a scale bar: add 'Scale bar 200 µm.' to the caption",
        figure_label="fig:section",
        checks=[_has("200"), _has("\\label{fig:section}")],
    ),  # fmt: skip
    Task(
        "question",
        "sections/anatomy.tex",
        "is this claim supported by a reference?",
        quote="Under the epidermis lies a band of collenchyma",
        expect_edit=False,
    ),  # fmt: skip
]

# Things a careful edit leaves alone (beyond what the task asks for).
INTACT = [r"\\label\{", r"\\input\{", r"\\includegraphics", r"\\begin\{", r"\\end\{", r"\\section\{"]


def _span(root: Path, t: Task) -> lx.SourceSpan:
    f = root / t.file
    src = f.read_text()
    if t.figure_label:
        for a, b, _ in lx.figure_envs(src):
            if "\\label{" + t.figure_label + "}" in src[a:b]:
                return lx.SourceSpan(
                    str(f), a, b, src.count("\n", 0, a) + 1, src.count("\n", 0, b) + 1, src[a:b], "label", 1.0
                )
        raise LookupError(t.figure_label)
    sp = lx.locate_in(src, t.quote or "", file=str(f))
    if sp is None:
        raise LookupError(t.quote)
    return sp


def run_task(root: Path, t: Task, complete: Complete) -> dict[str, Any]:
    span = _span(root, t)
    src = Path(span.file).read_text()
    t0 = time.time()
    p = lx.propose(src, span, t.instruction, complete, kind="figure" if t.figure_label else "text")
    sec = time.time() - t0
    row: dict[str, Any] = {"task": t.name, "seconds": round(sec, 2), "error": p.error}
    if p.error:
        row.update(valid=False, right=False, intact=None)
        return row
    new = p.new_source
    row["valid"] = True
    if not t.expect_edit:
        row["right"] = not p.edits
        row["intact"] = new == src
        return row
    row["right"] = bool(p.edits) and all(c(src, new) for c in t.checks)
    deleting = t.name == "delete"
    row["intact"] = all(_count_same(pat)(src, new) for pat in INTACT) and (deleting or len(new) > 0.5 * len(src))
    row["diff_lines"] = sum(1 for ln in p.diff.splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))
    return row


def run(complete: Complete, repeats: int = 1, tasks: list[Task] | None = None) -> list[dict[str, Any]]:
    """Every task, ``repeats`` times, each on a fresh copy of the template."""
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        store = ProjectStore(tmp)
        for k in range(repeats):
            root = store.create(f"bench{k}", "article").root
            for t in tasks or TASKS:
                try:
                    rows.append({"repeat": k, **run_task(root, t, complete)})
                except Exception as e:  # noqa: BLE001 - one failing call should not stop the benchmark
                    rows.append({"repeat": k, "task": t.name, "valid": False, "right": False, "intact": None,
                                 "seconds": None, "error": f"{type(e).__name__}: {e}"})  # fmt: skip
    return rows


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    secs = sorted(r["seconds"] for r in rows if r.get("seconds") is not None)
    intact = [r for r in rows if r.get("intact") is not None]
    return {
        "n": n,
        "valid": sum(bool(r.get("valid")) for r in rows) / n if n else 0,
        "right": sum(bool(r.get("right")) for r in rows) / n if n else 0,
        "intact": sum(bool(r["intact"]) for r in intact) / len(intact) if intact else 0,
        "median_s": secs[len(secs) // 2] if secs else None,
        "failed": [f"{r['task']}: {r.get('error') or 'wrong'}" for r in rows if not r.get("right")],
    }
