// A unified diff, coloured by line, with the words that changed underlined.
//
// Each run of removed lines followed by a run of added lines is compared word
// by word (wordDiff); the changed words are marked inside the red and green
// lines. A run with nothing on the other side (a pure deletion or insertion)
// is marked whole.

import { Fragment, type ReactNode } from "react";
import { wordDiff, type Piece } from "../wordDiff";

type Line = { kind: "file" | "hunk" | "add" | "del" | "ctx"; text: string };

function classify(ln: string): Line {
  if (ln.startsWith("+++") || ln.startsWith("---")) return { kind: "file", text: ln };
  if (ln.startsWith("@@")) return { kind: "hunk", text: ln };
  if (ln.startsWith("+")) return { kind: "add", text: ln.slice(1) };
  if (ln.startsWith("-")) return { kind: "del", text: ln.slice(1) };
  return { kind: "ctx", text: ln.startsWith(" ") ? ln.slice(1) : ln };
}

// Split pieces of a joined block back into lines (on "\n").
function toLines(pieces: Piece[]): Piece[][] {
  const lines: Piece[][] = [[]];
  for (const p of pieces) {
    const parts = p.text.split("\n");
    parts.forEach((part, k) => {
      if (k > 0) lines.push([]);
      if (part) lines[lines.length - 1].push({ text: part, changed: p.changed });
    });
  }
  return lines;
}

function renderPieces(pieces: Piece[], cls: string): ReactNode {
  return pieces.map((p, k) =>
    p.changed && p.text.trim() ? <mark key={k} className={cls}>{p.text}</mark> : <Fragment key={k}>{p.text}</Fragment>,
  );
}

// compact: no file or hunk headers, and only `context` unchanged lines around
// each change (for small panels, where the change itself must be in view).
export default function Diff({ text, compact = false, context = 1 }: { text: string; compact?: boolean; context?: number }) {
  if (!text) return null;
  let lines = text.replace(/\n$/, "").split("\n").map(classify);
  if (compact) {
    const near = (i: number) =>
      lines.slice(Math.max(0, i - context), i + context + 1).some((l) => l.kind === "add" || l.kind === "del");
    lines = lines.filter((l, i) => l.kind === "add" || l.kind === "del" || (l.kind === "ctx" && near(i)));
  }
  const out: ReactNode[] = [];
  let k = 0;
  while (k < lines.length) {
    const ln = lines[k];
    if (ln.kind !== "del" && ln.kind !== "add") {
      out.push(
        <span key={k} className={ln.kind === "file" ? "diff-file" : ln.kind === "hunk" ? "diff-hunk" : "diff-ctx"}>
          {ln.kind === "ctx" ? " " + ln.text : ln.text}
          {"\n"}
        </span>,
      );
      k++;
      continue;
    }
    // a block: removed lines, then added lines
    const dels: string[] = [], adds: string[] = [];
    const start = k;
    while (k < lines.length && lines[k].kind === "del") dels.push(lines[k++].text);
    while (k < lines.length && lines[k].kind === "add") adds.push(lines[k++].text);
    const d = wordDiff(dels.join("\n"), adds.join("\n"));
    const delLines = dels.length ? toLines(d.old) : [];
    const addLines = adds.length ? toLines(d.new) : [];
    delLines.forEach((pieces, i) =>
      out.push(
        <span key={`${start}-d${i}`} className="diff-del">
          {"-"}
          {adds.length ? renderPieces(pieces, "word-del") : <mark className="word-del">{dels[i]}</mark>}
          {"\n"}
        </span>,
      ),
    );
    addLines.forEach((pieces, i) =>
      out.push(
        <span key={`${start}-a${i}`} className="diff-add">
          {"+"}
          {dels.length ? renderPieces(pieces, "word-add") : <mark className="word-add">{adds[i]}</mark>}
          {"\n"}
        </span>,
      ),
    );
  }
  return <pre className="diff">{out}</pre>;
}
