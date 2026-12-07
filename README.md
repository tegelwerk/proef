# GLOSSY TeX

A Finch-based editor for LaTeX projects. Compiles with your local TeX. Select text or point at it in the PDF (or select in the source), hold a key and say what should change. GLOSSY transcribes the remark and links it to what you meant, and a LiteLLM router sends it to a model. The model proposes an edit, which you review as a diff and accept into a git commit.

```
 browser (Finch app, :5180)
   ├─ /api    ──► glossy-tex serve   (:8020)  projects, files, latexmk/bibtex, SyncTeX, proposals, LiteLLM router
   └─ /glossy ──► glossy serve       (:8443)  push-to-talk: transcription, linking, clauses
```

The browser talks only to the Vite server, which proxies both, so there is no cross-origin setup.

## Run it on your machine (macOS)

You need Python 3.10+, Node 20+, and a TeX installation with latexmk, bibtex and synctex. MacTeX has all three; BasicTeX also works after `sudo tlmgr install latexmk`.

```bash
# 1. get the code (or git pull in an existing checkout)
git clone https://github.com/phzwart/glossy && cd glossy

# 2. one Python environment for GLOSSY and the editor
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,mlx,llm]"            # GLOSSY with mlx-whisper (Apple silicon; needs: brew install ffmpeg). Linux/Spark: [dev,whisper,llm]
pip install -e "./editor[llm]"
glossy-tex check                           # TeX tools found?

# 3. models: copy the example router and set your key(s)
cp editor/router.example.yaml editor/router.yaml   # edit aliases/models as you like
export ANTHROPIC_API_KEY=...                       # and/or OPENAI_API_KEY, ...
glossy-tex check --router editor/router.yaml

# 4. the dashboard's packages (once)
cd editor/dashboard && npm install && cd ../..
```

Then start everything with one script from the repository root:

```bash
./start_all.sh            # Tiled, GLOSSY, the editor API and the dashboard; Ctrl-C stops all
./start_all.sh --check    # only check that everything is installed
```

Settings (ports, Tiled data folder, transcriber, router file, projects folder, log folder) are at the top of `start_all.sh`; each can also be overridden for one run, e.g. `GLOSSY_MOCK=1 EDITOR_ROUTER=mock ./start_all.sh`. The CBorg key is taken from `CBORG_API_KEY`, or from `~/.cborg_api_key` (one line, `chmod 600`). Tiled keeps its catalog in `~/glossy-data/tiled`, with an API key generated on first start; logs go to `~/glossy-data/logs`.

Or run the processes by hand, one per terminal, with the virtual environment active in the first two:

```bash
glossy serve --memory --transcriber mlx-whisper --port 8443      # push-to-talk (GLOSSY)
glossy-tex serve --router editor/router.yaml                     # editor API on :8020
cd editor/dashboard && npm run dev                               # open http://127.0.0.1:5180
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

The microphone works on `localhost` without HTTPS. To use the editor from another machine you need HTTPS: put it behind your reverse proxy (Caddy), or run `glossy serve` with `--cert/--key` (see the GLOSSY README).

**Without a microphone or a model key.** Start `glossy serve --memory --mock` and type a sentence into **Setup → Mock speech**; holding the key then "says" that sentence. Start `glossy-tex serve` without `--router` for a mock model that locates the text but proposes nothing.

## Where things live

| | |
| --- | --- |
| Projects | `~/glossy-tex-projects/<name>` (change with `--projects` or `GLOSSY_TEX_PROJECTS`). Each is a git repository. |
| Build output | `<project>/.build/` (PDF, SyncTeX, aux, log). Ignored by git. |
| Annotations and proposals | `<project>/.glossy-tex/`. Ignored by git, so a paper's history holds only the paper. |
| Settings (push key, model alias, mock speech) | This browser's local storage. |

**Overleaf projects.** Clone the project with Overleaf's Git integration, create a project here by copying that folder, and push the commits back when done.

## Keys and shortcuts

| | |
| --- | --- |
| Hold Option/Alt (configurable: F8, Control, Space) | push-to-talk; works while the cursor is in the source |
| ⌘/Ctrl-S | save |
| ⌘/Ctrl-Enter | save and compile |
| ⌘/Ctrl-J | show the cursor's line in the PDF (SyncTeX) |
| Double-click the PDF | jump to that source line (SyncTeX) |
| Shift-drag on the PDF | draw a box (a region of a figure) |

## The model router

`router.yaml` is a LiteLLM Router configuration. Aliases (`frontier`, `fast`) are what the editor asks for; **Setup** picks one. The same alias listed twice gives fallback and load balancing. A model served by your own LiteLLM proxy (on a Spark, or a lab gateway) is an alias with `litellm_proxy/<model>` and `api_base`. Keys are read from the environment (`os.environ/NAME`), never from the file.

**Berkeley Lab CBorg.** `router.cborg.yaml` routes everything through CBorg (`export CBORG_API_KEY=...`, then `--router editor/router.cborg.yaml`). CBorg is a LiteLLM proxy, so each model is `litellm_proxy/<CBorg model name>` with `api_base: https://api.cborg.lbl.gov`.

**Choosing a model.** `glossy-tex bench --router editor/router.cborg.yaml --repeats 3` runs ten edit tasks on the sample paper through each alias and prints how often the reply was valid, right and left the LaTeX intact, with the median time per reply.

LiteLLM is capped below 1.96: later releases require `pydantic-settings>=2.14.1`, which Tiled 0.2 does not allow, and both live in one environment here.

## What the model knows about your paper

Every remark is sent with three layers of context before the source window. **Log → Context** shows them exactly as sent.

1. **House style:** `glossy-style.md` in the project. New projects start with a short default; write your own rules there (voice, sentence length, spelling, constructions to avoid). It is a normal file of the paper: edit it in the editor, and it is versioned with the paper.
2. **Map of the paper:** built from the sources in the order LaTeX reads them (following `\input`/`\include`). It covers the title, abstract, numbered section outline with file and line, figures and tables with their printed numbers (from the last compile) and captions, numbered equations, the macros you define, and the bibliography (key, first author, year, title). It is rebuilt only when a source file changes, and capped at about 16k characters, with the bibliography cut first.
3. **Recent decisions:** the last eight edits you accepted or rejected on this paper, so the model follows your lead.

**Prompt caching.** Layers 1 and 2 are the stable start of every request and are marked for prompt caching (Anthropic-style `cache_control`, passed through LiteLLM), so repeated remarks reuse them at a fraction of the cost. Each proposal records its token use; the Review page shows, for example, "4.1k tokens in (3.2k from cache)". If you never see "from cache" when using CBorg, caching isn't being passed through for that model. Set `prompt_caching: false` in the router file if a provider rejects the markers.

## How a remark becomes an edit

Each clause of what was said becomes a W3C Web Annotation with its targets, and each target is located in the sources:

- **PDF text:** SyncTeX gives the file and line; the quoted text and its context give the exact characters, through macros, ligatures and hyphenation.
- **A figure:** the caption's number leads through the `.aux` labels to the `figure` environment.
- **A box outside a figure:** the source line SyncTeX gives for its centre.
- **A source selection:** the characters themselves, re-found by quote if the file moved on.

The model sees what was said, the span, and the numbered source around it. It must answer with literal replacements that occur exactly once there. Anything else is rejected and shown as an error, not guessed. A proposal is accepted only if its edits still apply to the file as it is now.

## Develop

```bash
pip install -e "./editor[dev]" && (cd editor && pytest -q)   # backend tests (compile with real TeX when present)
cd editor/dashboard && npx tsc -b && npx vite build           # type-check and build the dashboard
```

The end-to-end browser loop (select in the PDF, talk with mock speech, review, accept, commit) was run in headless Chrome against `glossy serve --mock`, `glossy-tex serve` with a LiteLLM `mock_response` router, and `vite preview`.
