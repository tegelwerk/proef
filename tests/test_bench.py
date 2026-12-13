from __future__ import annotations

import json
import re

from tegel_proef import bench

# An oracle that answers each task as a careful editor would, from the source window it is shown.
ANSWERS = {
    "say fibres": [("sclerenchyma fibers", "sclerenchyma fibres")],
    "fibres, and fix the verb": [("A cap of sclerenchyma fibers sits", "A cap of sclerenchyma fibres sit")],
    "make this sentence shorter": [
        ("Voice annotation lets an expert name tissues while pointing at them.", "Voice lets experts name tissues.")
    ],
    "citation to Evert": [("separated by a thin cambium.", "separated by a thin cambium~\\cite{evert}.")],
    "spell out micro-CT": [("Micro-CT gives", "Micro computed tomography (micro-CT) gives")],
    "American spelling": [("toward the centre", "toward the center")],
    "delete this sentence": [("Ring artifacts\nand drying cracks are not anatomy and are labelled as artifacts. ", "")],
    "bold instead of italic": [("\\emph{phloem} toward", "\\textbf{phloem} toward")],
    "scale bar": [("and pith.}", "and pith. Scale bar 200 µm.}")],
}


def oracle(messages):
    said = re.search(r"What they said: (['\"])(.*?)\1\n", messages[-1]["content"]).group(2)
    for key, edits in sorted(ANSWERS.items(), key=lambda kv: -len(kv[0])):  # most specific first
        if key in said:
            return json.dumps({"edits": [{"old": o, "new": n} for o, n in edits], "note": ""})
    return json.dumps({"edits": [], "note": "no edit: a question"})


def test_oracle_scores_full_marks() -> None:
    rows = bench.run(oracle)
    bad = [r for r in rows if not (r["valid"] and r["right"] and r["intact"])]
    assert not bad, bad
    assert bench.summarise(rows)["right"] == 1.0


def test_sloppy_model_is_caught() -> None:
    def sloppy(messages):  # paraphrases instead of copying, and wipes a label
        return json.dumps({"edits": [{"old": "a thing that is not in the source", "new": "x"}]})

    def vandal(messages):
        return (
            json.dumps({"edits": [{"old": "\\label{fig:section}", "new": ""}]})
            if "scale bar" in messages[-1]["content"]
            else oracle(messages)
        )

    s = bench.summarise(bench.run(sloppy))
    assert s["valid"] < 0.2 and s["right"] < 0.2
    rows = {r["task"]: r for r in bench.run(vandal)}
    assert rows["caption"]["right"] is False and rows["caption"]["intact"] is False
