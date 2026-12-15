"""Incoming reviews: branches an outside LLM session pushed under the AGENTS.md rules.

A review branch (review/<id>) carries reviews/<id>/ (meta.json, review.md,
findings.json, receipts.jsonl, transcript.md) and one commit per finding.
proef reads it without checking it out, checks every receipt against the
source, and lets the author take or leave each commit:

- taking a commit applies its change on the current branch as a new commit
  that keeps the session as its author and names where it came from
  (Review-Commit: <sha on the branch>, Review-Branch, Review-Finding), so a
  finding still leads to the change that reached main after the id changed;
- leaving one is recorded with the author's reason, if given;
- finishing brings reviews/<id>/ into the paper with decisions.json (what was
  taken, as which commit, what was left, the receipt checks, the author's own
  closing statement) as one commit by the author.

Decisions are kept in .proef/reviews/<id>.json while the review is open, and the
whole review goes to the Tiled edit trail (kind "reviews").
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from . import numbers as nb
from . import trail
from .passes import action_items
from .projects import META, Conflict, NumbersUnconfirmed, Project, ProjectError, _git

PREFIX = "review/"
_TRAILER = re.compile(r"^([A-Za-z][A-Za-z0-9-]*): (.+)$")


def _out(p: Project, *args: str) -> str:
    r = _git(p.root, *args)
    return r.stdout if r.returncode == 0 else ""


def _ok(p: Project, *args: str) -> bool:
    return _git(p.root, *args).returncode == 0


def fetch(p: Project) -> str | None:
    """Bring the remote's review branches up to date; an error message, or None."""
    if not _ok(p, "remote", "get-url", "origin"):
        return None
    r = _git(
        p.root, "fetch", "-q", "--prune", "origin", f"+refs/heads/{PREFIX}*:refs/remotes/origin/{PREFIX}*", timeout=600
    )
    return None if r.returncode == 0 else (r.stderr.strip().splitlines() or ["fetch failed"])[-1]


def _refs(p: Project) -> dict[str, str]:
    """review id -> the ref to read it from (the local branch wins over the remote one)."""
    out: dict[str, str] = {}
    for line in _out(
        p, "for-each-ref", "--format=%(refname)", f"refs/remotes/origin/{PREFIX}", f"refs/heads/{PREFIX}"
    ).splitlines():
        rid = line.split(PREFIX, 1)[1]
        if line.startswith("refs/heads/") or rid not in out:
            out[rid] = line
    return out


def _ref(p: Project, rid: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", rid):
        raise ProjectError("not a review id")
    ref = _refs(p).get(rid)
    if not ref:
        raise ProjectError(f"no branch {PREFIX}{rid}")
    return ref


def _show(p: Project, ref: str, path: str) -> str | None:
    r = _git(p.root, "show", f"{ref}:{path}")
    return r.stdout if r.returncode == 0 else None


def _state_file(p: Project, rid: str) -> Path:
    return p.root / META / "reviews" / f"{rid}.json"


def _state(p: Project, rid: str) -> dict[str, Any]:
    f = _state_file(p, rid)
    return json.loads(f.read_text()) if f.is_file() else {"decisions": {}, "finished": None}


def _save_state(p: Project, rid: str, s: dict[str, Any]) -> None:
    f = _state_file(p, rid)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(s, indent=1))


def trailers(message: str) -> dict[str, list[str]]:
    """The trailer block at the end of a commit message."""
    block = message.strip().split("\n\n")[-1].splitlines()
    out: dict[str, list[str]] = {}
    if block and all(_TRAILER.match(ln) or ln.startswith(" ") for ln in block):
        for ln in block:
            m = _TRAILER.match(ln)
            if m:
                out.setdefault(m.group(1), []).append(m.group(2).strip())
    return out


def _norm(s: str) -> str:
    return " ".join(s.split())


def check_receipt(p: Project, r: dict[str, Any], base: str | None) -> dict[str, Any]:
    """Whether a receipt's evidence is where it says. Paper receipts are checked
    against the file at their commit (else the review's base) and against the
    current version; source receipts against the bibliography."""
    kind = r.get("kind")
    out: dict[str, Any] = {"id": r.get("id"), "kind": kind}
    if kind == "paper":
        commit = r.get("commit") or base
        quote = _norm(str(r.get("quote") or ""))
        f = str(r.get("file") or "")
        if not (commit and f and quote):
            return {**out, "status": "incomplete", "note": "a paper receipt needs file, quote and a commit"}
        text = _show(p, commit, f)
        if text is None:
            return {**out, "status": "missing", "note": f"{f} is not in commit {commit[:8]}"}
        lines = text.splitlines()
        hit = None
        for n in range(len(lines)):  # the quote may run over several lines: find the line it starts on
            if quote in _norm(" ".join(lines[n : n + 40])) and quote not in _norm(" ".join(lines[n + 1 : n + 41])):
                hit = n + 1
                break
        if hit is None:
            return {**out, "status": "not found", "note": f"the quote is not in {f} at {commit[:8]}"}
        line = int(r.get("line") or 0)
        now = _show(p, "HEAD", f)
        still = now is not None and quote in _norm(now)
        where = "at the line given" if abs(hit - line) <= 3 else f"at line {hit}, not {line}"
        return {**out, "status": "found", "line": hit, "note": where, "still_in_paper": still}
    if kind == "source":
        cite = str(r.get("cite") or "")
        if cite.lower().startswith(("10.", "doi:", "https://doi.org/")):
            return {**out, "status": "doi", "note": "a DOI: open it to check the passage"}
        bibs = " ".join(f.read_text(errors="replace") for f in p.root.rglob("*.bib") if ".proef" not in f.parts)
        if cite and re.search(r"@\w+\s*\{\s*" + re.escape(cite) + r"\s*,", bibs):
            return {**out, "status": "cited", "note": "in the bibliography; the passage itself is not checked"}
        return {**out, "status": "not cited", "note": f"{cite or 'no citation'} is not in the bibliography"}
    if kind == "computation":
        return {**out, "status": "by hand", "note": "a computation: rerun it to check"}
    return {**out, "status": "unknown kind", "note": str(kind)}


def _commits(p: Project, ref: str, base: str, rid: str) -> list[dict[str, Any]]:
    out = []
    for sha in _out(p, "rev-list", "--reverse", "--no-merges", f"{base}..{ref}").split():
        msg = _out(p, "log", "-1", "--format=%B", sha)
        files = [f for f in _out(p, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines() if f]
        own = f"reviews/{rid}/"
        kind = "record" if files and all(f.startswith(own) for f in files) else "paper"
        t = trailers(msg)
        full = (
            _out(p, "show", "--format=", "-U0", sha, "--", *[f for f in files if not f.startswith(own)])
            if kind == "paper"
            else ""
        )
        out.append(
            {
                "sha": sha,
                "subject": msg.strip().splitlines()[0] if msg.strip() else "",
                "message": msg.strip(),
                "author": _out(p, "log", "-1", "--format=%an <%ae>", sha).strip(),
                "time": _out(p, "log", "-1", "--format=%aI", sha).strip(),
                "files": files,
                "kind": kind,  # record: only the review folder; paper: changes the paper
                "finding": next(iter(t.get("Proef-Finding", [])), None),
                "author_decision": next(iter(t.get("Author-Decision", [])), None),
                "trailers": t,
                "diff": _out(p, "show", "--format=", "-U3", sha, "--", *[f for f in files if not f.startswith(own)])[
                    :100000
                ]
                if kind == "paper"
                else "",
                # the number guard: numbers this change adds or removes in the paper's
                # source, and data or code files it changes besides
                "numbers": nb.of_diff(full) if kind == "paper" else None,
            }
        )
    return out


def _jsonl(text: str | None) -> list[dict[str, Any]]:
    out = []
    for ln in (text or "").splitlines():
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except ValueError:
                out.append({"id": None, "kind": "unreadable", "raw": ln[:300]})
    return out


def listing(p: Project) -> list[dict[str, Any]]:
    out = []
    for rid, ref in sorted(_refs(p).items(), reverse=True):
        meta = _loads(_show(p, ref, f"reviews/{rid}/meta.json"), {})
        st = _state(p, rid)
        base = _out(p, "merge-base", "HEAD", ref).strip()
        n = len([c for c in _commits(p, ref, base, rid) if c["kind"] == "paper"]) if base else 0
        out.append(
            {
                "id": rid,
                "ref": ref,
                "agent": meta.get("agent"),
                "started": meta.get("started"),
                "changes": n,
                "decided": len(st["decisions"]),
                "finished": st.get("finished"),
            }
        )
    return out


def _loads(text: str | None, default: Any) -> Any:
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def get(p: Project, rid: str) -> dict[str, Any]:
    ref = _ref(p, rid)
    folder = f"reviews/{rid}"
    meta = _loads(_show(p, ref, f"{folder}/meta.json"), {})
    base = meta.get("base_commit") or _out(p, "merge-base", "HEAD", ref).strip()
    if base and not _ok(p, "cat-file", "-e", f"{base}^{{commit}}"):
        base = _out(p, "merge-base", "HEAD", ref).strip()
    review_md = _show(p, ref, f"{folder}/review.md") or ""
    findings = _loads(_show(p, ref, f"{folder}/findings.json"), [])
    receipts = _jsonl(_show(p, ref, f"{folder}/receipts.jsonl"))
    checks = {str(c["id"]): c for c in (check_receipt(p, r, base) for r in receipts)}
    st = _state(p, rid)
    commits = _commits(p, ref, _out(p, "merge-base", "HEAD", ref).strip() or base, rid)
    for c in commits:
        c["decision"] = st["decisions"].get(c["sha"])
    problems = []
    if meta.get("paper_id") and p.paper_id and meta["paper_id"] != p.paper_id:
        problems.append(f"meta.json names paper {meta['paper_id'][:12]}, this is {p.paper_id[:12]}")
    for f in ("meta.json", "review.md", "findings.json", "receipts.jsonl", "transcript.md"):
        if _show(p, ref, f"{folder}/{f}") is None:
            problems.append(f"{folder}/{f} is missing")
    return {
        "id": rid,
        "ref": ref,
        "head": _out(p, "rev-parse", ref).strip(),
        "base": base,
        "meta": meta,
        "review": review_md,
        "items": action_items(review_md),
        "findings": findings if isinstance(findings, list) else [],
        "receipts": [{**r, "check": checks.get(str(r.get("id")))} for r in receipts],
        "transcript": _show(p, ref, f"{folder}/transcript.md") or "",
        "commits": commits,
        "problems": problems,
        "finished": st.get("finished"),
        # the whole paper's numbers: on the branch against where it started, and what
        # the paper now holds against the branch (after taking changes, should match)
        "numbers": number_ledger(p, base, ref) if base else None,
    }


def tex_at(p: Project, ref: str | None) -> dict[str, str]:
    """The paper's LaTeX sources at a commit (None: as they are on disk now), without
    review folders."""
    out: dict[str, str] = {}
    if ref is None:
        for f in p.root.rglob("*.tex"):
            rel = f.relative_to(p.root).as_posix()
            if not rel.startswith((".proef/", ".build/", "reviews/")):
                out[rel] = f.read_text(errors="replace")
        return out
    for rel in _out(p, "ls-tree", "-r", "--name-only", ref).splitlines():
        if rel.endswith(".tex") and not rel.startswith("reviews/"):
            out[rel] = _show(p, ref, rel) or ""
    return out


def number_ledger(p: Project, old: str | None, new: str | None) -> dict[str, Any]:
    """Every number in the LaTeX sources at two versions, compared."""
    return nb.compare_ledgers(nb.ledger(tex_at(p, old)), nb.ledger(tex_at(p, new)))


def _record(p: Project, rid: str) -> None:
    """The review, with the author's decisions, to the Tiled trail."""
    try:
        r = get(p, rid)
    except ProjectError:
        return
    rec = {k: v for k, v in r.items() if k not in ("commits",)}
    rec["commits"] = [{k: v for k, v in c.items() if k != "diff"} for c in r["commits"]]
    trail.put(p.root, "reviews", [{**rec, "id": rid}])


def _who(p: Project) -> str:
    name = _out(p, "config", "user.name").strip() or "the author"
    mail = _out(p, "config", "user.email").strip()
    return f"{name} <{mail}>" if mail else name


def accept(p: Project, rid: str, sha: str, confirm_numbers: bool = False) -> dict[str, Any]:
    """Apply one commit of the review on the current branch, keeping its origin. A
    change that adds, removes or alters a number, or changes data or code files,
    needs ``confirm_numbers``."""
    ref = _ref(p, rid)
    st = _state(p, rid)
    if st.get("finished"):
        raise ProjectError("this review is finished")
    if sha in st["decisions"]:
        raise ProjectError("already decided")
    base = _out(p, "merge-base", "HEAD", ref).strip()
    c = next((c for c in _commits(p, ref, base, rid) if c["sha"] == sha), None)
    if c is None or c["kind"] != "paper":
        raise ProjectError("not a change to the paper on this review branch")
    n = c["numbers"] or {}
    guarded = bool(n.get("changed"))
    if guarded and not confirm_numbers:
        raise NumbersUnconfirmed(f"this change touches numbers ({nb.summary(n)}): confirm them before taking it")
    p.commit("Save point before taking a review change")
    paths = [f for f in c["files"] if not f.startswith(f"reviews/{rid}/")]
    diff = _out(p, "diff", "--binary", f"{sha}^", sha, "--", *paths)
    r = _git(p.root, "apply", "--3way", "--index", "-", input_text=diff) if diff else None
    if r is not None and r.returncode != 0:
        _git(p.root, "reset", "-q", "--hard", "HEAD")
        raise Conflict(f"this change no longer applies (the lines moved on since the review): {r.stderr.strip()[:300]}")
    msg = c["message"].rstrip()
    add = [f"Review-Commit: {sha}", f"Review-Branch: {PREFIX}{rid}", f"Accepted-By: {_who(p)}"]
    if guarded:
        add.append(f"Numbers-Confirmed: {nb.summary(n)} by {_who(p)}")
    msg += ("\n" if c["trailers"] else "\n\n") + "\n".join(add)
    r2 = _git(p.root, "commit", "-q", "--author", c["author"], "-m", msg)
    if r2.returncode != 0:
        raise ProjectError(r2.stderr.strip() or "nothing to commit: the paper already has this change")
    new = _out(p, "rev-parse", "HEAD").strip()
    st["decisions"][sha] = {"decision": "taken", "at": time.time(), "landed_as": new, "by": _who(p)}
    if guarded:
        st["decisions"][sha]["numbers_confirmed"] = {k: n.get(k) for k in ("removed", "added")}
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)


def reject(p: Project, rid: str, sha: str, why: str = "") -> dict[str, Any]:
    _ref(p, rid)
    st = _state(p, rid)
    if st.get("finished"):
        raise ProjectError("this review is finished")
    st["decisions"][sha] = {"decision": "left", "at": time.time(), "why": why.strip(), "by": _who(p)}
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)


def undecide(p: Project, rid: str, sha: str) -> dict[str, Any]:
    """Take back a "left" decision (a taken change is undone on the Versions page)."""
    st = _state(p, rid)
    d = st["decisions"].get(sha)
    if d and d["decision"] == "left" and not st.get("finished"):
        del st["decisions"][sha]
        _save_state(p, rid, st)
    return get(p, rid)


def finish(p: Project, rid: str, statement: str) -> dict[str, Any]:
    """Bring the review folder into the paper with the decisions, as one commit."""
    r = get(p, rid)
    if r["finished"]:
        raise ProjectError("this review is finished")
    if not statement.strip():
        raise ProjectError("write a closing statement in your own words: it goes into the record")
    st = _state(p, rid)
    p.commit("Save point before finishing a review")
    folder = f"reviews/{rid}"
    if _ok(p, "cat-file", "-e", f"{r['ref']}:{folder}"):
        _git(p.root, "checkout", r["ref"], "--", folder)
    paper_commits = [c for c in r["commits"] if c["kind"] == "paper"]
    decisions = {
        "review": rid,
        "paper_id": p.paper_id,
        "branch": f"{PREFIX}{rid}",
        "branch_head": r["head"],
        "base_commit": r["base"],
        "decided_by": _who(p),
        "decided_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "statement": statement.strip(),
        "changes": [
            {
                "commit": c["sha"],
                "subject": c["subject"],
                "finding": c["finding"],
                "author_decision_in_session": c["author_decision"],
                "decision": (st["decisions"].get(c["sha"]) or {}).get("decision", "not decided"),
                "landed_as": (st["decisions"].get(c["sha"]) or {}).get("landed_as"),
                "why": (st["decisions"].get(c["sha"]) or {}).get("why"),
                "numbers_confirmed": (st["decisions"].get(c["sha"]) or {}).get("numbers_confirmed"),
            }
            for c in paper_commits
        ],
        "receipts": [
            {
                "id": x.get("id"),
                "kind": x.get("kind"),
                **{k: v for k, v in (x.get("check") or {}).items() if k not in ("id", "kind")},
            }
            for x in r["receipts"]
        ],
        "problems": r["problems"],
    }
    d = p.root / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "decisions.json").write_text(json.dumps(decisions, indent=1) + "\n")
    taken = sum(1 for c in decisions["changes"] if c["decision"] == "taken")
    _git(p.root, "add", "--", folder)
    msg = (
        f"Review {rid}: took {taken} of {len(paper_commits)} changes\n\n{statement.strip()}\n\n"
        f"Review: {rid}\nReview-Branch-Head: {r['head']}\nDecided-By: {_who(p)}"
    )
    c = _git(p.root, "commit", "-q", "-m", msg)
    if c.returncode != 0:
        raise ProjectError(c.stderr.strip() or "could not commit the review record")
    st["finished"] = {"at": time.time(), "commit": _out(p, "rev-parse", "HEAD").strip(), "statement": statement.strip()}
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)
