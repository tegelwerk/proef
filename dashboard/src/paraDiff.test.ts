// node --test --experimental-strip-types src/paraDiff.test.ts   (npm test)
import assert from "node:assert/strict";
import { test } from "node:test";
import { paraDiff, splitParas } from "./paraDiff.ts";

test("splits on blank lines and ignores whitespace-only paragraphs", () => {
  assert.deepEqual(splitParas("a b\nc\n\n  \n\nd\n"), ["a b\nc", "d"]);
});

test("collapses unchanged paragraphs and pairs changed ones in order", () => {
  const rows = paraDiff("one\n\ntwo long\n\nthree\n\nfour", "one\n\ntwo short\n\nfour");
  assert.deepEqual(rows, [
    { kind: "same", paras: ["one"] },
    { kind: "change", old: "two long", new: "two short" },
    { kind: "change", old: "three", new: null },
    { kind: "same", paras: ["four"] },
  ]);
});

test("treats re-wrapped text as unchanged", () => {
  const rows = paraDiff("a b\nc", "a\nb c");
  assert.deepEqual(rows, [{ kind: "same", paras: ["a\nb c"] }]);
});

test("shows an insertion alone", () => {
  const rows = paraDiff("x\n\ny", "x\n\nnew\n\ny");
  assert.deepEqual(rows[1], { kind: "change", old: null, new: "new" });
});
