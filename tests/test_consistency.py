"""Consistency across the paper: plain flags after a compile, numbers and claims on request."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tegel_proef import consistency as cs
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

BODY = r"""\section{Introduction}
We reach 95\% accuracy. The XRF maps are normalised. Grapevine anatomy is mapped by
X-ray fluorescence (XRF) and segmented with a vision transformer (ViT). ViT models need data.
A vision transformer (ViT) again. See Figure~\ref{fig:missing} and $ABC$ in math.
GPU and DNA are common. The TLA comes back: TLA, TLA.

\begin{figure}\caption{Unused.}\label{fig:unused}\end{figure}
\begin{figure}\caption{Used.}\label{fig:used}\end{figure}
Figure~\ref{fig:used} shows it.

\section{Results}
Accuracy was 91\% on held-out petioles.
"""


def make(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "blank")
    main = p.root / p.main
    text = main.read_text()
    main.write_text(text.replace("\\end{document}", BODY + "\\end{document}") if "\\end{document}" in text else BODY)
    return p


def test_plain_checks(tmp_path: Path):
    p = make(tmp_path)
    got = {(f["rule"], f["why"]) for f in cs.plain(p)}
    assert ("consistency:unreferenced", "The figure labelled fig:unused is never referenced in the text") in got
    assert not any("fig:used" in w for _, w in got)
    assert ("consistency:missing-label", "no \\label{fig:missing} anywhere in the paper") in got
    assert any(
        r == "consistency:acronym-order" and w.startswith("XRF is used here before its definition") for r, w in got
    )
    assert any(r == "consistency:acronym-order" and w == "ViT is defined again here" for r, w in got)
    assert any(r == "consistency:acronym-undefined" and w.startswith("TLA is used 3 times") for r, w in got)
    words = " ".join(w for _, w in got)
    assert "GPU" not in words and "DNA" not in words and "ABC" not in words  # common, or in math


class ConsLLM:
    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], False

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            return (
                "<flag><kind>numbers</kind><quote>We reach 95\\% accuracy.</quote><other>Accuracy was 91\\% on held-out petioles.</other><why>95% here, 91% in the results</why></flag>"
                "<flag><kind>claims</kind><quote>nowhere in the paper</quote><why>x</why></flag>"
            )

        return complete


def test_model_flags_and_resolving(tmp_path: Path):
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=ConsLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "blank"})
    p = ProjectStore(str(tmp_path)).get("paper")
    main = p.root / p.main
    main.write_text(main.read_text().replace("\\end{document}", BODY + "\\end{document}"))
    out = c.post("/projects/paper/consistency/check?wait=true").json()
    assert out["flags"] == 1 and out["plain"]["flags"] >= 4 and any("not found once" in d for d in out["dropped"])
    flags = [r for r in c.get("/projects/paper/proposals").json() if r.get("source") == "consistency"]
    nums = next(r for r in flags if r["rule_id"] == "consistency:numbers")
    assert (
        nums["kind"] == "flag"
        and "compare «Accuracy was 91\\% on held-out petioles.»" in nums["note"]
        and "main.tex:" in nums["note"]
    )
    # reference the unused figure: its flag is resolved by the next plain run
    main.write_text(
        main.read_text().replace(
            "Figure~\\ref{fig:used} shows it.", "Figures~\\ref{fig:used} and~\\ref{fig:unused} show it."
        )
    )
    assert cs.run_plain(p)["resolved"] == 1
    unref = [r for r in p.proposals().values() if r.get("rule_id") == "consistency:unreferenced"]
    assert [r["status"] for r in unref] == ["resolved"]
    rows = {r["id"]: r for r in c.get("/projects/paper/rules").json()["rules"]}
    assert rows["consistency:numbers"]["kind"] == "consistency"
