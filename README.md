# proef

*proef*, from the Dutch *drukproef*: the printer's proof an author checks and signs before printing. Part of [tegelwerk](https://github.com/tegelwerk); formerly GLOSSY TeX (the `editor/` folder of phzwart/glossy). Push-to-talk comes from [tegelwerk/stem](https://github.com/tegelwerk/stem).

A Finch-based editor for LaTeX projects. Compiles with your local TeX. Select text or point at it in the PDF (or select in the source), hold a key and say what should change. stem transcribes the remark and links it to what you meant, and a LiteLLM router sends it to a model. The model proposes an edit, which you review as a diff and accept into a git commit.

```
 browser (:5180)
   ├─ /       the dashboard (Finch app)
   ├─ /api    the editor: projects, files, latexmk/bibtex, SyncTeX, proposals, LiteLLM router
   └─ /stem   ──► stem serve (:8443)  push-to-talk: transcription, linking, clauses ──► Tiled (:8000)
```

The browser talks to one address, so there is no cross-origin setup.

## Install and run

```bash
pip install "proefwerk[mac]"      # Apple silicon; on the Spark or any Linux: "proefwerk[linux]"
proef check                       # says what is still missing (see the table below)
proef up --router cborg           # or --router example (edit a copy for your own keys), or mock
```

`proef up` starts Tiled, stem and the editor, opens the browser at http://127.0.0.1:5180, and stops everything on Ctrl-C. With `--router cborg` the key comes from `CBORG_API_KEY` or `~/.cborg_api_key`. `proef up --help` lists the rest: `--mock-speech` to type remarks instead of speaking, `--no-tiled`, ports, and where projects and data live (`~/proef-projects`, `~/stem-data`, the same places `start_all.sh` uses).

proef is published on PyPI as `proefwerk` and stem as `stemwerk` (`proef` and `stem` were taken); the commands are `proef` and `stem`.

### What you need

Always install with the extra for your machine, `[mac]` or `[linux]`: without it there is no speech engine, and stem cannot hear you. `proef check` reports each line of this table.

| Needed for | What | macOS (Apple silicon) | Linux (the Spark, workstations) |
|---|---|---|---|
| everything | Python 3.11 or newer | conda/mamba, or python.org | conda, or the system Python in a venv |
| speech | speech engine (Python) | `proefwerk[mac]`: mlx-whisper | `proefwerk[linux]`: faster-whisper (CUDA when present) |
| speech | ffmpeg (decodes the browser's audio) | `brew install ffmpeg` or `conda install -c conda-forge ffmpeg` | `apt install ffmpeg` or conda-forge |
| speech | the Whisper model (about 1.5 GB) | downloaded on the first start, then cached | same |
| compiling papers | TeX with latexmk, bibtex and synctex | MacTeX (BasicTeX plus `sudo tlmgr install latexmk`) | `apt install texlive-latex-extra latexmk` |
| model edits | the model router (Python) | in `[mac]` and `[linux]`: litellm | same |
| model edits | an API key | `CBORG_API_KEY` or `~/.cborg_api_key`; or your own keys in a router file | same |
| the edit trail, stem's store | Tiled (Python) | comes with proefwerk | same |
| developing the dashboard only | Node 20 or newer | `conda install -c conda-forge nodejs=20` or `brew install node` | conda-forge or nodesource |

Without the speech engine, `proef up` stops and names the install; `--mock-speech` runs without one (remarks are typed under Settings).

## Develop from a clone (macOS)

You need Python 3.11+, Node 20+, ffmpeg, and a TeX installation with latexmk, bibtex and synctex. MacTeX has all three; BasicTeX also works after `sudo tlmgr install latexmk`.

```bash
# 1. get the code
git clone https://github.com/tegelwerk/proef && cd proef

# 2. one Python environment; stem (push-to-talk, the Tiled store) comes with proef
conda create -n proef -c conda-forge python=3.12 nodejs=20 ffmpeg -y && conda activate proef
pip install -e ".[mac]"                    # Apple silicon: stem with mlx-whisper, and the model router
                                           # the Spark or any Linux: ".[linux]" (faster-whisper)
                                           # always with the extra: ".[dev,llm]" alone has no speech engine
proef check                                # TeX, router, speech engine, ffmpeg: what is missing?

# 3. models: copy the example router and set your key(s)
cp router.example.yaml router.yaml         # edit aliases/models as you like
export ANTHROPIC_API_KEY=...               # and/or OPENAI_API_KEY, ...
proef check --router router.yaml

# 4. the dashboard's packages (once)
cd dashboard && npm install && cd ..
```

Until stem's first release is on PyPI, install it from GitHub first: `pip install "stemwerk[mlx] @ git+https://github.com/tegelwerk/stem"` (`[whisper]` in place of `[mlx]` on Linux). If stem is already installed without its speech engine, `pip install mlx-whisper` (or `faster-whisper`) adds it. From a clone, `./start_all.sh` runs the dashboard from Vite (live reload); `proef up` needs the dashboard built into the package first (`cd dashboard && npm run build:package`).

**Working on stem too?** Clone it next to proef and install it editable first, `pip install -e "../stem[mlx]" -e ".[dev,mac]"`; the editable stem satisfies proef's dependency, and the dashboard then uses `../stem/clients/js`. Otherwise it uses the clients inside the installed stem package. `STEM_CLIENTS` overrides both.

**CI and releases.** Every push and pull request runs `ci`: lint, types and tests on Python 3.11 to 3.13, the dashboard's tests and build, and `package`, which builds the wheel with the dashboard inside, installs it into a clean environment and checks `proef up` end to end (`scripts/smoke-up.sh`). stem's CI does the same for stem and, after a green run on its main, runs proef's CI against it (when stem has the secret `PROEF_DISPATCH_TOKEN`, a fine-grained token with Actions: write on tegelwerk/proef). To release, set the version in `pyproject.toml` and push the tag `v<version>`: `publish` checks the package against the stemwerk on PyPI, publishes it and makes a GitHub release. Release stem first when proef needs a new stem. Each repository needs a trusted publisher set up once on pypi.org: project `proefwerk` (or `stemwerk`), owner `tegelwerk`, repository `proef` (or `stem`), workflow `publish.yml`, environment `pypi`.

**Coming from GLOSSY TeX?** Rename the projects folder (`mv ~/glossy-tex-projects ~/proef-projects`) or pass `--projects`. Old projects are converted the first time proef opens them: `.glossy-tex/`, `glossy-style.md` and `glossy-context.yaml` are renamed and the change is committed. Environment variables that started with `GLOSSY_` now start with `STEM_`.

Then start everything with one script from the repository root:

```bash
./start_all.sh            # Tiled, stem, the editor API and the dashboard; Ctrl-C stops all
./start_all.sh --check    # only check that everything is installed
```

Settings (ports, Tiled data folder, transcriber, router file, projects folder, log folder) are at the top of `start_all.sh`; each can also be overridden for one run, e.g. `STEM_MOCK=1 EDITOR_ROUTER=mock ./start_all.sh`. The CBorg key is taken from `CBORG_API_KEY`, or from `~/.cborg_api_key` (one line, `chmod 600`). Tiled keeps its catalog in `~/stem-data/tiled`, with an API key generated on first start; logs go to `~/stem-data/logs`.

Or run the processes by hand, one per terminal, with the virtual environment active in the first two:

```bash
stem serve --memory --transcriber mlx-whisper --port 8443      # push-to-talk (stem)
proef serve --router router.yaml                     # editor API on :8020
cd dashboard && npm run dev                                      # open http://127.0.0.1:5180
```

In the browser:

1. **Projects:** create a project from the `article` template (the sample petiole paper, with BibTeX and two figures), or copy in a folder of your own sources.
2. **Write:** press **Compile**. The PDF appears with its figures outlined when you hover.
3. **Talk:**
   - Select text in the PDF (or in the source), hold **Option/Alt** and say what should change, for example "this should say fibres", "make this sentence shorter", or "this figure needs a scale bar".
   - Pointing works too: rest the pointer on a word or figure while saying "this".
   - Shift-drag draws a box on part of a figure.
   - Several remarks in one breath become separate proposals.
4. **Review:** read each diff, then **Accept** (written, committed, recompiled) or **Reject**. A remark that is a question, not an edit, comes back as a note.

The microphone works on `localhost` without HTTPS. To use the editor from another machine you need HTTPS: put it behind your reverse proxy (Caddy), or run `stem serve` with `--cert/--key` (see the stem README).

**Without a microphone or a model key.** Start `stem serve --memory --mock` and type a sentence into **Settings → Mock speech**; holding the key then "says" that sentence. Start `proef serve` without `--router` for a mock model that locates the text but proposes nothing.

## The pages

| | |
| --- | --- |
| **Projects** | open or create a paper |
| **Write** | source and PDF (TeX, Both or PDF), push-to-talk, Inbox; **Log** in the toolbar opens the compile log, and a failed compile opens it by itself |
| **Review** | proposed edits, accepted or rejected; **Incoming reviews**: `review/*` branches that outside LLM sessions pushed under `AGENTS.md`: the report, each receipt checked against the source, take or leave each change (a taken change keeps the session as author and names its commit on the branch), and finish with your own statement, which brings the review folder and your decisions into the paper; **Full-paper passes**: the whole paper (and, if asked, the compiled PDF) to the model with one focus (a consistency pass, a mock external review, clarity and structure, or your own prompt); back comes a Markdown report whose action items you tick off and jump to by `file:line`, and download as `.md`; **Fix** on an item (or **Propose fixes for all open items**) makes a separate model call for that item alone, on the paragraph it points to, and the proposed edit joins **Suggestions**, grouped per pass; an accepted fix's commit names the pass and item (`Proef-Pass: <id>#<n>`) |
| **Versions** | the paper's history: every accepted edit, save point, undo and restore; see each version's changes, undo one, or restore the paper to it; GitHub push and pull; and **Rules for outside LLMs**: writes `AGENTS.md` (and a pointer in `CLAUDE.md`) into the paper, the rules a voice or coding session follows: work on a `review/<date>-<topic>` branch, leave `reviews/<id>/` with `review.md`, `findings.json`, `receipts.jsonl` and a summarized `transcript.md`, one commit per finding with trailers, never touch main |
| **Paper** | what the model knows about this paper, kept with the paper: Context (`proef-context.yaml`), House style (`proef-style.md`), Summaries, What is sent |
| **Settings** | this browser: push-to-talk key, tokens, mock speech, auto-compile, a model override; and what the servers report (TeX tools, router aliases) |

## Where things live

| | |
| --- | --- |
| Projects | `~/proef-projects/<name>` (change with `--projects` or `STEM_TEX_PROJECTS`). Each is a git repository. |
| Build output | `<project>/.build/` (PDF, SyncTeX, aux, log). Ignored by git. |
| Incoming reviews | `review/*` branches; while open, your decisions in `<project>/.proef/reviews/<id>.json`; when finished, `reviews/<id>/` (with `decisions.json`) in the paper itself, and the whole review in the Tiled trail under `reviews/`. |
| Provenance export | `proef provenance <project>` or Versions → Export: a folder (or .zip) that is an RO-Crate around `provenance.jsonld`, a pygrits-profile graph (validated when pygrits is installed), with `history.md`, `gaps.md`, the records and the review folders. |
| Full-paper pass reports | `<project>/.proef/passes/` (`<id>.md` and `<id>.json`), and in the Tiled trail under `passes/`. |
| Annotations and proposals | `<project>/.proef/` as the editor's working copy. Ignored by git, so a paper's history holds only the paper. |
| The edit trail | The Tiled server stem uses (`start_all.sh` sets it up): every remark, proposal, decision and model call, under `proef/projects/<name>/`. See below. |
| Inbox material | `<project>/.proef/inbox/`. Ignored by git, and not in the trail: pasted reviews, notes and PDFs stay on this machine. |
| Settings (push key, model alias, mock speech) | This browser's local storage. |

### The paper in git, the trail in Tiled

The paper goes to git, and to GitHub when the project has a remote: the LaTeX, figures and bibliography, one commit per accepted edit. Everything about *how* it changed goes to Tiled, next to stem's audio and transcripts:

```
proef/projects/<name>/
  annotations/<id>   each remark as stem sent it (utterance, session, what it pointed at)
  proposals/<id>     each proposal; updated as it is accepted, rejected or undone, with its commit
  llm/<id>           each model call: a summary, and the whole exchange in the array "exchange"
```

Each accepted edit's commit ends with trailers that lead back there:

```
Voice edit: shorten this sentence

Proef-Proposal: 3f2a9c81d0e4
Stem-Utterance: <stem session>/<utterance>
Proef-Trail: http://127.0.0.1:8000/api/v1/metadata/proef/projects/<name>/proposals/3f2a9c81d0e4
```

So the repository you share holds no remarks, and a remark is never more than one lookup away from the line it changed. Writes to Tiled happen in the background: if Tiled is down, editing goes on, and the trail is synced from `.proef/` when it is back (or at the next start). Without Tiled (`proef serve` with no `--tiled-uri` or `PROEF_TILED_URI`), the trail stays in `.proef/` only.

### GitHub

**Projects → Open from GitHub** clones a repository (an `https://` or `git@github.com:` address) and opens it. The repository's own files are left alone: the editor keeps `.build/` and `.proef/` out through `.git/info/exclude`. **Versions** shows the remote, how many versions are waiting to push and to pull, and **Push** and **Pull**; a project made here gets a remote by pasting the address there. Push and pull save unsaved typing as a save point first. Pull merges (never rebases), so the commits the trail names keep their ids; if a colleague changed the same lines, nothing changes and the clash is named. Push uses the GitHub sign-in of the machine running proef (`gh auth login`, or an SSH key); proef stores no credentials. Commits carry your name from your git config (or `PROEF_GIT_NAME` and `PROEF_GIT_EMAIL`).

**Overleaf projects** clone the same way, with the project's git address from Overleaf's Git integration.

## Keys and shortcuts

| | |
| --- | --- |
| Hold Option/Alt (configurable: F8, Control, Space) | push-to-talk; works while the cursor is in the source |
| TeX · Both · PDF (Write toolbar) | source only, PDF only, or side by side; remembered in this browser. A jump to the hidden side (double-click the PDF, ⌘/Ctrl-J, "go to" on a proposal) shows both. |
| ⌘/Ctrl-S | save |
| ⌘/Ctrl-Enter | save and compile |
| ⌘/Ctrl-J | show the cursor's line in the PDF (SyncTeX) |
| Double-click the PDF | jump to that source line (SyncTeX) |
| Shift-drag on the PDF | draw a box (a region of a figure) |

## The model router

`router.yaml` is a LiteLLM Router configuration. Aliases (`frontier`, `fast`) are what the editor asks for. Each paper names its edit model on its **Paper → Context** page (`model.edits` in `proef-context.yaml`); **Settings** can pick another for this browser only. The same alias listed twice gives fallback and load balancing. A model served by your own LiteLLM proxy (on a Spark, or a lab gateway) is an alias with `litellm_proxy/<model>` and `api_base`. Keys are read from the environment (`os.environ/NAME`), never from the file.

**Berkeley Lab CBorg.** `router.cborg.yaml` routes everything through CBorg (`export CBORG_API_KEY=...`, then `--router router.cborg.yaml`). CBorg is a LiteLLM proxy, so each model is `litellm_proxy/<CBorg model name>` with `api_base: https://api.cborg.lbl.gov`.

**Free, lab-hosted models.** `router.cborg-free.yaml` uses only CBorg's on-prem models, in their `lbl/` form, so nothing runs on a cloud endpoint. Aliases: `ultra` (cborg-coder-ultra, the default), `coder-max`, `coder`, `deep` (cborg-deepthought) and `fast` (cborg-mini-fast, for routing). If a model is down for maintenance, the router falls back to the next one. These models reason before answering: `reasoning_headroom` adds room for that to every output limit, and reasoning that comes back inline (`<think>…</think>`) is removed. Start with `EDITOR_ROUTER=router.cborg-free.yaml ./start_all.sh`.

**Choosing a model.** `proef bench --router router.cborg.yaml --repeats 3` runs ten edit tasks on the sample paper through each alias and prints how often the reply was valid, right and left the LaTeX intact, with the median time per reply.

LiteLLM is capped below 1.96: later releases require `pydantic-settings>=2.14.1`, which Tiled 0.2 does not allow, and both live in one environment here.

## What the model knows about your paper

Every remark is sent with three layers of context before the source window. **Paper → What is sent** shows them.

1. **House style:** `proef-style.md` in the project. New projects start with a short default; write your own rules there (voice, sentence length, spelling, constructions to avoid). It is a normal file of the paper: edit it in the editor, and it is versioned with the paper.
2. **Map of the paper:** built from the sources in the order LaTeX reads them (following `\input`/`\include`). It covers the title, abstract, numbered section outline with file and line, figures and tables with their printed numbers (from the last compile) and captions, numbered equations, the macros you define, and the bibliography (key, first author, year, title). It is rebuilt only when a source file changes, and capped at about 16k characters, with the bibliography cut first.
3. **Summaries:** a summary of the paper and one of each section, written by the router's summary model (`summary_alias`, else `fast`, else the default) and kept in `.proef/summaries.json` on this machine. Only a section whose text changed is summarized again, in the background after a compile or an accepted edit; until then the old summary is used and marked as written for an earlier version.
4. **Recent decisions:** the last eight edits you accepted or rejected on this paper, so the model follows your lead.

Each request also says **where the passage is**: the section it sits in, with that section's text and the passage marked (or the paragraphs around it when the section is long), so a change fits what comes before and after. Edits still come only from the numbered source window.

**Configuring it.** `proef-context.yaml` in the project sets every layer: on or off, sizes, the summary model and lengths, the source window, the text around a rewritten region, how many decisions, how much Inbox material goes whole. New projects get the file with the defaults and comments; it is an ordinary file of the paper, versioned with it. **Paper → Context** edits the same file with a form. Missing keys take their defaults, values out of range are clamped, and typos are reported.

**Prompt caching.** Layers 1 and 2 are the stable start of every request and are marked for prompt caching (Anthropic-style `cache_control`, passed through LiteLLM), so repeated remarks reuse them at a fraction of the cost. Each proposal records its token use; the Review page shows, for example, "4.1k tokens in (3.2k from cache)". If you never see "from cache" when using CBorg, caching isn't being passed through for that model. Set `prompt_caching: false` in the router file if a provider rejects the markers.

## Bigger edits: sections, the abstract, outside material

A selection is not the only way to say what a remark is about.

- **Name it.** With nothing selected, say "summarize section 2", "expand the discussion", "condense the abstract to 150 words", "rewrite the first paragraph of the introduction" or "add a paragraph at the end of section 3.1". Sections are numbered as LaTeX numbers them, following `\input`. A remark that names nothing recognisable goes to a short routing call (the `fast` alias if the router has one) that picks the part from the outline.
- **Click it.** The **Sections** list on the left of the Write page selects a whole section in the source; then say "summarize this".
- **The Inbox.** Paste text or drop files (text, Markdown, LaTeX, BibTeX, CSV, PDF) on the **Inbox** tab. Each item gets a spoken name ("inbox 1"). Say "summarize inbox 1 at the end of the introduction", or click an item, put the cursor where the text should go and say "draft a paragraph from this here". Material up to about 360k characters (about 100k tokens; `inbox.material_chars` in `proef-context.yaml`) goes to the model whole and is cached as its own block, so follow-up remarks about it are cheap. Longer material is condensed part by part first; the digest is kept and reused.

For these, the model writes only the new text of the region; the editor knows the old text, so the edit is exact. The reply's length limit scales with the task, and a region too long to rewrite in one reply is refused with a request to name a subsection. Selections over about 1,500 characters, and "summarize/expand/rewrite this" on a paragraph or more, take the same path.

After the model replies, the editor checks what a rewrite lost or invented: dropped `\label`, `\cite` and `\ref`, fewer formulas, and citation keys that are not in your bibliography. These show as **Check:** lines on the proposal. Region proposals are shown paragraph by paragraph, before and after side by side, with unchanged paragraphs folded. Accept is all-or-nothing and one commit, as for any edit.

## Fixing compile problems

On Write, the **Compile** tab under the editor lists the last compile's errors and warnings (undefined citations and references, overfull and underfull boxes included), each with its file and line; TeX names no file for a warning, so it is read off the files the log shows TeX opening and closing. Tick the ones to fix (errors are ticked to begin with) and **Fix selected**: each becomes one model call with the message, the log around it and the source around its line, and comes back as an exact edit in the same tab, to step through with Tab and Esc like any other. An undefined citation or reference is placed where the key is used, with the closest existing keys offered, so a typo becomes a one-word fix; a fix outside your sources (a package to install, an entry for the bibliography) comes back as a note. Accepted fixes recompile (with auto-compile on), and fixes for problems that are gone are marked resolved. A compile with errors brings the tab forward unless your remarks are waiting. Accepting a fix always compiles again (auto-compile or not), so the list stays current; a problem whose fix was accepted is struck through until that compile confirms it. The last compile is kept by the server, so a reload shows the same list, and the list says when the sources changed after it, with **Compile again**. Review → **Compile fixes** lists them all.

## Rolling back

Every accepted change is a version (a git commit in the project), so any of them can be taken back, in three places:

- **Write → Undo** (or say "undo") takes back the last change, whatever made it: a voice edit, a suggestion, a compile fix, a save point.
- **Review → undo this edit**, on any accepted item (show **all**), takes back that one edit and keeps everything after it. The item is marked *undone*, and an undone suggestion counts as dismissed for learning.
- **Versions** lists every version with its **changes** (the diff), **undo** for that version alone, and **restore to here** (after a confirmation) to make the whole paper as it was then, files added since included.

Nothing is deleted: an undo or a restore is itself a new version, so it can be undone (undoing an undo reads "Redo"). Unsaved typing is kept as a save point first. If later changes touch the same lines, an undo stops with a message and changes nothing; restore to an earlier version instead. After a rollback the open file reloads and, with auto-compile on, the paper compiles again.

## Model calls, exactly

Paper → **Model calls** lists every model call of the paper, newest first, filterable by what it was for (edit, region rewrite, routing, compile fix, house style, consistency, look over, repeat check, summaries, Inbox digest). Each shows the messages exactly as sent (every block, with the cache marker where the cached prefix ends), the parameters, the reply exactly as received (reasoning included), reasoning returned separately, and the text the editor then read, with token counts, time and any error. The log is `.proef/llm-log.jsonl` on this machine, never committed, and every call also goes to the Tiled trail when there is one (the local log is trimmed, the trail is not); `llm_log.keep` (300) sets how many calls are kept and `llm_log.enabled` turns it off.

## Suggestions: what else should change

Suggestions are proposals nobody asked for: the same object as an edit (a place, literal replacements, a check on accept that they still apply), plus where they come from, a confidence and the reason. They have their own lane, apart from your spoken remarks: on Write the panel under the editor has two tabs, **Your remarks** and **Suggestions**, and a new spoken edit always brings its tab forward; Review has the same two tabs.

**They converge.** Accepting a suggestion does not make its section due for another house-style check; only your own edits do. Only spoken edits count toward the automatic look over recent changes. While `suggestions.max_open` (12) are open, background checks pause. Rule learning ends by itself: at `sweep.max_learned` (10) learned rules, or after `sweep.settle_after` (2) looks in a row whose rules you did not keep; a look proposes at most `sweep.max_rules` (2), never one like a rule already learned or one you rejected. Review → Suggestions shows where learning stands, with **learn again**; `sweep.rules: false` freezes it.

- **Repeated changes.** After every accepted edit, its word-level changes ("fibers" → "fibres", `\vv` → `\species`, a renamed term) are searched for across the sources: whole words, outside comments and label, reference and citation keys, the capitalised form too, and not where the new wording is already in place. One call to the `fast` model checks the places in context and keeps those where the same change reads right (high confidence); without a model they are kept unchecked (medium). All repeats of one change form a group: **Accept all** applies them in one commit.
- **House style over the paper.** After each compile, the sections whose text changed since their last check are checked against every bullet line of `proef-style.md` (yours and those learned from edits) and two plain checks: sentences over 40 words, and a word repeated in a sentence or the next one (the paper's own frequent terms excepted). The model answers with fixes, or flags where the change needs you (a flag has **Done** and **Dismiss**, no edit). It sees each rule's earlier dismissed suggestions as examples of what not to suggest; the same text is never suggested twice for one rule. Review → **House style** checks on demand; Paper → House style lists every rule with how often its suggestions were kept.
- **Rules that earn their place.** A rule mutes itself once it has been dismissed 4 times and kept under 25% of the time (`rules.mute_after`, `rules.mute_below_percent`); Paper → House style can set any rule always on or muted.
- **Looking over recent changes.** Review → **Look now** (and by itself every 10 accepted edits) sends the diff since the last look (accepted edits and your own typing), what you asked for and what you rejected, and the whole source. Back come follow-ups elsewhere in the paper, and house-style rules the changes show; a rule, once accepted, is a line under "Learned from edits" in `proef-style.md` and shapes every later edit.
- **Consistency.** After every compile: figures and tables never referenced, references to labels that do not exist, acronyms used before their definition, defined twice, or used repeatedly and never defined. These flags resolve themselves when the problem is gone. Review → **Check numbers and claims** reads the whole paper with the model for numbers that disagree (abstract against results) and claims the results do not back.
- **Stepping through.** On Write, the current item shows under the editor and in place in the source: removed text struck through, added text in green, a flag's passage underlined. Open items are dots in the PDF margin (blue an edit, amber a flag; the current one ringed); click a dot to take that item up. **Tab** accepts and jumps the source and PDF to the next, **Esc** dismisses, **Shift+Tab** skips (not while typing in a field). Or say it: "next" (or "accept", "yes", "done"), "skip", "no" (or "dismiss"), "why" (shows the reason).
- **Keeping count.** Review shows, per source, how many suggestions were kept, so a source that is mostly dismissed can be turned off (`repeats.enabled`, `sweep.auto` in `proef-context.yaml`).

## How a remark becomes an edit

Each clause of what was said becomes a W3C Web Annotation with its targets, and each target is located in the sources:

- **PDF text:** SyncTeX gives the file and line; the quoted text and its context give the exact characters, through macros, ligatures and hyphenation.
- **A figure:** the caption's number leads through the `.aux` labels to the `figure` environment.
- **A box outside a figure:** the source line SyncTeX gives for its centre.
- **A source selection:** the characters themselves, re-found by quote if the file moved on.

The model sees what was said, the span, and the numbered source around it. It must answer with literal replacements that occur exactly once there. Anything else is rejected and shown as an error, not guessed. A proposal is accepted only if its edits still apply to the file as it is now.

## Develop

```bash
pip install -e ".[dev,llm]" && pytest -q                      # backend tests (real TeX when present; no speech engine needed)
cd dashboard && npx tsc -b && npx vite build           # type-check and build the dashboard
```

The end-to-end browser loop (select in the PDF, talk with mock speech, review, accept, commit) was run in headless Chrome against `stem serve --mock`, `proef serve` with a LiteLLM `mock_response` router, and `vite preview`.
