"""From voice annotations to reviewed edits of the project's sources.

The browser sends W3C Web Annotations, one per clause of what was said. Each
target becomes a request:

- text in the PDF (page + quote, with its position): SyncTeX and the quote
  find the source characters (tegel_proef.latex.locate);
- a figure or a box in the PDF: the figure environment through the .aux
  labels, or a source line through SyncTeX;
- a selection in the source editor ("stem:kind": "source"): the characters
  are known already; the quote is checked against the current file.

Two more kinds of target are not places: an Inbox item ("stem:kind":
"inbox") is material to write from, and the editor cursor ("stem:kind":
"cursor") is where new text may go. A remark that marked no place names one
("summarize section 2"); regions.py finds it and writes the whole region.
Large selections, summarize/expand/rewrite requests and anything written from
Inbox material take that region path too; small changes stay literal edits.

The LLM proposes literal replacements inside a window around that span. A
proposal records the file version it was made against. Accepting applies it
only if the edits still apply cleanly to the file as it is now; then the file
is written and committed.
"""

from __future__ import annotations

import dataclasses
import difflib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from tegel_proef import latex as lx

from . import inbox, trail
from . import numbers as nb
from . import regions as rg
from . import summaries as sm
from .llm import Complete
from .projects import Conflict, NumbersUnconfirmed, Project, version_of

NOT_PLACES = ("inbox", "cursor")
BIG_SPAN = 1500  # characters: a selection this long is rewritten as a region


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
    utterance = (ann.get("stem:utterance") or {}).get("text", "")
    targets = ann.get("target") or []
    targets = targets if isinstance(targets, list) else [targets]
    out: list[tuple[lx.Request | None, lx.SourceSpan | None, str | None]] = []
    pdf_targets = []
    for t in targets:
        if t.get("stem:kind") in NOT_PLACES:
            continue
        if t.get("stem:kind") == "source":
            r = _source_request(p, t, instruction, utterance)
            out.append((None, None, r) if isinstance(r, str) else (r[0], r[1], None))
        else:
            pdf_targets.append(t)
    if pdf_targets:
        one = {**ann, "target": pdf_targets}
        for req in lx.requests_from_annotations([one]):
            out.append((req, None, None))
    return out


def _locked(fn: Any) -> Any:
    """Decisions read, change and write the proposals file under the project's lock."""
    import functools

    @functools.wraps(fn)
    def run(p: Project, *a: Any, **kw: Any) -> Any:
        with p.lock():
            return fn(p, *a, **kw)

    return run


def _focused(paper: lx.PaperContext | None, focus: str) -> lx.PaperContext | None:
    if not focus:
        return paper
    return dataclasses.replace(paper or lx.PaperContext(), focus=focus)


def _targets(ann: dict[str, Any]) -> list[dict[str, Any]]:
    t = ann.get("target") or []
    return t if isinstance(t, list) else [t]


def _material_ids(p: Project, anns: list[dict[str, Any]], said: str) -> list[str]:
    ids = [
        str(t.get("stem:item") or "")
        for a in anns
        for t in _targets(a)
        if t.get("stem:kind") == "inbox" and t.get("stem:item")
    ]
    return list(dict.fromkeys(ids + inbox.named_in(p, said)))


def _cursor(anns: list[dict[str, Any]]) -> tuple[str, int] | None:
    for a in anns:
        for t in _targets(a):
            if t.get("stem:kind") == "cursor" and t.get("source") is not None:
                return str(t["source"]), int(t.get("stem:position") or 0)
    return None


def _utterance_ids(anns: list[dict[str, Any]]) -> list[str]:
    """The stem utterances behind a remark, as "<session>/<utterance>" when the
    session is known: where its audio and transcript sit in stem's store."""
    out = []
    for a in anns:
        u = a.get("stem:utterance") or {}
        if u.get("id"):
            out.append(f"{u['session']}/{u['id']}" if u.get("session") else str(u["id"]))
    return list(dict.fromkeys(out))


MAX_TRAILER_RECORDS = 20


def trailers(p: Project, recs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Git trailers tying a commit to its proposals, the utterances behind them and
    their records in the Tiled edit trail."""
    out: list[tuple[str, str]] = []
    shown = recs[:MAX_TRAILER_RECORDS]
    out += [("Proef-Proposal", r["id"]) for r in shown]
    out += [("Stem-Utterance", u) for u in dict.fromkeys(u for r in shown for u in r.get("utterances") or [])]
    passes = [r["pass"] for r in shown if r.get("pass")]
    # the full-paper pass and its action item (numbered from 1, as on the page)
    out += [("Proef-Pass", tag) for tag in dict.fromkeys(f"{x['id']}#{int(x['n']) + 1}" for x in passes)]
    out += [("Proef-Trail", uri) for r in shown if (uri := trail.record_uri(p.root, "proposals", r["id"]))]
    out += [("Numbers-Confirmed", nb.summary(r["numbers_confirmed"])) for r in shown if r.get("numbers_confirmed")]
    if len(recs) > len(shown):
        out.append(("Proef-More-Proposals", str(len(recs) - len(shown))))
    return out


def _group_key(ann: dict[str, Any], k: int) -> str:
    """Annotations of one spoken remark share its utterance (one per clause)."""
    u = ann.get("stem:utterance") or {}
    return str(u.get("id") or u.get("text") or ann.get("id") or f"#{k}")


def propose_all(
    p: Project,
    annotations: list[dict[str, Any]],
    complete: Complete,
    model: str,
    context: int = 6,
    paper: lx.PaperContext | None = None,
    route: Complete | None = None,
) -> list[dict[str, Any]]:
    """One proposal per spoken remark, however many clauses and places it has.

    All the places a remark marked in one file go to the model in one request,
    so overlapping requests come back as one edit. A remark that touches several
    files gets one request per file, kept together as the parts of one proposal,
    accepted or rejected as a whole.
    """
    p.add_annotations(annotations)
    props = p.proposals()
    made = []

    def read(f: str) -> str:
        return Path(f).read_text(errors="replace")

    groups: dict[str, list[dict[str, Any]]] = {}
    for k, ann in enumerate(annotations):
        groups.setdefault(_group_key(ann, k), []).append(ann)

    for anns in groups.values():
        utter = next(((a.get("stem:utterance") or {}).get("text") for a in anns if a.get("stem:utterance")), "") or ""
        clauses = [
            (a.get("body") or {}).get("value", "") if isinstance(a.get("body"), dict) else str(a.get("body", ""))
            for a in anns
        ]
        rec: dict[str, Any] = {
            "id": uuid.uuid4().hex[:12],
            "created": time.time(),
            "annotations": [a.get("id") for a in anns],
            "utterances": _utterance_ids(anns),
            "instruction": utter or " ".join(c for c in clauses if c),
            "utterance": utter,
            "clauses": clauses,
            "model": model,
            "status": "failed",
        }
        said = utter or " ".join(c for c in clauses if c)
        op = rg.detect_op(said)
        problems: list[str] = []
        mat_ids = _material_ids(p, anns, said)
        material, mat_names, mat_chars, mat_notes = inbox.render(p, mat_ids, complete) if mat_ids else ("", [], 0, [])
        problems += mat_notes
        paper_g = rg.with_material(paper, material)
        by_file: dict[str, list[lx.Item]] = {}
        kinds: list[str] = []
        for ann in anns:
            for req, span, err in _requests(p, ann):
                if err or req is None:
                    problems.append(err or "no request")
                    continue
                if span is None:
                    span = lx.locate_request(p.root, req, p.pdf if p.pdf.exists() else None, read=read)
                if span is None:
                    what = req.quote[:60] if req.quote else f"{req.kind} {req.figure or ''} on page {req.page}"
                    problems.append(f"could not find this in the sources: {what!r}")
                    continue
                kind = "text" if req.kind == "source" else req.kind
                kinds.append(req.kind)
                by_file.setdefault(span.file, []).append(lx.Item(span, req.instruction, kind))
        rec["kind"] = kinds[0] if len(set(kinds)) == 1 else ("mixed" if kinds else None)
        parts: list[dict[str, Any]] = []
        n_items = sum(len(v) for v in by_file.values())
        first_items = next(iter(by_file.values()), [])
        big = n_items == 1 and (
            len(first_items[0].span.text) > BIG_SPAN
            or (op in ("summarize", "expand", "rewrite") and len(first_items[0].span.text) > 200)
        )
        if by_file and (mat_ids or big):
            # the marked text as a region: written whole, possibly from material
            f, items = next(iter(by_file.items()))
            if len(by_file) > 1:
                problems.append("several files marked; only " + p.rel(f) + " is rewritten")
            whole = lx.combined_span(read(f), [it.span for it in items])
            marked = rg.region_for_span(whole, p, "the marked text")
            where = rg.detect_where(said, op)
            paper_g = _focused(paper_g, sm.focus(p, marked.file, marked.start, marked.end))
            rec["kind"] = "region"
            parts.append(
                rg.propose_region(
                    p,
                    marked,
                    where,
                    op or ("draft" if mat_ids else "edit"),
                    said,
                    complete,
                    paper_g,
                    mat_names,
                    mat_chars,
                )  # fmt: skip
            )
        elif by_file:
            for f, items in by_file.items():
                src = read(f)
                items.sort(key=lambda it: it.span.start)
                calls_before = len(getattr(complete, "calls", []))
                a, b = min(it.span.start for it in items), max(it.span.end for it in items)
                paper_f = _focused(paper_g, sm.focus(p, p.rel(f), a, b))
                prop = lx.propose_multi(src, items, complete, context=context, utterance=utter, paper=paper_f)
                usage = (
                    (getattr(complete, "calls", []) or [None])[-1]
                    if len(getattr(complete, "calls", [])) > calls_before
                    else None
                )
                parts.append(
                    {
                        "file": p.rel(f),
                        "line_start": min(it.span.line_start for it in items),
                        "line_end": max(it.span.line_end for it in items),
                        "span": "\n…\n".join(it.span.text for it in items),
                        "method": ", ".join(sorted({it.span.method for it in items})),
                        "edits": prop.edits,
                        "note": prop.note,
                        "diff": prop.diff,
                        "base_version": version_of(src),
                        "error": prop.error,
                        "usage": usage,
                    }
                )
        else:
            # no place marked: the remark names one, or the cursor, or the router picks
            region = rg.resolve(p, said)
            where = rg.detect_where(said, op)
            cursor = _cursor(anns)
            if region is None and cursor and (mat_ids or re.search(r"\b(here|there)\b", said.lower())):
                region, where = rg.region_at_cursor(p, *cursor), "end"
            if region is None and said.strip():
                region, w2, op2 = rg.plan(p, said, route or complete, cursor, mat_names)
                where, op = (w2 or where), (op or op2)
            if region is None:
                rec["error"] = "; ".join(
                    problems
                    + [
                        "not sure which part of the paper this is about: select text, put the cursor "
                        "there and say “here”, or name it (“section 2”, “the abstract”)"
                    ]
                )
                props[rec["id"]] = rec
                made.append(rec)
                continue
            rec["kind"] = "region"
            op = op or ("draft" if where != "replace" else "edit")
            if not region.label.startswith(("section", "the abstract")):
                # a paragraph or an insertion point: the rest of its section is context
                paper_g = _focused(paper_g, sm.focus(p, region.file, region.start, region.end))
            parts.append(rg.propose_region(p, region, where, op, said, complete, paper_g, mat_names, mat_chars))
        if not parts:
            rec["error"] = "; ".join(problems) or "nothing to edit"
            props[rec["id"]] = rec
            made.append(rec)
            continue
        errors = [f"{pt['file']}: {pt['error']}" for pt in parts if pt["error"]]
        first = parts[0]
        rec.update(
            {
                "parts": parts,
                # the first part's place, for lists and "go to"
                "file": first["file"],
                "line_start": first["line_start"],
                "line_end": first["line_end"],
                "span": first["span"],
                "method": first["method"],
                "region": first.get("region"),
                "op": first.get("op"),
                "where": first.get("where"),
                "material": mat_names,
                "edits": [e for pt in parts for e in pt["edits"]],
                "note": " ".join(pt["note"] for pt in parts if pt["note"]),
                "diff": "".join(pt["diff"] for pt in parts),
                "warnings": problems + [w for pt in parts for w in pt.get("warnings", [])],
                "usage": _sum_usage([pt["usage"] for pt in parts if pt.get("usage")]),
                "error": "; ".join(errors) or None,
                "status": "error" if errors else ("pending" if any(pt["edits"] for pt in parts) else "note"),
            }
        )
        props[rec["id"]] = rec
        made.append(rec)
    p.merge_proposals(made)  # others may have written meanwhile (background suggestions)
    return made


def _sum_usage(us: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not us:
        return None
    keys = ("prompt_tokens", "completion_tokens", "cached_tokens", "cache_write_tokens")
    return {k: sum(int(u.get(k) or 0) for u in us) for k in keys}


def with_numbers(rec: dict[str, Any]) -> dict[str, Any]:
    """A proposal with the numbers its edit adds or removes (the number guard)."""
    if rec.get("status") == "pending" and rec.get("kind") != "flag":
        return {**rec, "numbers": nb.of_proposal(rec)}
    return rec


def _who(p: Project) -> str:
    from .reviews import _who as who

    return who(p)


def _guard(recs: list[dict[str, Any]], confirm_numbers: bool, who: str) -> None:
    """Refuse a change that touches numbers unless the author confirmed them; record
    the confirmation on each proposal that needed it."""
    touched = [(r, nb.of_proposal(r)) for r in recs if r.get("kind") != "flag"]
    touched = [(r, n) for r, n in touched if n["changed"]]
    if touched and not confirm_numbers:
        n = nb.merge([x for _, x in touched])
        raise NumbersUnconfirmed(f"this change touches numbers ({nb.summary(n)}): confirm them before accepting")
    for r, n in touched:
        r["numbers_confirmed"] = {**n, "by": who, "at": time.time()}


@_locked
def accept(p: Project, pid: str, confirm_numbers: bool = False) -> dict[str, Any]:
    """Apply every part of a proposal, or none: each edit must still occur
    exactly once in its file, and no two may overlap. One commit. A proposal that
    adds, removes or alters a number needs ``confirm_numbers``."""
    props = p.proposals()
    rec = props.get(pid)
    if not rec:
        raise KeyError(pid)
    if rec["status"] != "pending":
        raise Conflict(f"proposal is {rec['status']}, not pending")
    _guard([rec], confirm_numbers, _who(p))
    if rec.get("kind") == "flag":  # looked at: nothing to apply, but it counts as kept
        rec.update({"status": "accepted", "accepted": time.time()})
        props[pid] = rec
        p.save_proposals(props)
        count(p, [rec], "accepted")
        return rec
    parts = rec.get("parts") or [{"file": rec["file"], "edits": rec["edits"]}]
    staged = []
    for pt in parts:
        if not pt["edits"]:
            continue
        current, version = p.read(pt["file"])
        new, err = lx.apply_edits(current, pt["edits"])
        if err:
            raise Conflict(
                f"{pt['file']}: {err}; the file has changed since the proposal. Say it again to get a fresh one."
            )
        staged.append((pt["file"], current, version, new))
    for f, _, version, new in staged:
        p.write(f, new, version)
    rec["status"] = "accepted"
    rec["accepted"] = time.time()
    rec["applied_diff"] = "".join(
        "".join(difflib.unified_diff(cur.splitlines(True), new.splitlines(True), f"a/{f}", f"b/{f}"))
        for f, cur, _, new in staged
    )
    swept = rec.get("kind") in ("follow-up", "style-rule", "repeat", "rule")
    rec["commit"] = p.commit(
        rec["instruction"][:80] if swept else f"Voice edit: {rec['instruction'][:70]}", trailers(p, [rec])
    )
    props[pid] = rec
    p.save_proposals(props)
    count(p, [rec], "accepted")
    if rec.get("source"):  # a suggestion's change does not make its section due again
        from . import rules

        rules.mark_checked(p, [pt["file"] for pt in parts])
    return rec


@_locked
def reject(p: Project, pid: str) -> dict[str, Any]:
    props = p.proposals()
    rec = props.get(pid)
    if not rec:
        raise KeyError(pid)
    rec["status"] = "rejected"
    rec["decided"] = time.time()
    props[pid] = rec
    p.save_proposals(props)
    count(p, [rec], "dismissed")
    return rec


SUGGESTED = ("repeat", "follow-up", "style-rule", "rule", "flag")


def count(p: Project, recs: list[dict[str, Any]], outcome: str) -> None:
    """Per source of suggestions, how many were accepted and dismissed: the start of
    learning which sources earn their place."""
    recs = [r for r in recs if r.get("source")]
    if not recs:
        return
    from . import rules

    rules.record(p, recs, outcome)
    f = p.root / ".proef" / "suggestion_stats.json"
    stats = json.loads(f.read_text()) if f.exists() else {}
    for r in recs:
        row = stats.setdefault(r["source"], {"accepted": 0, "dismissed": 0})
        row[outcome] = row.get(outcome, 0) + 1
    f.write_text(json.dumps(stats, indent=1))


def stats(p: Project) -> dict[str, Any]:
    f = p.root / ".proef" / "suggestion_stats.json"
    return json.loads(f.read_text()) if f.exists() else {}


@_locked
def accept_group(p: Project, group: str, confirm_numbers: bool = False) -> dict[str, Any]:
    """Every pending suggestion of one group (all repeats of one change), in one commit.
    Places whose text has changed since are left pending, with the reason."""
    props = p.proposals()
    members = [r for r in props.values() if r.get("group") == group and r["status"] == "pending"]
    if not members:
        raise KeyError(group)
    _guard(members, confirm_numbers, _who(p))
    texts: dict[str, tuple[str, str]] = {}
    done, failed = [], []
    by_file: dict[str, list[dict[str, Any]]] = {}
    for r in members:
        by_file.setdefault(r.get("file") or "", []).append(r)
    for rel, rs in by_file.items():
        cur, version = p.read(rel)
        exact = all(pt.get("at") and pt.get("base_version") == version for r in rs for pt in r.get("parts") or [])
        if exact:
            # the file is as it was when suggested: replace at the recorded places, last first,
            # so neighbouring places cannot get in each other's way
            spots = sorted(((pt["at"], r) for r in rs for pt in r["parts"]), key=lambda x: -x[0][0])
            new, last = cur, len(cur) + 1
            for (i, j, b), r in spots:
                if j > last:  # overlapping places: keep the later one only
                    failed.append(r)
                    continue
                new, last = new[:i] + b + new[j:], i
                done.append(r)
            texts[rel] = (new, version)
            continue
        # the file moved on: each edit must still occur exactly once, applied in turn
        for r in sorted(rs, key=lambda r: r.get("line_start") or 0):
            nxt, err = lx.apply_edits(cur, [e for pt in r.get("parts") or [] for e in pt["edits"]])
            if err:
                r.setdefault("warnings", []).append(f"not applied with its group: {err}")
                failed.append(r)
                continue
            cur = nxt
            done.append(r)
        texts[rel] = (cur, version)
    if not done:
        raise Conflict("none of the suggestions still applies; the text has changed")
    for f, (new, version) in texts.items():
        p.write(f, new, version)
    label = members[0].get("group_label") or group
    commit = p.commit(
        f"{members[0].get('source', 'suggestions').capitalize()}: {label} ({len(done)} places)", trailers(p, done)
    )
    now = time.time()
    for r in done:
        r.update({"status": "accepted", "accepted": now, "commit": commit})
        props[r["id"]] = r
    for r in failed:
        props[r["id"]] = r
    p.save_proposals(props)
    count(p, done, "accepted")
    from . import rules

    rules.mark_checked(p, list(texts))
    return {"group": group, "accepted": len(done), "left": len(failed), "commit": commit}


@_locked
def reject_group(p: Project, group: str) -> dict[str, Any]:
    props = p.proposals()
    members = [r for r in props.values() if r.get("group") == group and r["status"] == "pending"]
    now = time.time()
    for r in members:
        r.update({"status": "rejected", "decided": now})
        props[r["id"]] = r
    p.save_proposals(props)
    count(p, members, "dismissed")
    return {"group": group, "dismissed": len(members)}


@_locked
def mark_undone(p: Project, commits: list[str]) -> list[dict[str, Any]]:
    """Proposals whose accepted change was rolled back: status "undone". An undone
    suggestion counts as dismissed, so its source and rule learn from it."""
    full = [c for c in commits if c]
    if not full:
        return []
    props = p.proposals()
    hit = []
    for r in props.values():
        c = r.get("commit") or ""
        if r.get("status") == "accepted" and c and any(x.startswith(c) or c.startswith(x) for x in full):
            r.update({"status": "undone", "undone": time.time()})
            hit.append(r)
    if hit:
        p.save_proposals(props)
        count(p, [r for r in hit if r.get("source")], "dismissed")
    return hit
