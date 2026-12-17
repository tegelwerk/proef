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
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from . import generated as gen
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


IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")


def _file_changes(p: Project, sha: str, own: str) -> list[dict[str, Any]]:
    """The files a commit changes, with how: added, modified, deleted; binary or text;
    an image shows as before and after pictures."""
    status = {}
    for ln in _out(p, "diff-tree", "--no-commit-id", "-r", "--name-status", sha).splitlines():
        parts = ln.split("\t")
        if len(parts) >= 2:
            status[parts[-1]] = {"A": "added", "D": "deleted"}.get(parts[0][:1], "modified")
    counts = {}
    for ln in _out(p, "diff-tree", "--no-commit-id", "-r", "--numstat", sha).splitlines():
        parts = ln.split("\t")
        if len(parts) == 3:
            counts[parts[2]] = (parts[0], parts[1])
    out = []
    for path, how in status.items():
        if path.startswith(own):
            continue
        add, rem = counts.get(path, ("0", "0"))
        binary = add == "-"
        out.append(
            {
                "path": path,
                "change": how,
                "binary": binary,
                "image": path.lower().endswith(IMAGES),
                "lines": None if binary else {"added": int(add or 0), "removed": int(rem or 0)},
            }
        )
    return out


def _relate(commits: list[dict[str, Any]]) -> None:
    """Tell apart changes that look alike: each change that touches a file an earlier
    change on the branch touched builds on that one (it is not a repeat of it), and
    changes under one finding are numbered within it."""
    last: dict[str, str] = {}
    per_finding: dict[str, list[dict[str, Any]]] = {}
    for c in commits:
        if c["kind"] != "paper":
            continue
        via: dict[str, list[str]] = {}
        for f in [f for f in c["changes"] if not f.get("generated")]:
            if f["path"] in last:
                via.setdefault(last[f["path"]], []).append(f["path"])
        # the earlier change each file was last touched by, and through which files
        c["builds_on"] = [{"sha": sha, "files": files} for sha, files in via.items()]
        for f in [f for f in c["changes"] if not f.get("generated")]:
            last[f["path"]] = c["sha"]
        if c["finding"]:
            per_finding.setdefault(c["finding"], []).append(c)
    for group in per_finding.values():
        for i, c in enumerate(group, 1):
            c["finding_part"] = {"n": i, "of": len(group)} if len(group) > 1 else None


def chain(commits: list[dict[str, Any]], sha: str, decisions: dict[str, Any]) -> list[dict[str, Any]]:
    """The earlier changes on the branch that a change needs and the paper does not have:
    every change before it, not taken, that touches one of its files, and so on for
    theirs. Taken together, in branch order, they and the change make the branch's
    text of those files. Empty when the change stands on what the paper has."""
    paper = [c for c in commits if c["kind"] == "paper"]
    idx = next((i for i, c in enumerate(paper) if c["sha"] == sha), None)
    if idx is None:
        return []
    files = {f["path"] for f in paper[idx]["changes"] if not f.get("generated")}
    need: dict[str, dict[str, Any]] = {}
    grew = True
    while grew:
        grew = False
        for c in paper[:idx]:
            if c["sha"] in need or (decisions.get(c["sha"]) or {}).get("decision") == "taken":
                continue
            mine = {f["path"] for f in c["changes"] if not f.get("generated")}
            if mine & files:
                need[c["sha"]] = c
                files |= mine
                grew = True
    return [c for c in paper[:idx] if c["sha"] in need]


def _paper_paths(c: dict[str, Any], rid: str) -> list[str]:
    """The files a change applies: the paper's, without the review folder and without
    generated files (those come at Finish, from the branch's last version)."""
    made = set(c.get("generated_files") or [])
    return [f for f in c["files"] if not f.startswith(f"reviews/{rid}/") and f not in made]


def in_paper(p: Project, c: dict[str, Any], rid: str) -> bool:
    """Whether the paper already holds what this change makes (its change undoes cleanly
    on HEAD): taken before, or made on main by someone else."""
    diff = _out(p, "diff", "--binary", f"{c['sha']}^", c["sha"], "--", *_paper_paths(c, rid))
    if not diff:
        return True
    r = subprocess.run(["git", "apply", "--reverse", "--check", "-"], cwd=p.root, input=diff.encode(),
                       capture_output=True, timeout=60)  # fmt: skip
    return r.returncode == 0


def _applies(p: Project, seq: list[dict[str, Any]], rid: str) -> tuple[bool, str]:
    """Whether these changes, each its own diff, in this order, apply to the paper as it
    is (HEAD). Tried in a scratch index: the files and the real index are not touched."""
    tmp = p.root / META / f"scratch-index-{os.getpid()}"
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp)}
    try:
        subprocess.run(["git", "read-tree", "HEAD"], cwd=p.root, env=env, capture_output=True, check=True, timeout=60)
        for c in seq:
            diff = _out(p, "diff", "--binary", f"{c['sha']}^", c["sha"], "--", *_paper_paths(c, rid))
            if not diff:
                continue
            r = subprocess.run(
                ["git", "apply", "--3way", "--cached", "-"], cwd=p.root, env=env, input=diff.encode(),
                capture_output=True, timeout=60,
            )  # fmt: skip
            if r.returncode != 0:
                return False, r.stderr.decode(errors="replace")
        return True, ""
    finally:
        tmp.unlink(missing_ok=True)


_NEEDS_CACHE: dict[tuple[str, ...], list[str] | None] = {}


def needs(
    p: Project, commits: list[dict[str, Any]], sha: str, decisions: dict[str, Any], rid: str
) -> list[dict[str, Any]] | None:
    """The fewest earlier changes, not in the paper, without which this change does not
    apply: [] when it applies alone; None when it does not apply even with all of them
    (the paper itself moved on). Found by trying, in a scratch index."""
    cands = chain(commits, sha, decisions)
    if not cands:
        return []
    head = _out(p, "rev-parse", "HEAD").strip()
    taken = sorted(k for k, v in decisions.items() if v.get("decision") == "taken")
    key = (head, sha, *taken)
    if key not in _NEEDS_CACHE:
        me = next(c for c in commits if c["sha"] == sha)
        order = {c["sha"]: i for i, c in enumerate(commits)}
        ok, _ = _applies(p, [me], rid)
        found: list[str] | None = []
        if not ok:
            chosen: list[dict[str, Any]] = []
            for c in reversed(cands):  # nearest first
                chosen.append(c)
                seq = sorted(chosen, key=lambda x: order[x["sha"]])
                if _applies(p, [*seq, me], rid)[0]:
                    # drop any that turn out not to be needed
                    for x in list(seq):
                        trial = [y for y in seq if y is not x]
                        if _applies(p, [*trial, me], rid)[0]:
                            seq = trial
                    found = [x["sha"] for x in seq]
                    break
            else:
                found = None
        if len(_NEEDS_CACHE) > 2000:
            _NEEDS_CACHE.clear()
        _NEEDS_CACHE[key] = found
    got = _NEEDS_CACHE[key]
    if got is None:
        return None
    by = {c["sha"]: c for c in commits}
    return [by[x] for x in got]


class NeedsEarlier(Conflict):
    """A change does not apply alone: it builds on earlier changes the paper does not have."""

    def __init__(self, msg: str, earlier: list[dict[str, Any]]) -> None:
        super().__init__(msg)
        self.earlier = earlier


def _commits(p: Project, ref: str, base: str, rid: str) -> list[dict[str, Any]]:
    out = []
    is_gen = gen.matcher(p, ref)  # generated files, as the branch marks them
    for sha in _out(p, "rev-list", "--reverse", "--no-merges", f"{base}..{ref}").split():
        msg = _out(p, "log", "-1", "--format=%B", sha)
        files = [f for f in _out(p, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines() if f]
        own = f"reviews/{rid}/"
        kind = "record" if files and all(f.startswith(own) for f in files) else "paper"
        t = trailers(msg)
        mine = [f for f in files if not f.startswith(own)]
        made = [f for f in mine if is_gen(f)]
        written = [f for f in mine if not is_gen(f)]
        # numbers in generated files are derived: the guard looks at the rest
        full = _out(p, "show", "--format=", "-U0", sha, "--", *written) if kind == "paper" and written else ""
        generated = kind == "paper" and bool(made) and not written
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
                # the change as shown: generated files only when nothing else changed
                "diff": _out(p, "show", "--format=", "-U3", sha, "--", *(written or made))[:100000]
                if kind == "paper"
                else "",
                # the number guard: numbers this change adds or removes in the paper's
                # source, and data or code files it changes besides
                "numbers": nb.of_diff(full) if kind == "paper" else None,
                "changes": _file_changes(p, sha, own) if kind == "paper" else [],
                "builds_on": [],
                "finding_part": None,
                # touches only generated files: taken at Finish from the branch's last
                # version of them, without asking
                "generated": generated,
                "generated_files": made,
                "generated_summary": "; ".join(
                    f"{m.rsplit('/', 1)[-1]}: {gen.summary(_out(p, 'show', '--format=', '-U0', sha, '--', m))}"
                    for m in made
                )
                if made and kind == "paper"
                else None,
            }
        )
        fcs: list[dict[str, Any]] = out[-1]["changes"]  # type: ignore[assignment]
        for fc in fcs:
            fc["generated"] = is_gen(fc["path"])
    _relate(out)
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
    for rid, ref in _refs(p).items():
        meta = _loads(_show(p, ref, f"reviews/{rid}/meta.json"), {})
        st = _state(p, rid)
        base = _out(p, "merge-base", "HEAD", ref).strip()
        shas = (
            [c["sha"] for c in _commits(p, ref, base, rid) if c["kind"] == "paper" and not c["generated"]]
            if base
            else []
        )
        n = len(shas)
        out.append(
            {
                "id": rid,
                "ref": ref,
                "agent": meta.get("agent"),
                "started": meta.get("started"),
                "changes": n,
                "decided": len([s for s in shas if s in st["decisions"]]),
                "open": len([s for s in shas if s not in st["decisions"]]),
                "finished": st.get("finished"),
                "time": _out(p, "log", "-1", "--format=%cI", ref).strip(),  # the branch's last commit
            }
        )
    # newest first: by the branch's last commit, then by name (review/<date>-<time>-<topic>)
    out.sort(key=lambda r: (r["time"], r["id"]), reverse=True)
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
    for c in commits:
        c["needs"] = []
        c["applies"] = True
        c["in_paper"] = False
        if c["kind"] == "paper" and not c["decision"] and not c["generated"]:
            c["in_paper"] = in_paper(p, c, rid)  # the paper has it already: nothing to take
        if c["kind"] == "paper" and not c["decision"] and c["builds_on"] and not c["in_paper"]:
            # the earlier changes (open or left) without which it does not apply
            got = needs(p, commits, c["sha"], st["decisions"], rid)
            if got is None:
                c["applies"] = False  # not even with them: the paper moved on
            else:
                c["needs"] = [
                    {"sha": e["sha"], "subject": e["subject"], "decision": (e["decision"] or {}).get("decision")}
                    for e in got
                ]
    # an open change that does not apply, overwritten later by a change the paper has
    # (taken, or there already): its text is superseded, nothing to take
    later: dict[str, set[str]] = {}
    for c in commits:
        for b in c.get("builds_on") or []:
            later.setdefault(b["sha"], set()).add(c["sha"])
    by_sha = {c["sha"]: c for c in commits}

    def has(x: dict[str, Any]) -> bool:
        return bool(x.get("in_paper")) or (x.get("decision") or {}).get("decision") == "taken"

    for c in commits:
        c["superseded_by"] = None
        if c["kind"] != "paper" or c["decision"] or c["in_paper"] or c["generated"]:
            continue
        if c["applies"] and not c["needs"] and _applies(p, [c], rid)[0]:
            continue
        seen: set[str] = set()
        todo = list(later.get(c["sha"], ()))
        while todo:
            x = todo.pop(0)
            if x not in seen:
                seen.add(x)
                todo += list(later.get(x, ()))
        mine = {f["path"] for f in c["changes"]}
        found = [by_sha[x] for x in seen if has(by_sha[x])]
        if found:
            # the one sharing most of its files (an image counts double), then the earliest
            order = {x["sha"]: i for i, x in enumerate(commits)}

            def score(x: dict[str, Any], mine: set[str] = mine, order: dict[str, int] = order) -> tuple[int, int]:
                shared = [f for f in x["changes"] if f["path"] in mine]
                return (-sum(2 if f["image"] else 1 for f in shared), order[x["sha"]])

            c["superseded_by"] = min(found, key=score)["sha"]
            c["applies"] = False
    everything = [c for c in commits if c["kind"] == "paper"]
    paper = [c for c in everything if not c["generated"]]  # generated-only changes need no decision
    open_ = [{"sha": c["sha"], "subject": c["subject"], "finding": c["finding"]} for c in paper if not c["decision"]]
    generated_pending = [
        {"sha": c["sha"], "subject": c["subject"], "summary": c["generated_summary"]}
        for c in everything
        if c["generated"] and not c["decision"]
    ]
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
        "finishes": st.get("finishes", []),
        "open": open_,
        "counts": {
            "changes": len(paper),
            "open": len(open_),
            "taken": sum(1 for c in paper if (c["decision"] or {}).get("decision") == "taken"),
            "left": sum(1 for c in paper if (c["decision"] or {}).get("decision") == "left"),
        },
        "followups": [x for x in _refs(p) if x.startswith(f"{rid}-rest")],
        "generated_pending": generated_pending,  # taken at Finish, without asking
        "generated_files": sorted({f for c in everything for f in c["generated_files"]}),
        # files the branch changed whose content on main is not what the branch ends with
        "branch_vs_main": branch_vs_main(p, ref, paper),
        # the whole paper's numbers: on the branch against where it started, and what
        # the paper now holds against the branch (after taking changes, should match)
        "numbers": number_ledger(p, base, ref) if base else None,
    }


def _blob(p: Project, ref: str, path: str) -> str | None:
    r = _git(p.root, "rev-parse", "-q", "--verify", f"{ref}:{path}")
    return r.stdout.strip() if r.returncode == 0 else None


def branch_vs_main(p: Project, ref: str, paper: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For each file the review's changes touch: whether main (HEAD) now holds what the
    branch ends with, and if not, which changes on that file were not taken."""
    out = []
    files: dict[str, list[dict[str, Any]]] = {}
    for c in paper:
        for f in c.get("changes", []):
            if not f.get("generated"):
                files.setdefault(f["path"], []).append(c)
    for path, cs in files.items():
        if _blob(p, ref, path) == _blob(p, "HEAD", path):
            continue
        out.append(
            {
                "path": path,
                "not_taken": [
                    {"sha": c["sha"], "subject": c["subject"], "decision": (c.get("decision") or {}).get("decision")}
                    for c in cs
                    if (c.get("decision") or {}).get("decision") != "taken"
                ],
            }
        )
    return out


def blob(p: Project, rid: str, sha: str, path: str, side: str) -> tuple[bytes, str]:
    """A file of one review change, before or after it (for image thumbnails)."""
    ref = _ref(p, rid)
    base = _out(p, "merge-base", "HEAD", ref).strip()
    c = next((c for c in _commits(p, ref, base, rid) if c["sha"] == sha), None)
    if c is None or not any(f["path"] == path for f in c["changes"]):
        raise ProjectError("not a file of this change")
    if not path.lower().endswith(IMAGES):
        raise ProjectError("only images are shown")
    at = f"{sha}^" if side == "before" else sha
    r = subprocess.run(["git", "cat-file", "blob", f"{at}:{path}"], cwd=p.root, capture_output=True, timeout=30)
    if r.returncode != 0:
        raise ProjectError(f"{path} does not exist {side} this change")
    ext = path.lower().rsplit(".", 1)[-1]
    kind = {"svg": "image/svg+xml", "jpg": "image/jpeg"}.get(ext, f"image/{ext}")
    return r.stdout, kind


def tex_at(p: Project, ref: str | None, is_gen: Any = None) -> dict[str, str]:
    """The paper's LaTeX sources at a commit (None: as they are on disk now), without
    review folders and generated files (their numbers are derived)."""
    out: dict[str, str] = {}
    is_gen = is_gen or gen.matcher(p, ref)
    if ref is None:
        for f in p.root.rglob("*.tex"):
            rel = f.relative_to(p.root).as_posix()
            if not rel.startswith((".proef/", ".build/", "reviews/")) and not is_gen(rel):
                out[rel] = f.read_text(errors="replace")
        return out
    for rel in _out(p, "ls-tree", "-r", "--name-only", ref).splitlines():
        if rel.endswith(".tex") and not rel.startswith("reviews/") and not is_gen(rel):
            out[rel] = _show(p, ref, rel) or ""
    return out


def number_ledger(p: Project, old: str | None, new: str | None) -> dict[str, Any]:
    """Every number in the LaTeX sources at two versions, compared."""
    # one rule for both sides: a file marked generated at either version is left out
    m_old, m_new = gen.matcher(p, old), gen.matcher(p, new)

    def is_gen(path: str) -> bool:
        return m_old(path) or m_new(path)

    return nb.compare_ledgers(nb.ledger(tex_at(p, old, is_gen)), nb.ledger(tex_at(p, new, is_gen)))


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


def take_generated(p: Project, rid: str, r: dict[str, Any]) -> dict[str, Any] | None:
    """Bring the review's generated files into the paper as the branch ends, in one
    commit, and record its generated-only changes as taken automatically. A derived
    file is wanted in its last version, not change by change; if changes to the paper
    were left out, the note says the generated files may need regenerating."""
    files = r["generated_files"]
    if not files:
        return None
    ref = r["ref"]
    pending = [c for c in r["commits"] if c["kind"] == "paper" and c["generated"] and not c["decision"]]
    for path in files:
        if _ok(p, "cat-file", "-e", f"{ref}:{path}"):
            _git(p.root, "checkout", ref, "--", path)
        else:
            _git(p.root, "rm", "-q", "--ignore-unmatch", "--", path)
    staged = _out(p, "diff", "--cached", "--name-only").split()
    left = [c for c in r["commits"] if c["kind"] == "paper" and not c["generated"] and
            (c["decision"] or {}).get("decision") != "taken"]  # fmt: skip
    note: dict[str, Any] = {
        "files": files,
        "from": r["head"],
        "changes": [c["sha"] for c in pending],
        "changed": staged,
        "warning": (
            f"{len(left)} change(s) of the review were not taken; the generated files are from the branch's end "
            "and may need regenerating"
        )
        if left
        else None,
    }
    landed = None
    if staged:
        lines = [f"  {pth}: {gen.summary(_out(p, 'diff', '--cached', '-U0', '--', pth))}" for pth in staged]
        msg = (
            f"Generated files from review {rid}, as the branch ends\n\n"
            "Taken automatically: written by a script, marked linguist-generated.\n"
            + "\n".join(lines)
            + "\n\n"
            + "\n".join(f"Review-Commit: {c['sha']}" for c in pending)
            + ("\n" if pending else "")
            + f"Review-Branch: {PREFIX}{rid}\nReview-Branch-Head: {r['head']}\nTaken-Automatically: generated files"
        )
        rc = _git(p.root, "commit", "-q", "-m", msg)
        if rc.returncode != 0:
            raise ProjectError(rc.stderr.strip() or "could not commit the generated files")
        landed = _out(p, "rev-parse", "HEAD").strip()
    note["landed_as"] = landed
    st = _state(p, rid)
    for c in pending:
        st["decisions"][c["sha"]] = {
            "decision": "taken",
            "auto": "generated",
            "landed_as": landed,
            "already": landed is None,
            "at": time.time(),
            "by": "proef (generated files)",
        }
    _save_state(p, rid, st)
    return note


def accept(p: Project, rid: str, sha: str, confirm_numbers: bool = False, with_earlier: bool = False) -> dict[str, Any]:
    """Apply one commit of the review on the current branch, keeping its origin. A
    change that adds, removes or alters a number needs ``confirm_numbers``.

    A change written on top of earlier changes to the same lines does not apply to a
    paper that lacks them; that is refused with NeedsEarlier, naming them. With
    ``with_earlier`` the change is taken together with every earlier change it builds
    on that the paper does not have (open or left): one commit that brings the
    branch's text of those files, with each change named, and each recorded as taken."""
    ref = _ref(p, rid)
    st = _state(p, rid)
    if st.get("finished"):
        raise ProjectError("this review is finished")
    if sha in st["decisions"] and st["decisions"][sha].get("decision") == "taken":
        raise ProjectError("already taken")
    if sha in st["decisions"] and not with_earlier:
        raise ProjectError("already decided: take back the decision first")
    base = _out(p, "merge-base", "HEAD", ref).strip()
    commits = _commits(p, ref, base, rid)
    c = next((c for c in commits if c["sha"] == sha), None)
    if c is None or c["kind"] != "paper":
        raise ProjectError("not a change to the paper on this review branch")
    if c["generated"]:
        raise ProjectError("this change touches only generated files: they are taken at Finish, without asking")
    if in_paper(p, c, rid):
        raise ProjectError("the paper already has this change: nothing to take. Mark it as in the paper, or leave it.")
    earlier: list[dict[str, Any]] = []
    if with_earlier:
        got = needs(p, commits, sha, st["decisions"], rid)
        if got is None:
            raise Conflict(
                "the paper's text of these files has changed since the review was written: this change does not "
                "apply, even with the earlier changes of the review"
            )
        earlier = got
    group = [*earlier, c]
    n = nb.merge([x["numbers"] or {"removed": [], "added": []} for x in group]) if earlier else (c["numbers"] or {})
    guarded = bool(n.get("changed"))
    if guarded and not confirm_numbers:
        raise NumbersUnconfirmed(f"this change touches numbers ({nb.summary(n)}): confirm them before taking it")
    p.commit("Save point before taking a review change")
    for x in group:  # each change its own diff, in branch order
        diff = _out(p, "diff", "--binary", f"{x['sha']}^", x["sha"], "--", *_paper_paths(x, rid))
        r = _git(p.root, "apply", "--3way", "--index", "-", input_text=diff) if diff else None
        if r is None or r.returncode == 0:
            continue
        _git(p.root, "reset", "-q", "--hard", "HEAD")
        found = needs(p, commits, sha, st["decisions"], rid) if not with_earlier else None
        if found:
            names = "; ".join(f"{e['sha'][:8]} {e['subject']}" for e in found)
            raise NeedsEarlier(
                f"this change was written on top of {len(found)} earlier change{'s' if len(found) > 1 else ''} "
                f"to the same lines that the paper does not have ({names}). "
                "Take it together with them to get the branch's final text.",
                found,
            )
        raise Conflict(
            "the paper's text of these files has changed since the review was written, so this change no longer "
            f"applies as it stands: {r.stderr.strip()[:300]}"
        )
    msg = c["message"].rstrip()
    if earlier:
        listed = "\n".join(f"  {e['sha'][:8]} {e['subject']}" for e in earlier)
        head, _, rest = msg.partition("\n")
        msg = (
            head
            + f"\n\nTaken together with the earlier changes it builds on:\n{listed}\n"
            + (rest and "\n" + rest.strip())
        )
        msg = msg.rstrip()
    add = [f"Review-Commit: {x['sha']}" for x in group]
    add += [f"Review-Branch: {PREFIX}{rid}", f"Accepted-By: {_who(p)}"]
    if guarded:
        add.append(f"Numbers-Confirmed: {nb.summary(n)} by {_who(p)}")
    msg += ("\n" if c["trailers"] and not earlier else "\n\n") + "\n".join(add)
    r2 = _git(p.root, "commit", "-q", "--author", c["author"], "-m", msg)
    if r2.returncode != 0:
        _git(p.root, "reset", "-q", "--hard", "HEAD")
        raise ProjectError("the paper already has this change: nothing to take (mark it left, or it is in already)")
    new = _out(p, "rev-parse", "HEAD").strip()
    for x in group:
        prior = st["decisions"].get(x["sha"])
        st["decisions"][x["sha"]] = {"decision": "taken", "at": time.time(), "landed_as": new, "by": _who(p)}
        if x["sha"] != sha:
            st["decisions"][x["sha"]]["with"] = sha  # taken as part of a later change
            if prior:
                st["decisions"][x["sha"]]["was"] = prior.get("decision")
    if guarded:
        st["decisions"][sha]["numbers_confirmed"] = {k: n.get(k) for k in ("removed", "added")}
    if earlier:
        st["decisions"][sha]["together_with"] = [x["sha"] for x in earlier]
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


class OpenChanges(ProjectError):
    """Finishing would leave changes undecided, and the author did not choose that."""


def finish(p: Project, rid: str, statement: str, leave_open: bool = False) -> dict[str, Any]:
    """Bring the review folder into the paper with the decisions, as one commit. While
    any change is undecided this is refused, unless the author chose ``leave_open``:
    then those changes are recorded as left open at finish, by the author."""
    r = get(p, rid)
    if r["finished"]:
        raise ProjectError("this review is finished")
    if not statement.strip():
        raise ProjectError("write a closing statement in your own words: it goes into the record")
    if r["open"] and not leave_open:
        names = "; ".join(f"{o['sha'][:8]} {o['subject']}" for o in r["open"][:10])
        raise OpenChanges(
            f"{len(r['open'])} of {r['counts']['changes']} changes are still open: {names}. "
            "Take or leave them, or finish with them open on purpose."
        )
    st = _state(p, rid)
    p.commit("Save point before finishing a review")
    gen_note = take_generated(p, rid, r)
    if gen_note:
        st = _state(p, rid)
        r = get(p, rid)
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
                # only ever "not decided" when the author chose to finish with it open
                **({"left_open_at_finish": True} if c["sha"] not in st["decisions"] else {}),
            }
            for c in paper_commits
        ],
        "branch_vs_main": r["branch_vs_main"],
        "generated": gen_note,  # generated files taken automatically, from the branch's end
        "reopened": len(st.get("finishes", [])),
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
    gen_shas = {c["sha"] for c in paper_commits if c.get("generated")}
    for c in decisions["changes"]:
        if c["commit"] in gen_shas:
            c["generated"] = True  # taken automatically: written by a script
    taken = sum(1 for c in decisions["changes"] if c["decision"] == "taken" and c["commit"] not in gen_shas)
    decided = len(paper_commits) - len(gen_shas)
    also = ", and the generated files" if gen_note and gen_note.get("landed_as") else ""
    left_open = [c for c in decisions["changes"] if c["decision"] == "not decided"]
    _git(p.root, "add", "--", folder)
    again = " (reopened)" if st.get("finishes") else ""
    msg = (
        f"Review {rid}: took {taken} of {decided} changes{also}{again}\n\n{statement.strip()}\n\n"
        + (
            "Finished with these open, on purpose:\n"
            + "\n".join(f"  {c['commit'][:8]} {c['subject']}" for c in left_open)
            + "\n\n"
            if left_open
            else ""
        )
        + f"Review: {rid}\nReview-Branch-Head: {r['head']}\nDecided-By: {_who(p)}"
    )
    c = _git(p.root, "commit", "-q", "-m", msg)
    if c.returncode != 0:
        raise ProjectError(c.stderr.strip() or "could not commit the review record")
    st["finished"] = {"at": time.time(), "commit": _out(p, "rev-parse", "HEAD").strip(), "statement": statement.strip()}
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)


def take_remaining(p: Project, rid: str, confirm_numbers: bool = False) -> dict[str, Any]:
    """Take every open change in branch order, for an author who agrees with the whole
    branch. Stops at the first change that no longer applies, or that changes numbers
    not yet confirmed, and says which; what was taken before it stays taken."""
    r = get(p, rid)
    if r["finished"]:
        raise ProjectError("this review is finished")
    taken: list[str] = []
    stopped = None
    flags = {c["sha"]: c for c in r["commits"]}
    for o in r["open"]:
        try:
            x = flags.get(o["sha"]) or {}
            if x.get("in_paper") or x.get("superseded_by"):
                already(p, rid, o["sha"])
            else:
                accept(p, rid, o["sha"], confirm_numbers)
            taken.append(o["sha"])
        except NumbersUnconfirmed as e:
            stopped = {"sha": o["sha"], "subject": o["subject"], "why": "numbers", "message": str(e)}
            break
        except NeedsEarlier as e:
            stopped = {"sha": o["sha"], "subject": o["subject"], "why": "needs_earlier", "message": str(e)}
            break
        except Conflict as e:
            stopped = {"sha": o["sha"], "subject": o["subject"], "why": "conflict", "message": str(e)}
            break
        except ProjectError as e:
            stopped = {"sha": o["sha"], "subject": o["subject"], "why": "error", "message": str(e)}
            break
    out = get(p, rid)
    out["took_now"] = taken
    out["stopped"] = stopped
    return out


def reopen(p: Project, rid: str) -> dict[str, Any]:
    """Open a finished review again, to decide the changes left open (or change a
    "left"). Its earlier finish stays in the paper's history; finishing again writes
    the record anew."""
    _ref(p, rid)
    st = _state(p, rid)
    if not st.get("finished"):
        raise ProjectError("this review is not finished")
    st.setdefault("finishes", []).append(st["finished"])
    st["finished"] = None
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)


def follow_up(p: Project, rid: str) -> dict[str, Any]:
    """A new review branch, from the paper as it is now, that offers only the changes
    of this review that were not taken (left, or not decided), in their order."""
    r = get(p, rid)
    rest = [c for c in r["commits"] if c["kind"] == "paper" and (c["decision"] or {}).get("decision") != "taken"]
    if not rest:
        raise ProjectError("every change of this review was taken")
    n = 1
    while f"{rid}-rest{n}" in _refs(p):
        n += 1
    new = f"{rid}-rest{n}"
    head = _out(p, "rev-parse", "HEAD").strip()
    wt = p.root / META / "worktrees" / new
    if wt.exists():
        _git(p.root, "worktree", "remove", "--force", str(wt))
    r0 = _git(p.root, "worktree", "add", "-q", "-b", f"{PREFIX}{new}", str(wt), head)
    if r0.returncode != 0:
        raise ProjectError(r0.stderr.strip() or "could not start the follow-up branch")
    skipped: list[dict[str, Any]] = []
    try:
        folder = wt / "reviews" / new
        folder.mkdir(parents=True, exist_ok=True)
        meta = {
            **{k: v for k, v in r["meta"].items() if k in ("paper_id", "agent", "author", "main_file")},
            "review": new,
            "branch": f"{PREFIX}{new}",
            "base_commit": head,
            "follows": rid,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (folder / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
        items = "\n".join(f"- [ ] `general` **{c['subject']}** ({c['sha'][:8]} on {PREFIX}{rid})" for c in rest)
        (folder / "review.md").write_text(
            f"## Summary\nThe changes of review {rid} that were not taken, offered again.\n\n"
            f"## Action items\n{items}\n\n## Feedback\nSee review {rid}.\n"
        )
        (folder / "findings.json").write_text(json.dumps(r["findings"], indent=1) + "\n")
        (folder / "receipts.jsonl").write_text(
            "".join(json.dumps({k: v for k, v in x.items() if k != "check"}) + "\n" for x in r["receipts"])
        )
        (folder / "transcript.md").write_text(f"Follow-up of review {rid}, made by proef; no session.\n")
        _git(wt, "add", "--", f"reviews/{new}")
        _git(wt, "commit", "-q", "-m", f"Review folder: follow-up of {rid}")
        for c in rest:
            paths = [f["path"] for f in c["changes"]]
            diff = _out(p, "diff", "--binary", f"{c['sha']}^", c["sha"], "--", *paths)
            a = _git(wt, "apply", "--3way", "--index", "-", input_text=diff)
            if a.returncode != 0:
                _git(wt, "reset", "-q", "--hard", "HEAD")
                skipped.append({"sha": c["sha"], "subject": c["subject"], "why": a.stderr.strip()[:300]})
                continue
            msg = (
                c["message"].rstrip()
                + ("\n" if c["trailers"] else "\n\n")
                + f"Review-Commit: {c['sha']}\nFollows-Review: {rid}"
            )
            _git(wt, "commit", "-q", "--author", c["author"], "-m", msg)
    finally:
        _git(p.root, "worktree", "remove", "--force", str(wt))
    out = get(p, new)
    out["skipped"] = skipped
    return out


def already(p: Project, rid: str, sha: str) -> dict[str, Any]:
    """Record a change as in the paper without taking it: the paper has its text already
    (taken before, made on main), or a later change the paper has overwrote it."""
    ref = _ref(p, rid)
    st = _state(p, rid)
    if st.get("finished"):
        raise ProjectError("this review is finished")
    r = get(p, rid)
    c = next((c for c in r["commits"] if c["sha"] == sha and c["kind"] == "paper"), None)
    if c is None:
        raise ProjectError("not a change to the paper on this review branch")
    if not (c.get("in_paper") or c.get("superseded_by")):
        raise ProjectError("the paper does not have this change: take it or leave it")
    st["decisions"][sha] = {
        "decision": "taken",
        "already": True,  # nothing applied: the paper had it
        "superseded_by": c.get("superseded_by"),
        "landed_as": None,
        "at": time.time(),
        "by": _who(p),
        "head": _out(p, "rev-parse", "HEAD").strip(),
    }
    del ref
    _save_state(p, rid, st)
    _record(p, rid)
    return get(p, rid)
