# ruff: noqa: E501  (graph nodes read better on few lines)
"""``proef provenance``: the paper's whole history as one provenance record.

It walks the paper's git history and joins each version to what is recorded
about it: the commit trailers (Proef-Proposal, Stem-Utterance, Proef-Trail for
voice edits; Review, Proef-Finding, Review-Commit, Accepted-By for changes
taken from an outside session's review), the edit trail (remarks, proposals,
model calls, full-paper passes; from .proef/ on this machine and from Tiled,
where another machine may have added records), and the review folders that
came into the paper (meta, findings, receipts, transcript, decisions).

Out comes a folder that is an RO-Crate (ro-crate-metadata.json, RO-Crate 1.1)
around a provenance graph in the pygrits profile (provenance.jsonld: prov:Plan,
prov:Entity, prov:Activity, Web Annotation quote selectors, content hashes),
validated with pygrits when it is installed. Every change that carries no
recorded reason (typing saved as a save point, a merge, a commit made outside
the editor) is a gap: it is in the graph as an absence entity and listed in
gaps.md, never silently skipped.

The pygrits context (pygrits-context.jsonld, from phzwart/pygrits, BSD 3-Clause)
travels with the crate so the graph expands without a network.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from . import __version__
from .projects import META, Project, _git
from .reviews import trailers

CONTEXT_FILE = Path(__file__).parent / "pygrits-context.jsonld"
GRITS_NS = "https://phzwart.github.io/pygrits/ns#"
# what this export means by each node; its hash is every plan's schema_digest
MAPPING = """proef provenance mapping v1
ent:v-<sha>     a version of the paper (a commit); source = the commit object, sha256 of its bytes
act:c-<sha>     the change that made it: used = parent versions and the evidence; performed_by = who made or accepted it
evi:u-<id>      a spoken or typed remark (quote of the transcript), from the edit trail
ent:p-<id>      a model's proposed edit (derived from the remark), agent = the model alias
ent:f-<review>-<F>  an outside session's finding (inferred, rationale = the finding)
evi:r-<review>-<R>  a receipt: a quote of the paper at a commit, of a cited source, or a computation
act:x-<review>-<F>  a change of the review left by the author (adjudication, with the reason)
ent:pass-<id>   a full-paper pass report, from the version it read
evi:gap-<sha>   a change with no recorded reason (absence: the trail was searched)
"""
_IDCHARS = re.compile(r"[^A-Za-z0-9._:-]")


def _sha256(b: bytes | str) -> str:
    return hashlib.sha256(b.encode() if isinstance(b, str) else b).hexdigest()


def _id(prefix: str, *parts: str) -> str:
    return prefix + ":" + "-".join(_IDCHARS.sub("_", str(x)) for x in parts if x)


def _out(p: Project, *args: str) -> str:
    r = _git(p.root, *args)
    return r.stdout if r.returncode == 0 else ""


def _raw(p: Project, *args: str) -> bytes:
    import subprocess

    r = subprocess.run(["git", *args], cwd=p.root, capture_output=True, timeout=60)
    return r.stdout if r.returncode == 0 else b""


# ---- the records ----------------------------------------------------------------------


def _local_records(p: Project) -> dict[str, dict[str, dict[str, Any]]]:
    from .trail import _local

    out: dict[str, dict[str, dict[str, Any]]] = {}
    for kind in ("annotations", "proposals", "llm", "passes"):
        out[kind] = {str(r.get("id")): r for r in _local(p.root, kind) if r.get("id")}
    return out


def _tiled_records(
    p: Project, uri: str | None, api_key: str | None
) -> tuple[dict[str, dict[str, dict[str, Any]]], str]:
    """Records in Tiled for this paper (keyed by its first commit), and a note on what happened."""
    if not uri:
        return {}, "no Tiled server given: records from this machine only"
    from .ids import paper_key
    from .trail import key_of

    try:
        from tiled.client import from_uri

        c = from_uri(uri, api_key=api_key)
        node = c["proef"]["projects"][key_of(paper_key(p.root))]
    except Exception as e:  # noqa: BLE001 - reported in the crate
        return {}, f"Tiled at {uri} not read: {type(e).__name__}: {e}"[:300]
    out: dict[str, dict[str, dict[str, Any]]] = {}
    n = 0
    for kind in ("annotations", "proposals", "llm", "passes", "reviews"):
        if kind not in node:
            continue
        recs = {}
        for _, child in node[kind].items():
            rec = dict((child.metadata or {}).get("proef") or {})
            if rec.get("id"):
                recs[str(rec["id"])] = rec
                n += 1
        out[kind] = recs
    return out, f"{n} records read from Tiled at {uri}"


# ---- the history ----------------------------------------------------------------------


def history(p: Project) -> list[dict[str, Any]]:
    """Every commit reachable from HEAD, oldest first."""
    out = []
    fmt = "%H%x1f%P%x1f%an <%ae>%x1f%aI%x1f%cn <%ce>%x1f%cI%x1f%B%x1e"
    for rec in _out(p, "log", "--reverse", "--topo-order", f"--format={fmt}", "HEAD").split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, author, atime, committer, ctime, body = (rec.split("\x1f") + [""] * 7)[:7]
        out.append(
            {
                "sha": sha,
                "parents": parents.split(),
                "author": author,
                "time": atime,
                "committer": committer,
                "committed": ctime,
                "message": body.strip(),
                "subject": body.strip().splitlines()[0] if body.strip() else "",
                "trailers": trailers(body),
                "files": [
                    f
                    for f in _out(p, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha).splitlines()
                    if f
                ],
            }
        )
    return out


def _review_folders(p: Project) -> dict[str, dict[str, Any]]:
    """reviews/<id>/ as they are in the paper now (a finished review brought them in)."""
    out: dict[str, dict[str, Any]] = {}
    d = p.root / "reviews"
    if not d.is_dir():
        return out
    for f in sorted(d.iterdir()):
        if not f.is_dir():
            continue

        def load(name: str, default: Any, folder: Path = f) -> Any:
            with contextlib.suppress(OSError, ValueError):
                return json.loads((folder / name).read_text())
            return default

        receipts = []
        with contextlib.suppress(OSError):
            for ln in (f / "receipts.jsonl").read_text().splitlines():
                with contextlib.suppress(ValueError):
                    if ln.strip():
                        receipts.append(json.loads(ln))
        out[f.name] = {
            "meta": load("meta.json", {}),
            "findings": load("findings.json", []),
            "receipts": receipts,
            "decisions": load("decisions.json", {}),
            "has_transcript": (f / "transcript.md").is_file(),
            "agents_md": _out(p, "show", f"{load('meta.json', {}).get('base_commit', 'HEAD')}:AGENTS.md"),
        }
    return out


def _kind(c: dict[str, Any]) -> str:
    t, s = c["trailers"], c["subject"]
    if "Proef-Action" in t:
        return "proef-action"
    if "Review-Commit" in t:
        return "review-change"
    if "Review" in t and "Review-Branch-Head" in t:
        return "review-record"
    if "Proef-Proposal" in t:
        return "voice-edit"
    if len(c["parents"]) > 1:
        return "merge"
    if not c["parents"]:
        return "start"
    if c["parents"] and c["files"] and all(f.startswith(META + "/") for f in c["files"]):
        return "bookkeeping"  # only the editor's own files (.proef/): not a change to the paper
    if s.startswith("Save point"):
        return "save-point"
    if s.startswith(("Undo ", "Restore ")):
        return "undo"
    return "other"


GAP_WHY = {
    "save-point": "typing saved as a save point: the author's own changes, with no remark or proposal behind them",
    "merge": "a merge (a pull from the remote, e.g. a coworker's changes): what the other side did is in its own commits",
    "undo": "an undo or restore made in proef",
    "other": "a commit with no trailers: made outside proef's edit flow (by hand, or by a tool that left no record)",
    "start": "where the history begins: material that entered the paper before its first commit",
}


# ---- the graph -------------------------------------------------------------------------


def build(p: Project, tiled_uri: str | None = None, tiled_api_key: str | None = None) -> dict[str, Any]:
    from . import passes as pa
    from .latex import SYSTEM as EDIT_SYSTEM

    pid = p.paper_id or "unknown"
    commits = history(p)
    local = _local_records(p)
    remote, tiled_note = _tiled_records(p, tiled_uri, tiled_api_key)
    rec: dict[str, dict[str, dict[str, Any]]] = {}
    for kind in ("annotations", "proposals", "llm", "passes", "reviews"):
        rec[kind] = {**remote.get(kind, {}), **local.get(kind, {})}  # this machine's copy wins
    folders = _review_folders(p)
    from . import digest as dg

    digests = dg.covering(p)  # commits made outside proef that a digest of changes on main listed
    schema = _sha256(MAPPING)
    g: dict[str, dict[str, Any]] = {}

    def add(node: dict[str, Any]) -> str:
        g.setdefault(node["@id"], node)
        return node["@id"]

    def plan(pid_: str, name: str, prompt: str, agent: str | None = None) -> str:
        return add({"@id": pid_, "@type": "prov:Plan", "name": name, "prompt_digest": _sha256(prompt),
                    "schema_digest": schema, **({"agent": agent} if agent else {})})  # fmt: skip

    p_author = plan("plan:author", "the author edits the paper (typing, save points, merges)", "author edits directly")
    p_voice = plan(
        "plan:voice-edit",
        "spoken remark, model proposal, the author accepts (proef)",
        EDIT_SYSTEM,
        f"proef {__version__}",
    )
    p_pass = plan(
        "plan:full-paper-pass",
        "full-paper pass: the whole paper to a model with one focus",
        pa.SYSTEM,
        f"proef {__version__}",
    )

    def version(sha: str) -> str:
        return _id("ent", "v", sha[:12])

    outside = add({"@id": "ent:before-history", "@type": "prov:Entity", "plan": p_author, "how": "unknown",
                   "summary": "material that entered the paper before its first commit"})  # fmt: skip
    gaps: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    known = {c["sha"] for c in commits}
    landed: dict[str, str] = {}  # review commit sha -> the commit it landed as

    # full-paper passes, from the version they read (fixes taken from their action items point here)
    pass_nodes: dict[str, str] = {}
    for ps in rec["passes"].values():
        if ps.get("status") != "done" or not ps.get("commit"):
            continue
        full = _out(p, "rev-parse", "--verify", "--quiet", f"{ps['commit']}^{{commit}}").strip()
        if full not in known:
            continue
        report = ps.get("report") or ""
        if not report:
            f = p.root / META / "passes" / f"{ps['id']}.md"
            report = f.read_text(errors="replace") if f.is_file() else ""
        ent = add({"@id": _id("ent", "pass", ps["id"]), "@type": "prov:Entity", "plan": p_pass, "how": "derived",
                   "rationale": (ps.get("prompt") or "")[:2000] or "a full-paper pass", "agent": f"model {ps.get('model') or 'default'}",
                   "summary": f"{ps.get('label')}: report with {len(pa.action_items(report))} action items",
                   "source": {"uri": f"proef:paper/{pid}/pass/{ps['id']}", "sha256": _sha256(report)}})  # fmt: skip
        pass_nodes[str(ps["id"])] = ent
        add({"@id": _id("act", "pass", ps["id"]), "@type": "prov:Activity", "plan": p_pass, "kind": "derivation",
             "used": [version(full)], "generated": [ent], "performed_by": f"model {ps.get('model') or 'default'}",
             "rationale": ps.get("label") or "full-paper pass"})  # fmt: skip

    for c in commits:
        kind = _kind(c)
        t = c["trailers"]
        raw = _raw(p, "cat-file", "commit", c["sha"])
        used = [version(x) for x in c["parents"] if x in known] or [outside]
        which_plan = p_voice if kind == "voice-edit" else p_author
        evidence: list[str] = []
        performer = c["committer"]
        made_by = c["author"]
        row: dict[str, Any] = {
            "commit": c["sha"],
            "time": c["time"],
            "kind": kind,
            "subject": c["subject"],
            "by": made_by,
        }

        if kind == "voice-edit":
            for prop_id in t.get("Proef-Proposal", []):
                pr = rec["proposals"].get(prop_id)
                if not pr:
                    gaps.append(
                        {"commit": c["sha"], "why": f"proposal {prop_id} is named in the commit but in no record"}
                    )
                    continue
                for ann_id in pr.get("annotations") or []:
                    a = rec["annotations"].get(ann_id) or {}
                    words = (
                        (a.get("body") or {}).get("value") or (a.get("stem:utterance") or {}).get("text") or ""
                    ).strip()
                    if not words:
                        continue
                    evidence.append(add({
                        "@id": _id("evi", "u", ann_id), "@type": "prov:Entity", "plan": p_voice, "how": "quote",
                        "agent": made_by,
                        "source": {"uri": f"proef:paper/{pid}/annotation/{ann_id}",
                                   "sha256": _sha256(json.dumps(a, sort_keys=True, default=str))},
                        "target": {"hasSource": f"proef:paper/{pid}/annotation/{ann_id}",
                                   "selector": {"@type": "oa:TextQuoteSelector", "exact": words}},
                    }))  # fmt: skip
                evidence.append(add({
                    "@id": _id("ent", "p", prop_id), "@type": "prov:Entity", "plan": p_voice, "how": "derived",
                    "rationale": (pr.get("instruction") or "a proposed edit").strip()[:2000],
                    "agent": f"model {pr.get('model') or 'unknown'}",
                    "summary": f"proposed edit to {pr.get('file') or 'the paper'}, {pr.get('status')}",
                }))  # fmt: skip
            for tag in t.get("Proef-Pass", []):  # a fix proposed from a full-paper pass's action item
                if tag.split("#")[0] in pass_nodes:
                    evidence.append(pass_nodes[tag.split("#")[0]])
            row["why"] = "; ".join(
                (rec["proposals"].get(x) or {}).get("instruction", "") for x in t.get("Proef-Proposal", [])
            )
            row["by"] = f"proposed by a model, accepted by {performer}"

        elif kind == "review-change":
            rid = (t.get("Review") or [""])[0] or (t.get("Review-Branch") or [""])[0].replace("review/", "")
            which_plan = _review_plan(add, rid, folders, schema)
            landed[(t.get("Review-Commit") or [""])[0]] = c["sha"]
            for fid in t.get("Proef-Finding", []):
                evidence.append(_finding(add, which_plan, rid, fid, folders, pid, p))
            performer = (t.get("Accepted-By") or [performer])[0]
            row["why"] = ", ".join(t.get("Proef-Finding", [])) + f" of review {rid}"
            row["by"] = f"{made_by} (outside session), taken by {performer}"

        elif kind == "review-record":
            rid = t["Review"][0]
            which_plan = _review_plan(add, rid, folders, schema)
            dec = (folders.get(rid) or {}).get("decisions") or {}
            for ch in dec.get("changes", []):
                fnode = (
                    _finding(add, which_plan, rid, ch.get("finding") or "", folders, pid, p)
                    if ch.get("finding")
                    else None
                )
                if ch.get("decision") != "taken" and fnode:
                    add({"@id": _id("act", "x", rid, ch.get("finding") or ch["commit"][:8]), "@type": "prov:Activity",
                         "plan": which_plan, "kind": "adjudication", "used": [fnode],
                         "performed_by": dec.get("decided_by") or made_by,
                         "rationale": f"{ch.get('decision')}: {ch.get('why') or 'no reason given'} (change {ch['commit'][:8]} on the branch)"})  # fmt: skip
                if fnode:
                    evidence.append(fnode)
            row["why"] = dec.get("statement") or c["subject"]

        elif kind == "proef-action":
            row["why"] = "; ".join(t["Proef-Action"])
        elif kind == "bookkeeping":
            row["why"] = "the editor's own files only (.proef/)"

        if kind in GAP_WHY and kind != "start":
            seen = digests.get(c["sha"])
            why_gap = GAP_WHY[kind]
            if seen:  # made outside proef, but listed in a digest of changes on main (and maybe read)
                rd = seen.get("read")
                why_gap += (
                    f"; listed in digest {seen['digest']}"
                    + (", summarised" if seen.get("summarised") else "")
                    + (f", read by {rd['by']}" if rd else ", not marked read")
                )
                row["digest"] = seen
            evidence.append(add({"@id": _id("evi", "gap", c["sha"][:12]), "@type": "prov:Entity", "plan": p_author,
                                 "result": "absent", "agent": made_by,
                                 "summary": f"searched the commit trailers, proposals and reviews for a reason for commit "
                                            f"{c['sha'][:12]} ({c['subject'][:80]}) and found none: {why_gap}"}))  # fmt: skip
            gaps.append({"commit": c["sha"], "time": c["time"], "subject": c["subject"], "by": made_by, "why": why_gap,
                         "files": c["files"], "digest": seen})  # fmt: skip

        add({"@id": version(c["sha"]), "@type": "prov:Entity", "plan": which_plan, "how": "derived",
             "rationale": (c["message"] or "no message")[:4000], "agent": made_by,
             "source": {"uri": f"git:paper/{pid}/commit/{c['sha']}", "sha256": _sha256(raw)}})  # fmt: skip
        add({"@id": _id("act", "c", c["sha"][:12]), "@type": "prov:Activity", "plan": which_plan, "kind": "derivation",
             "used": list(dict.fromkeys(used + evidence)), "generated": [version(c["sha"])], "performed_by": performer,
             "started_at": c["time"], "ended_at": c["committed"], "rationale": c["subject"] or "no message"})  # fmt: skip
        rows.append(row)

    graph = {"@context": "pygrits-context.jsonld", "@graph": list(g.values())}
    return {
        "paper_id": pid,
        "graph": graph,
        "rows": rows,
        "gaps": gaps,
        "records": rec,
        "folders": folders,
        "tiled": tiled_note,
        "head": commits[-1]["sha"] if commits else None,
        "commits": len(commits),
    }


def _review_plan(add: Any, rid: str, folders: dict[str, Any], schema: str) -> str:
    f = folders.get(rid) or {}
    agent = (f.get("meta") or {}).get("agent")
    return str(add({"@id": _id("plan", "review", rid), "@type": "prov:Plan",
                    "name": f"outside session review {rid}, under the AGENTS.md rules",
                    "prompt_digest": _sha256(f.get("agents_md") or ""), "schema_digest": schema,
                    **({"agent": agent} if agent else {})}))  # fmt: skip


def _finding(add: Any, plan_id: str, rid: str, fid: str, folders: dict[str, Any], pid: str, p: Project) -> str:
    f = folders.get(rid) or {}
    meta = f.get("meta") or {}
    agent = meta.get("agent") or "outside session"
    finding: dict[str, Any] = next((x for x in f.get("findings") or [] if x.get("id") == fid), {})
    receipts = {str(r.get("id")): r for r in f.get("receipts") or []}
    checks = {str(r.get("id")): r for r in (f.get("decisions") or {}).get("receipts") or []}
    used = []
    for r_id in finding.get("receipts") or []:
        r = receipts.get(str(r_id))
        if not r:
            continue
        nid = _id("evi", "r", rid, r_id)
        kind = r.get("kind")
        status = (checks.get(str(r_id)) or {}).get("status")
        if kind == "paper" and r.get("file") and r.get("quote"):
            commit = r.get("commit") or meta.get("base_commit") or "HEAD"
            data = _raw(p, "show", f"{commit}:{r['file']}")
            node: dict[str, Any] = {"@id": nid, "@type": "prov:Entity", "plan": plan_id, "how": "quote", "agent": agent,
                    "source": {"uri": f"git:paper/{pid}/commit/{commit}/{r['file']}", "sha256": _sha256(data)},
                    "target": {"hasSource": f"git:paper/{pid}/commit/{commit}/{r['file']}",
                               "selector": {"@type": "oa:TextQuoteSelector", "exact": str(r["quote"])}}}  # fmt: skip
        elif kind == "source":
            node = {"@id": nid, "@type": "prov:Entity", "plan": plan_id, "how": "inferred", "agent": agent,
                    "rationale": f"quoted from {r.get('cite')} ({r.get('where') or 'no place given'}): \"{r.get('quote', '')}\"; "
                                 "the source's bytes are not in the paper's repository"}  # fmt: skip
        else:
            node = {"@id": nid, "@type": "prov:Entity", "plan": plan_id, "how": "derived", "agent": agent,
                    "rationale": f"{r.get('what') or 'a computation'}: {r.get('how') or ''} -> {r.get('result') or ''}".strip()}  # fmt: skip
        used.append(add(node))
        if status and status not in ("found", "cited", "doi", "by hand"):
            add({"@id": _id("act", "check", rid, r_id), "@type": "prov:Activity", "plan": plan_id, "kind": "contradiction",
                 "used": [used[-1]], "performed_by": f"proef {__version__}",
                 "rationale": f"receipt check when the review was finished: {status}"})  # fmt: skip
    fnode = add({"@id": _id("ent", "f", rid, fid), "@type": "prov:Entity", "plan": plan_id, "how": "inferred",
                 "rationale": (finding.get("finding") or f"finding {fid} of review {rid}")[:2000],
                 "summary": (finding.get("suggestion") or "")[:2000] or None, "agent": agent})  # fmt: skip
    if used:
        add({"@id": _id("act", "f", rid, fid), "@type": "prov:Activity", "plan": plan_id, "kind": "support",
             "used": used + [fnode], "performed_by": agent,
             "rationale": f"the receipts of finding {fid}"})  # fmt: skip
    return str(fnode)


def _clean(node: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in node.items() if v is not None}


# ---- the crate -------------------------------------------------------------------------


def validate(graph: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Stamp content hashes and validate with pygrits, when it is installed."""
    try:
        import pygrits
    except ImportError:
        return graph, "not validated: pygrits is not installed (pip install git+https://github.com/phzwart/pygrits)"
    try:
        bundle = pygrits.load(graph)
        pygrits.validate(bundle)
        stamped = pygrits.dump(pygrits.stamp(bundle))
        return stamped, f"valid under pygrits {pygrits.__version__} (profile {GRITS_NS}); content hashes stamped"
    except Exception as e:  # noqa: BLE001 - reported in the crate
        return graph, f"pygrits {getattr(pygrits, '__version__', '?')} found a problem: {type(e).__name__}: {e}"[:1000]


def export(p: Project, out: Path, tiled_uri: str | None = None, tiled_api_key: str | None = None) -> dict[str, Any]:
    b = build(p, tiled_uri, tiled_api_key)
    b["graph"]["@graph"] = [_clean(n) for n in b["graph"]["@graph"]]
    graph, valid = validate(b["graph"])
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}

    def write(name: str, text: str, about: str) -> None:
        f = out / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        files[name] = about

    write("provenance.jsonld", json.dumps(graph, indent=1, ensure_ascii=False) + "\n",
          "the provenance graph, pygrits profile (PROV-O + Web Annotation)")  # fmt: skip
    shutil.copy(CONTEXT_FILE, out / "pygrits-context.jsonld")
    files["pygrits-context.jsonld"] = "the pygrits JSON-LD context (phzwart/pygrits, BSD 3-Clause)"
    write("history.md", _history_md(p, b), "every version of the paper, oldest first, with who made it and why")
    write("gaps.md", _gaps_md(b), "changes with no recorded reason")
    write("records/proposals.json", json.dumps(list(b["records"]["proposals"].values()), indent=1, default=str),
          "the model's proposals and the author's decisions")  # fmt: skip
    write("records/remarks.json", json.dumps(list(b["records"]["annotations"].values()), indent=1, default=str),
          "spoken and typed remarks (transcripts, never audio)")  # fmt: skip
    write("records/model-calls.json", json.dumps([_call_summary(x) for x in b["records"]["llm"].values()], indent=1, default=str),
          "model calls, summarized (the full exchanges stay in the edit trail)")  # fmt: skip
    for ps in b["records"]["passes"].values():
        f = p.root / META / "passes" / f"{ps.get('id')}.md"
        if f.is_file():
            write(f"records/passes/{ps['id']}.md", f.read_text(errors="replace"), f"full-paper pass: {ps.get('label')}")
    for rid in b["folders"]:
        src = p.root / "reviews" / rid
        for f in sorted(src.iterdir()):
            if f.is_file():
                write(f"reviews/{rid}/{f.name}", f.read_text(errors="replace"), f"review {rid}: {f.name}")
    crate = _crate(p, b, files, out, valid)
    (out / "ro-crate-metadata.json").write_text(json.dumps(crate, indent=1, ensure_ascii=False) + "\n")
    return {
        "out": str(out),
        "commits": b["commits"],
        "gaps": len(b["gaps"]),
        "nodes": len(graph["@graph"]),
        "validation": valid,
        "tiled": b["tiled"],
        "head": b["head"],
        "paper_id": b["paper_id"],
    }


def _call_summary(e: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "time", "seconds", "purpose", "alias", "served_by", "usage", "error", "finish_reason")
    return {k: e.get(k) for k in keep}


def _history_md(p: Project, b: dict[str, Any]) -> str:
    lines = [
        f"# History of {p.alias or p.name}",
        "",
        f"Paper id `{b['paper_id']}`, {b['commits']} versions, oldest first.",
        "",
    ]
    for r in b["rows"]:
        lines.append(f"- `{r['commit'][:8]}` {r['time'][:16].replace('T', ' ')} **{r['kind']}**: {r['subject']}")
        lines.append(f"  by {r['by']}" + (f"; why: {r['why']}" if r.get("why") else ""))
    return "\n".join(lines) + "\n"


def _gaps_md(b: dict[str, Any]) -> str:
    if not b["gaps"]:
        return "# Gaps\n\nEvery change has a recorded reason.\n"
    lines = [
        "# Gaps",
        "",
        f"{len(b['gaps'])} changes carry no recorded reason. Each is in the graph as an absence entity.",
        "",
    ]
    for x in b["gaps"]:
        lines.append(f"- `{x['commit'][:8]}` {str(x.get('time', ''))[:16].replace('T', ' ')} {x.get('subject', '')}")
        lines.append(f"  {x['why']}" + (f" (files: {', '.join(x.get('files') or [])[:200]})" if x.get("files") else ""))
    return "\n".join(lines) + "\n"


def _crate(p: Project, b: dict[str, Any], files: dict[str, str], out: Path, valid: str) -> dict[str, Any]:
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    remote = _out(p, "remote", "get-url", "origin").strip()
    from .projects import _shown

    parts = []
    for name, about in sorted(files.items()):
        data = (out / name).read_bytes()
        node: dict[str, Any] = {"@id": name, "@type": "File", "name": name, "description": about,
                                "contentSize": str(len(data)), "sha256": _sha256(data)}  # fmt: skip
        if name.endswith(".jsonld"):
            node["encodingFormat"] = "application/ld+json"
        if name == "provenance.jsonld":
            node["conformsTo"] = {"@id": GRITS_NS}
        parts.append(node)
    who = _out(p, "config", "user.name").strip() or "the author"
    return {
        "@context": "https://w3id.org/ro/crate/1.1/context",
        "@graph": [
            {"@id": "ro-crate-metadata.json", "@type": "CreativeWork",
             "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"}, "about": {"@id": "./"}},
            {"@id": "./", "@type": "Dataset", "name": f"Provenance of {p.alias or p.name}",
             "description": f"How the paper reached version {str(b['head'])[:12]}: every version, who made it and why, "
                            f"the remarks, proposals, outside reviews and receipts behind it, and the {len(b['gaps'])} "
                            f"changes with no recorded reason. {valid}. {b['tiled']}.",
             "identifier": f"git:paper/{b['paper_id']}", "datePublished": now,
             "about": {"@id": "#paper"}, "hasPart": [{"@id": x["@id"]} for x in parts]},
            {"@id": "#paper", "@type": "CreativeWork", "name": p.alias or p.name,
             "identifier": [f"git:paper/{b['paper_id']}"], "version": b["head"],
             **({"url": _shown(remote)} if remote else {})},
            *parts,
            {"@id": "#export", "@type": "CreateAction", "name": "proef provenance export",
             "endTime": now, "instrument": {"@id": "#proef"}, "object": {"@id": "#paper"},
             "result": [{"@id": "provenance.jsonld"}, {"@id": "gaps.md"}], "agent": {"@id": "#exporter"}},
            {"@id": "#proef", "@type": "SoftwareApplication", "name": "proef", "version": __version__,
             "url": "https://github.com/tegelwerk/proef"},
            {"@id": "#exporter", "@type": "Person", "name": who},
        ],
    }  # fmt: skip
