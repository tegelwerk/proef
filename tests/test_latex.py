from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from glossy import latex as lx

PAPER = Path(__file__).parents[1] / "toys" / "pdf-annotate" / "paper"
ANATOMY = (PAPER / "sections" / "anatomy.tex").read_text()
CAP_LINE = next(
    k for k, ln in enumerate(ANATOMY.split("\n"), 1) if ln.startswith("A cap of sclerenchyma")
)


def test_plain_text_drops_comments_citations_and_math() -> None:
    src = (
        r"Ring \emph{artifacts} at $0.65\,\mu m$ % note"
        + "\n"
        + r"are~known~\cite{esau}. Cost: 5\%."
    )
    plain, omap = lx.tex_to_plain(src)
    assert " ".join(plain.split()) == "Ring artifacts at are known . Cost: 5%."
    assert src[omap[plain.index("artifacts")]] == "a"


def test_exact_match_crosses_emph_and_line_breaks() -> None:
    sp = lx.locate_in(ANATOMY, "phloem toward the outside and xylem toward", file="anatomy.tex")
    assert sp and sp.method == "exact"
    assert sp.text.startswith("phloem} toward") and sp.text.endswith("xylem} toward")
    assert (sp.line_start, sp.line_end) == (3, 4)


def test_pdf_quirks_ligatures_hyphenation_dashes() -> None:
    src = "The parenchyma---large-celled---holds ﬁve druses."
    assert lx.locate_in("The parenchyma---large-celled---holds five druses.", "ﬁve druses")
    sp = lx.locate_in(src, "paren-\nchyma—large-celled—holds")
    assert sp and sp.text == "parenchyma---large-celled---holds"


def test_repeated_quote_is_disambiguated_by_context_and_line() -> None:
    sp = lx.locate_in(ANATOMY, "phloem", prefix="outside the ", suffix=" of most bundles")
    assert sp and sp.line_start == CAP_LINE
    sp = lx.locate_in(ANATOMY, "phloem", near_line=3)
    assert sp and sp.line_start == 3


def test_macro_text_is_found_fuzzily() -> None:
    main = (PAPER / "main.tex").read_text()
    q = "Micro-CT gives three-dimensional views of the petiole of Vitis vinifera without sectioning."
    sp = lx.locate_in(main, q)
    assert sp and sp.method == "fuzzy" and sp.score >= 0.85 and "\\vv{}" in sp.text


def annotation(
    quote, instruction="this should say fibres", page=1, rect=None, prefix="", suffix=""
):
    sels = [{"type": "FragmentSelector", "value": f"page={page}",
             "refinedBy": {"type": "TextQuoteSelector", "exact": quote, "prefix": prefix, "suffix": suffix}}]  # fmt: skip
    if rect:
        sels.append(
            {
                "type": "FragmentSelector",
                "value": f"page={page}&viewrect=" + ",".join(map(str, rect)),
            }
        )
    return {
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": instruction},
        "target": {"selector": sels},
    }


def test_requests_from_annotations() -> None:
    (r,) = lx.requests_from_annotations([annotation("fibers", rect=[250, 428, 26, 10])])
    assert (r.quote, r.page, r.instruction) == ("fibers", 1, "this should say fibres")
    assert r.point == (253.0, 433.0)


def fake_llm(edits, note=""):
    seen = []

    def complete(messages):
        seen.append(messages)
        return "Sure:\n" + json.dumps({"edits": edits, "note": note})

    complete.seen = seen
    return complete


def test_propose_applies_literal_edits_inside_the_window() -> None:
    sp = lx.locate_in(ANATOMY, "sclerenchyma fibers", file="anatomy.tex")
    llm = fake_llm([{"old": "sclerenchyma fibers sits", "new": "sclerenchyma fibres sit"}])
    p = lx.propose(ANATOMY, sp, "this should say fibres, plural verb", llm)
    assert p.error is None
    assert (
        "-A cap of sclerenchyma fibers sits" in p.diff
        and "+A cap of sclerenchyma fibres sit" in p.diff
    )
    assert f"{CAP_LINE:4d}| A cap of sclerenchyma" in llm.seen[0][1]["content"]


def test_propose_rejects_edits_that_do_not_match_once() -> None:
    sp = lx.locate_in(ANATOMY, "sclerenchyma fibers", file="anatomy.tex")
    p = lx.propose(ANATOMY, sp, "x", fake_llm([{"old": "the", "new": "THE"}]))
    assert p.error and "expected once" in p.error and p.diff == ""
    p = lx.propose(ANATOMY, sp, "x", lambda m: "I cannot help")
    assert p.error and "unusable" in p.error


@pytest.mark.skipif(
    not all(shutil.which(x) for x in ("pdflatex", "synctex", "pdftotext")),
    reason="needs TeX Live and poppler",
)
def test_round_trip_from_a_pdf_word_to_its_source(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    shutil.copytree(PAPER, paper, ignore=shutil.ignore_patterns("*.pdf", "*.aux", "*.log", "*.gz"))
    for _ in range(2):
        subprocess.run(
            ["pdflatex", "-synctex=1", "-interaction=nonstopmode", "main.tex"],
            cwd=paper,
            capture_output=True,
            check=False,
        )
    bbox = subprocess.run(
        ["pdftotext", "-bbox", "main.pdf", "-"], cwd=paper, capture_output=True, text=True
    ).stdout
    # the second "phloem" on page 1 is in "outside the phloem of most bundles"
    words = re.findall(
        r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">phloem<', bbox
    )
    x0, y0, x1, y1 = map(float, words[1])
    ann = annotation("phloem", "this should be primary phloem", rect=[x0, y0, x1 - x0, y1 - y0])
    (req,) = lx.requests_from_annotations([ann])
    sp = lx.locate(paper, req.quote, pdf=paper / "main.pdf", page=req.page, point=req.point)
    assert sp and sp.file.endswith("sections/anatomy.tex")
    assert sp.synctex_line == CAP_LINE and sp.line_start == CAP_LINE and sp.text == "phloem"
    # and Figure 2 (a vector PDF on page 2), by its caption number through main.aux
    fig = lx.locate_figure(paper, "2", pdf=paper / "main.pdf", page=2, point=(300.0, 300.0))
    assert fig and fig.file.endswith("main.tex") and "\\label{fig:vessels}" in fig.text


def test_second_edit_in_a_file_sees_the_first(tmp_path: Path) -> None:
    f = tmp_path / "a.tex"
    f.write_text("Line one.\nThe cortex is parenchyma.\nThe pith is large.\n")
    pending: dict[str, str] = {}
    read = lambda p: pending.get(p) or Path(p).read_text()  # noqa: E731
    sp = lx.locate(tmp_path, "Line one.", read=read)
    p1 = lx.propose(
        read(sp.file), sp, "split", fake_llm([{"old": "Line one.", "new": "Line\none."}])
    )
    pending[sp.file] = p1.new_source
    sp2 = lx.locate(tmp_path, "pith is large", read=read)
    assert sp2.line_start == 4  # shifted by the first edit
    p2 = lx.propose(
        read(sp2.file), sp2, "bigger", fake_llm([{"old": "large", "new": "very large"}])
    )
    assert p2.new_source == "Line\none.\nThe cortex is parenchyma.\nThe pith is very large.\n"


def test_figure_number_finds_its_environment_through_the_aux_labels(tmp_path: Path) -> None:
    (tmp_path / "a.tex").write_text(
        "\\section{Intro}\\label{sec:intro}\nText.\n"
        "\\begin{figure}\n\\includegraphics{x}\n\\caption{A}\\label{fig:a}\n\\end{figure}\n"
        "\\begin{figure*}\n\\includegraphics{y}\n\\caption{B}\n\\label{fig:b}\n\\end{figure*}\n"
    )
    # section 1 and figure 1 share the number: only the label inside a figure counts
    (tmp_path / "a.aux").write_text(
        "\\newlabel{sec:intro}{{1}{1}}\n\\newlabel{fig:a}{{1}{1}}\n\\newlabel{fig:b}{{2}{1}{}{figure.2}{}}\n"
    )
    sp = lx.locate_figure(tmp_path, "2")
    assert sp and sp.method == "aux-label"
    assert (
        sp.text.startswith("\\begin{figure*}")
        and "fig:b" in sp.text
        and sp.text.endswith("\\end{figure*}")
    )
    assert lx.locate_figure(tmp_path, "1").text.count("fig:a") == 1
    assert lx.locate_figure(tmp_path, "3") is None


def test_clause_annotation_with_text_and_figure_targets() -> None:
    ann = {
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": "and this figure needs a scale bar"},
        "glossy:utterance": {
            "text": "this sentence is too long, and this figure needs a scale bar"
        },
        "target": [
            {
                "glossy:kind": "figure",
                "glossy:figure": {"id": "fig:1", "number": "1"},
                "selector": [
                    {"type": "FragmentSelector", "value": "page=1&viewrect=200,140,150,150"}
                ],
            },
            {
                "glossy:kind": "region",
                "glossy:figure": {"id": "fig:1", "number": "1"},
                "selector": [
                    {"type": "FragmentSelector", "value": "page=1&viewrect=210,150,20,20"}
                ],
            },
            {
                "glossy:kind": "region",
                "glossy:figure": None,
                "selector": [
                    {"type": "FragmentSelector", "value": "page=1&viewrect=80,600,100,30"}
                ],
            },
        ],
    }
    reqs = lx.requests_from_annotations([ann])
    assert [(r.kind, r.figure, r.point) for r in reqs] == [
        ("figure", "1", (275.0, 215.0)),
        ("figure", "1", (220.0, 160.0)),
        ("region", None, (130.0, 615.0)),
    ]
    assert reqs[0].utterance.startswith("this sentence")


def test_llm_is_told_it_is_one_clause_of_a_longer_remark() -> None:
    sp = lx.locate_in(ANATOMY, "sclerenchyma fibers", file="anatomy.tex")
    msg = lx.llm_messages(
        ANATOMY,
        sp,
        "this should say fibres",
        utterance="this should say fibres, and this figure is too small",
    )
    assert "Act only on the part above" in msg[1]["content"]
    fig = lx.SourceSpan("anatomy.tex", 0, 10, 6, 12, "\\begin{figure}", "aux-label", 1.0)
    assert "pointed at a figure" in lx.llm_messages(ANATOMY, fig, "x", kind="figure")[1]["content"]


# ---- replies as models actually write them -------------------------------------------

SPAN_SRC = "collateral vascular bundles, each with \\emph{phloem} toward the outside and\n\\emph{xylem} toward the centre, separated by a thin cambium.\n"


def _span() -> lx.SourceSpan:
    return lx.locate_in(SPAN_SRC, "phloem toward the outside", file="a.tex")


def test_tagged_reply_needs_no_escaping() -> None:
    reply = (
        "<edit>\n<old>\\emph{phloem} toward the outside and\n\\emph{xylem}</old>\n"
        "<new>\\textbf{phloem} toward the outside and\n\\textbf{xylem}</new>\n</edit>\n<note>bold, as asked</note>"
    )
    p = lx.propose(SPAN_SRC, _span(), "make these bold", lambda m: reply)
    assert p.error is None and p.note == "bold, as asked"
    assert "\\textbf{phloem}" in p.new_source and "\\textbf{xylem}" in p.new_source


def test_json_with_unescaped_latex_is_repaired() -> None:
    # \e is not a JSON escape (invalid JSON); \t is, and would silently become a tab
    reply = '{"edits": [{"old": "\\emph{phloem} toward", "new": "\\textbf{phloem} toward"}], "note": "ok"}'
    reply = reply.replace("\\\\", "\\")  # what the model sent: single backslashes
    assert "\\emph" in reply and "\\\\emph" not in reply
    p = lx.propose(SPAN_SRC, _span(), "bold", lambda m: reply)
    assert (
        p.error is None and "\\textbf{phloem} toward" in p.new_source and "\t" not in p.new_source
    )


def test_json_newline_before_lowercase_word_still_works() -> None:
    # "\nand" is ambiguous: the repaired reading (LaTeX "\nand") does not match, the strict one does
    src = "first line\nand second line\n"
    sp = lx.locate_in(src, "first line", file="b.tex")
    reply = '{"edits": [{"old": "first line\\nand second", "new": "first line\\nand the second"}], "note": ""}'
    p = lx.propose(src, sp, "x", lambda m: reply)
    assert p.error is None and p.new_source == "first line\nand the second line\n"


def test_properly_escaped_json_is_unchanged() -> None:
    reply = json.dumps(
        {"edits": [{"old": "\\emph{phloem} toward", "new": "\\textbf{phloem} toward"}], "note": ""}
    )
    p = lx.propose(SPAN_SRC, _span(), "bold", lambda m: reply)
    assert p.error is None and "\\textbf{phloem} toward" in p.new_source


def test_reply_with_nothing_usable_is_an_error() -> None:
    p = lx.propose(SPAN_SRC, _span(), "bold", lambda m: "Sure, I would make it bold.")
    assert p.error and "neither" in p.error
