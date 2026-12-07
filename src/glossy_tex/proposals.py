"""From voice annotations to reviewed edits of the project's sources.

The browser sends W3C Web Annotations, one per clause of what was said. Each
target becomes a request:

- text in the PDF (page + quote, with its position): SyncTeX and the quote
  find the source characters (glossy.latex.locate);
- a figure or a box in the PDF: the figure environment through the .aux
  labels, or a source line through SyncTeX;
- a selection in the source editor ("glossy:kind": "source"): the characters
  are known already; the quote is checked against the current file.

The LLM proposes literal replacements inside a window around that span. A
proposal records the file version it was made against. Accepting applies it
only if the edits still apply cleanly to the file as it is now; then the file
is written and committed.
"""

from __future__ import annotations

import difflib
import time
import uuid
from pathlib import Path
from typing import Any

from glossy import latex as lx

from .llm import Complete
from .projects import Conflict, Project, version_of


def _source_request(
    p: Project, target: dict[str, Any], instruction: str, utterance: str
) -> tuple[lx.Request, lx.SourceSpan] | str:
    rel = str(target.get("source") or "")
    try:
        f = p.path(rel)
    except ValueError as e:
        return str(e)
    src = f.read_text(errors="replace")
    pos = next((s for s in target.get("selector", []) if s.get("type") == "TextPositionSelector"), None)
    quote = next((s for s in target.get("selector", []) if s.get("type") == "TextQuoteSelector"), None)
    exact = (quote or {}).get("exact")
    start, end = (pos or {}).get("start"), (pos or {}).get("end")
    if exact and not (start is not None and src[start:end] == exact):
        # the file moved on since the selection: find the quote, nearest the old place
        hits, i = [], src.find(exact)
        while i >= 0:
            hits.append(i)
            i = src.find(exact, i + 1)
        if not hits:
            return f"selected text no longer in {rel}: {exact[:60]!r}"
        start = min(hits, key=lambda i: abs(i - (start or 0)))
        end = start + len(exact)
    if start is None or end is None or end <= start:
        return "source target without a usable selection"
    span = lx.SourceSpan(str(f), start, end, src.count("\n", 0, start) + 1, src.count("\n", 0, end) + 1,
                         src[start:end], "selection", 1.0)  # fmt: skip
    req = lx.Request(instruction, src[start:end], "", "", None, None, {}, "source", None, utterance)
    return req, span


def _requests(p: Project, ann: dict[str, Any]) -> list[tuple[lx.Request | None, lx.SourceSpan | None, str | None]]:
    """(request, span, error) for every target of one annotation."""
    body = ann.get("body") or {}
    instruction = body.get("value", "") if isinstance(body, dict) else str(body)
    utterance = (ann.get("glossy:utterance") or {}).get("text", "")
    targets = ann.get("target") or []
    targets = targets if isinstance(targets, list) else [targets]
    out: list[tuple[lx.Request | None, lx.SourceSpan | None, str | None]] = []
    pdf_targets = []
    for t in targets:
        if t.get("glossy:kind") == "source":
            r = _source_request(p, t, instruction, utterance)
            out.append((None, None, r) if isinstance(r, str) else (r[0], r[1], None))
        else:
            pdf_targets.append(t)
    if pdf_targets:
        one = {**ann, "target": pdf_targets}
        for req in lx.requests_from_annotations([one]):
            out.append((req, None, None))
    return out


def propose_all(
    p: Project, annotations: list[dict[str, Any]], complete: Complete, model: str, context: int = 6
) -> list[dict[str, Any]]:
    """Proposals for a batch of annotations; each is stored and returned."""
    p.add_annotations(annotations)
    props = p.proposals()
    made = []

    # Each proposal is made against the file as it is on disk; proposals are
    # independent, and accepting one re-checks that its edits still apply.
    def read(f: str) -> str:
        return Path(f).read_text(errors="replace")

    for ann in annotations:
        for req, span, err in _requests(p, ann):
            rec: dict[str, Any] = {
                "id": uuid.uuid4().hex[:12],
                "created": time.time(),
                "annotation": ann.get("id"),
                "instruction": req.instruction if req else (ann.get("body") or {}).get("value", ""),
                "utterance": req.utterance if req else "",
                "kind": req.kind if req else None,
                "model": model,
                "status": "failed",
            }
            if err or req is None:
                rec["error"] = err or "no request"
                props[rec["id"]] = rec
                made.append(rec)
                continue
            if span is None:
                span = lx.locate_request(p.root, req, p.pdf if p.pdf.exists() else None, read=read)
            if span is None:
                what = req.quote[:60] if req.quote else f"{req.kind} {req.figure or ''} on page {req.page}"
                rec["error"] = f"could not find this in the sources: {what!r}"
                props[rec["id"]] = rec
                made.append(rec)
                continue
            src = read(span.file)
            prop = lx.propose(
                src, span, req.instruction, complete, context=context, kind=req.kind, utterance=req.utterance
            )
            rec.update(
                {
                    "file": p.rel(span.file),
                    "line_start": span.line_start,
                    "line_end": span.line_end,
                    "span": span.text,
                    "method": span.method,
                    "edits": prop.edits,
                    "note": prop.note,
                    "diff": prop.diff,
                    "base_version": version_of(src),
                    "status": "error" if prop.error else ("pending" if prop.edits else "note"),
                    "error": prop.error,
                }
            )
            props[rec["id"]] = rec
            made.append(rec)
    p.save_proposals(props)
    return made


def _apply(text: str, edits: list[dict[str, str]]) -> str:
    for e in edits:
        n = text.count(e["old"])
        if n != 1:
            raise Conflict(f"edit text now found {n} times in the file: {e['old'][:60]!r}")
        text = text.replace(e["old"], e["new"], 1)
    return text


def accept(p: Project, pid: str) -> dict[str, Any]:
    props = p.proposals()
    rec = props.get(pid)
    if not rec:
        raise KeyError(pid)
    if rec["status"] != "pending":
        raise Conflict(f"proposal is {rec['status']}, not pending")
    current, version = p.read(rec["file"])
    new = _apply(current, rec["edits"])  # also when the file changed elsewhere, as long as each edit is still unique
    p.write(rec["file"], new, version)
    rec["status"] = "accepted"
    rec["accepted"] = time.time()
    rec["applied_diff"] = "".join(
        difflib.unified_diff(current.splitlines(True), new.splitlines(True), f"a/{rec['file']}", f"b/{rec['file']}")
    )
    rec["commit"] = p.commit(f"Voice edit: {rec['instruction'][:70]}")
    props[pid] = rec
    p.save_proposals(props)
    return rec


def reject(p: Project, pid: str) -> dict[str, Any]:
    props = p.proposals()
    rec = props.get(pid)
    if not rec:
        raise KeyError(pid)
    rec["status"] = "rejected"
    props[pid] = rec
    p.save_proposals(props)
    return rec
