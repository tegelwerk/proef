# ruff: noqa: E501  (the rules read better unbroken)
"""AGENTS.md: the rules for an outside LLM session that works on the paper.

proef writes it into the paper's repository (Versions -> "Rules for outside
LLMs"). Any session (a voice chat, Claude Code, Codex, another assistant) that
clones the repository reads it first: work on a review branch, never on main;
leave a report, findings, receipts and a summarized transcript in
reviews/<id>/; one commit per finding; push the branch and stop. proef then
picks the branch up for close inspection, and the author decides what reaches
main.

The rules sit between two markers, so proef can update its part of the file
and leave anything the author added outside the markers alone. A one-line
CLAUDE.md points to AGENTS.md for sessions that look there first; an existing
CLAUDE.md is left as it is.
"""

from __future__ import annotations

import re
from typing import Any

from .projects import Project

VERSION = 5
BEGIN = f"<!-- proef:agents v{VERSION} begin (written by proef; edit outside these markers) -->"
END = "<!-- proef:agents end -->"
_BLOCK = re.compile(r"<!-- proef:agents v(\d+) begin.*?-->.*?<!-- proef:agents end -->", re.S)

CLAUDE_MD = "Read AGENTS.md before doing anything in this repository: it sets the rules for working on this paper.\n"

RULES = """# Working on this paper: rules for LLM sessions

This repository holds a scientific paper, edited with proef. You may be asked to review it, check it, or propose changes, often while talking with the author. The author inspects everything you leave before any of it reaches `main`. These rules make that inspection possible.

## The paper

- Paper id: `{paper_id}` (the repository's first commit; it names this paper in every record, whatever the folder is called).
- Main file: `{main}`. TeX runs in that file's folder: `latexmk -pdf {main_name}` there (or `pdflatex`, `bibtex`, `pdflatex`, `pdflatex`).
- The author's house style: `proef-style.md`{style_note}. Write in the author's voice; do not add your own style.
- Leave `.proef/` and `.build/` alone: they belong to the editor and never go into git.

## 1. Work on a branch, never on main

- Start from the newest `main`: `git fetch origin && git switch -c review/<YYYY-MM-DD-HHMM>-<topic> origin/main`, with the date and the 24-hour local time the session starts (for example `review/2026-12-15-1430-figure3`), so that branches sorted by name are sorted by time. The topic is a word or two: `consistency`, `mock-review`, `section-3`.
- Commit and push only that branch: `git push -u origin review/<...>`.
- Never commit to `main`, never merge, never force-push, never rewrite history that is already pushed. Opening a pull request is fine, merging it is not.

## 2. Leave a review folder

Everything about the session goes in `reviews/<id>/`, where `<id>` is the branch name without `review/` (for example `reviews/2026-12-15-1430-figure3/`):

**`meta.json`**, written first and completed at the end:

```json
{{"paper_id": "{paper_id}", "review": "<id>", "branch": "review/<id>",
  "base_commit": "<full hash of the main commit you started from>",
  "agent": "<model and tool>", "author": "<the author's name, as they gave it>",
  "started": "<ISO 8601 time>", "ended": "<ISO 8601 time>", "compiled": "<command, or: not compiled>"}}
```

`base_commit` is what every `file:line` and every `paper` receipt refers to, unless a receipt names its own commit.

**`review.md`**, in exactly these sections:

```
## Summary
Three to six sentences: what was looked at, what was found, what was changed.

## Action items
- [ ] `file:line` **What to do**, in one sentence. Why, in one more.
- [ ] `general` **...** (for an item about the whole paper)

## Feedback
Fuller discussion, under ### subheadings.
```

`file:line` uses the paper's paths and line numbers as they are on the branch's starting commit (`main` when you began), for example `{main}:142`. Most important items first. An item already dealt with by one of your commits gets `[x]` and names the commit.

**`findings.json`**: the same findings, one record each:

```json
[{{"id": "F1", "severity": "major", "where": "{main}:142",
   "quote": "the exact words in the paper", "finding": "what is wrong or worth a look",
   "suggestion": "what to do", "status": "open | edited | discussed",
   "commits": ["<sha of the commit that addresses it, if any>"], "receipts": ["R1"]}}]
```

Severity is `major` (would block publication), `minor`, or `note`.

**`receipts.jsonl`**: one line per piece of evidence a finding rests on. A finding with no receipt is an opinion and is marked as one:

```json
{{"id": "R1", "kind": "paper", "file": "{main}", "line": 142, "commit": "<sha>", "quote": "exact text, copied, not paraphrased"}}
{{"id": "R2", "kind": "source", "cite": "<bibtex key or DOI>", "where": "section, page or figure", "quote": "exact text from the source"}}
{{"id": "R3", "kind": "computation", "what": "what was computed", "how": "the command or code", "result": "the number or output"}}
```

Copy quotes exactly: proef checks each `paper` receipt against the file at that commit and flags any that do not match.

**`transcript.md`**: a summarized transcript of the session, kept up as you go, not written at the end. Add an entry at least whenever the author decides something and whenever you commit:

```
### 14:05 author
Wants the rim constant stated once, with the value from Appendix A.
### 14:06 agent
Found three places (main.tex:86, 131, appendix.tex:12); changed 86 and 131. Commit 3f2a9c8 (F1).
### 14:09 author
Keep "beam spot" in the caption of Fig. 2: it is the term the beamline uses. F2 discussed, not edited.
```

Summaries, not a recording: what was asked, decided and done, in a sentence or two each, with the author's decisive words quoted where they matter. Nothing about the author that has nothing to do with the paper. This record is how the author, and later readers, see that the changes were made with the author and not just to the paper.

## 3. One commit per finding

- Each change to the paper is its own commit, small enough to accept or reject alone. Do not mix findings in one commit.
- End each commit message with trailers:

```
Shorten the rim-constant statement to one value

Review: 2026-12-14-consistency
Proef-Finding: F1
Agent: <model and tool, e.g. claude-opus via Claude chat>
Author-Decision: agreed in session | proposed only
```

- `Author-Decision: agreed in session` only when the transcript shows the author agreed to that change; otherwise `proposed only`.
- Commit the review folder (`reviews/<id>/`) in its own commits, as it grows, apart from the commits that change the paper.
- Files a script writes (a trace table, a generated appendix) are marked `linguist-generated` in `.gitattributes`. Regenerate them in a commit of their own, never mixed with a finding's change, and never edit them by hand: proef takes such commits without asking, from the branch's last version of those files, when the author finishes the review.
- Before pushing, compile if you can. Say in `review.md` whether the paper compiled, and with which command.

## 4. What not to do

- No invented citations: a new `\\cite` needs a `source` receipt with a DOI or a bibliography entry that already exists.
- No changes to numbers, data or results unless a receipt shows where the new value comes from.
- proef keeps a ledger of every number in the LaTeX sources and compares the branch against `main`: a number that is lost, changed or new shows up, and the author has to confirm each change that touches one before taking it. So keep each number change in a commit of its own, say in the commit message which number changes and why, and never drop a number while rewording a sentence or a table.
- No reformatting, reflowing or renaming beyond what a finding needs: every changed line is something the author must read.
- No changes outside the paper's sources and `reviews/<id>/`.
- When a request is unclear, ask the author, and note the answer in the transcript.

## 5. When you are done

Push the branch, and tell the author its name and what is in `reviews/<id>/review.md`. Stop there: the author pulls the branch into proef, checks the receipts, accepts or rejects each commit, and merges what is kept into `main`.
"""


def render(p: Project) -> str:
    from pathlib import Path

    has_style = (p.root / "proef-style.md").is_file()
    return RULES.format(
        paper_id=p.paper_id or "(not yet: the repository has no commits)",
        main=p.main,
        main_name=Path(p.main).name,
        style_note="" if has_style else " (when it exists)",
    )


def status(p: Project) -> dict[str, Any]:
    f = p.root / "AGENTS.md"
    if not f.is_file():
        return {"present": False, "current": False, "version": None, "ours": False}
    m = _BLOCK.search(f.read_text(errors="replace"))
    if not m:
        return {"present": True, "current": False, "version": None, "ours": False}
    v = int(m.group(1))
    current = m.group(0) == f"{BEGIN}\n{render(p).strip()}\n{END}"
    return {"present": True, "current": current, "version": v, "ours": True}


def write(p: Project) -> dict[str, Any]:
    """Add or update proef's rules in AGENTS.md (and a pointer in CLAUDE.md), and commit."""
    f = p.root / "AGENTS.md"
    block = f"{BEGIN}\n{render(p).strip()}\n{END}"
    if f.is_file():
        old = f.read_text(errors="replace")
        new = _BLOCK.sub(lambda _: block, old, count=1) if _BLOCK.search(old) else old.rstrip() + "\n\n" + block + "\n"
    else:
        new = block + "\n"
    changed = []
    if not f.is_file() or f.read_text(errors="replace") != new:
        f.write_text(new)
        changed.append("AGENTS.md")
    c = p.root / "CLAUDE.md"
    if not c.exists():
        c.write_text(CLAUDE_MD)
        changed.append("CLAUDE.md")
    commit = None
    if changed:
        commit = p.commit(
            "Rules for LLM sessions: work on a review branch, with receipts and a transcript",
            [
                (
                    "Proef-Action",
                    f"wrote the rules for outside LLM sessions (AGENTS.md v{VERSION}) at the author's request",
                )
            ],
        )
    return {**status(p), "changed": changed, "commit": commit}
