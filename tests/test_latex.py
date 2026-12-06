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
    assert sp and sp.line_start == 6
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
    assert "   6| A cap of sclerenchyma" in llm.seen[0][1]["content"]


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
    assert sp.synctex_line == 6 and sp.line_start == 6 and sp.text == "phloem"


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
