# From PDF annotations to LaTeX edits

You read the compiled PDF and select or point at text while saying what should change: "this should say fibres", "this sentence is wrong, the cambium is not continuous". stem finds the characters in the `.tex` source that the span came from, and an LLM proposes the change as a diff you review.

## The steps

1. **Annotate.** In stem's `toys/pdf-annotate`, each link is exported as a W3C Web Annotation. It carries:
   - the page and quote (exact text, prefix and suffix);
   - the span's position on the page in PDF points, as an RFC 3778 `viewrect`.

   **Download all annotations** saves them as `stem-annotations.json`.
2. **Find the source.** `tegel_proef.latex.locate`:
   - **SyncTeX.** Asks `synctex edit` which file and line the point came from. The PDF must be built with `-synctex=1`. SyncTeX follows `\input` files and gives a line, not characters.
   - **Quote match.** Finds the quote in that file near that line. The source is reduced to running text with a map back to source offsets: comments, citations, labels and math are dropped, and command names and braces are removed while their arguments are kept. Both sides are normalised for ligatures, TeX dashes, hyphenation across lines, quotes and whitespace.
   - **Scoring.** An exact match wins. Repeats are split by prefix and suffix and by distance from the SyncTeX line. Text produced by macros (`\vv{}` printing "Vitis vinifera") falls back to a fuzzy match over windows of the quote's length.
   - **No SyncTeX.** Every `.tex` file in the folder is searched.
3. **Propose.** The LLM receives what you said, the marked span, and the numbered source from six lines before to six lines after. It must answer with literal `old → new` replacements:
   - **Validation.** Each `old` must occur exactly once in that window, or the proposal is rejected, not guessed.
   - **Non-edits.** Questions and comments come back with no edits and a note.
   - **Several annotations on one file.** These are applied in order, each located in the text as already edited.
4. **Figures and boxes.** A figure target is found by number: the caption number seen in the PDF leads through the `.aux` labels (`\newlabel{fig:x}{{2}...}`) to the `figure` environment that holds that label. The whole environment goes to the LLM, so the caption, size, placement or file can change. A float's place on the page maps poorly to its source through SyncTeX, which is only the fallback. A box inside a figure counts as that figure. A box elsewhere maps to the source line SyncTeX gives for its centre.
5. **Clauses.** Each request carries its clause as the instruction, and the whole utterance as context. The LLM is told to act only on its own clause.
6. **Review.** Diffs are printed. Nothing is written without `--apply`.

## Commands

```
cd tests/fixtures/paper && latexmk -pdf -synctex=1 main.tex   # or pdflatex -synctex=1 twice
proef latex locate . --pdf main.pdf --quote "sclerenchyma fibers" --page 1 --x 256 --y 432
proef latex spans  . --pdf main.pdf --annotations stem-annotations.json
proef latex edit   . --pdf main.pdf --annotations stem-annotations.json --model anthropic/claude-sonnet-4-5
proef latex edit   . --pdf main.pdf --annotations stem-annotations.json --model ... --apply
```

`--model` takes any LiteLLM model name; install with `pip install -e ".[llm]"` and set that provider's key. `--mock` runs without an LLM.

## Sample

`tests/fixtures/paper` (a copy of the sample in stem's `toys/pdf-annotate/paper`) is a short two-file paper (`main.tex` plus `sections/anatomy.tex` via `\input`), with a citation, a macro, math and a comment. It is the default document of stem's pdf-annotate toy. The test suite compiles it, takes a word's box from the PDF with `pdftotext -bbox`, and checks that SyncTeX plus the quote match return exactly that word in `sections/anatomy.tex`, line 6.

## Limits

- **Generated text.** Text from macros, `\cite`, `\ref`, captions built by packages, or bibliography entries rendered by BibTeX does not exist literally in the source. The match then falls to fuzzy, or fails for `.bbl` output.
- **Math.** Math is dropped from the search text. A selection that is mostly math will not be found; select the words around it.
- **Unnumbered figures.** A figure without a numbered caption has no label to follow, so only the SyncTeX fallback applies.
- **Edits are text replacements.** Restructuring across sections is beyond the window and needs a wider `context`.
