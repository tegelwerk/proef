// node --test --experimental-strip-types src/wordDiff.test.ts   (npm test)
import test from "node:test";
import assert from "node:assert/strict";
import { wordDiff } from "./wordDiff.ts";

const marked = (o: string, n: string) => {
  const d = wordDiff(o, n);
  const f = (ps: { text: string; changed: boolean }[]) => ps.filter((p) => p.changed).map((p) => p.text.trim());
  return { old: f(d.old), new: f(d.new) };
};

test("a replaced phrase is one marked run", () => {
  assert.deepEqual(marked("sclerenchyma fibers sits outside", "sclerenchyma fibres sit outside"), { old: ["fibers sits"], new: ["fibres sit"] });
});

test("only the LaTeX command name changes", () => {
  assert.deepEqual(marked("with \\emph{phloem} toward", "with \\textbf{phloem} toward"), { old: ["emph"], new: ["textbf"] });
});

test("words kept in a rewrite are not marked, whitespace never anchors", () => {
  const m = marked("Voice annotation lets an expert name tissues while pointing at them.", "Experts name tissues by voice while pointing.");
  assert.deepEqual(m.old, ["Voice annotation lets an expert", "at them"]);
  assert.deepEqual(m.new, ["Experts", "by voice"]);
});

test("an insertion across lines keeps the line break", () => {
  const d = wordDiff("a thin cambium.\nA cap", "a thin cambium~\\cite{evert}.\nA cap");
  assert.deepEqual(d.new.filter((p) => p.changed).map((p) => p.text), ["~\\cite{evert}"]);
  assert.equal(d.new.map((p) => p.text).join(""), "a thin cambium~\\cite{evert}.\nA cap");
  assert.equal(d.old.map((p) => p.text).join(""), "a thin cambium.\nA cap");
});
