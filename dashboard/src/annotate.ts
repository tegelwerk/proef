// One spoken result -> W3C Web Annotations, one per clause.
//
// Targets per clause:
// - the PDF things stem linked to the clause's "this"/"these" (text spans,
//   figures, drawn boxes);
// - the source-editor selection held when the key went down, for every
//   clause that has no PDF target ("make this shorter" with text selected
//   in the source);
// - a PDF selection held when the key went down, for clauses with no target
//   at all, so "fix the grammar" works without saying "this".
//
// Two more things travel with a remark without being places: the Inbox item
// selected when the key went down (material to write from), and the editor
// cursor (where new text goes when the remark says "here"). A remark with no
// place at all is still sent, whole: it may name one ("summarize section 2"),
// and the server finds it.

import type { PdfPaneHandle, Target } from "./components/PdfPane";
import type { Result } from "./voice";

export type PressContext = {
  editor?: { path: string; from: number; to: number; text: string; line: number } | null;
  pdf?: { item: string; text: string; page: number } | null;
  cursor?: { path: string; pos: number; line: number; focused: boolean } | null;
  inbox?: { id: string; name: string } | null;
};

export type Built = { annotations: Record<string, unknown>[]; targets: Target[]; untargeted: string[] };

function sourceTarget(ed: NonNullable<PressContext["editor"]>): Target {
  return {
    kind: "source",
    page: 0,
    label: `${ed.path}:${ed.line} “${ed.text.slice(0, 50)}${ed.text.length > 50 ? "…" : ""}”`,
    "stem:kind": "source",
    source: ed.path,
    selector: [
      { type: "TextPositionSelector", start: ed.from, end: ed.to },
      { type: "TextQuoteSelector", exact: ed.text },
    ],
  };
}

export function buildAnnotations(r: Result, pdf: PdfPaneHandle | null): Built {
  const ctx = r.context as PressContext;
  const all: Target[] = [];
  const annotations: Record<string, unknown>[] = [];
  const untargeted: string[] = [];
  const clauses = r.clauses.length ? r.clauses : [{ index: 0, text: r.text, links: r.links.map((_, j) => j) }];

  clauses.forEach((c, k) => {
    const targets: Target[] = [];
    for (const j of c.links) {
      const l = r.links[j];
      const t = l && pdf?.targetFor(l, r.words);
      if (t) targets.push({ ...t, word: l.word, word_index: l.word_index, method: l.event_type || l.method });
    }
    if (!targets.length && ctx.editor) targets.push(sourceTarget(ctx.editor));
    if (!targets.length && ctx.pdf && pdf) {
      const t = pdf.targetFor({ word: "", word_index: -1, item: ctx.pdf.item, method: "selection" }, r.words);
      if (t) targets.push({ ...t, method: "selection" });
    }
    if (!targets.length) {
      untargeted.push(c.text);
      return;
    }
    all.push(...targets);
    annotations.push({
      "@context": "http://www.w3.org/ns/anno.jsonld",
      id: `urn:stem:${r.utteranceId}:${k}`,
      type: "Annotation",
      motivation: "editing",
      created: new Date().toISOString(),
      body: { type: "TextualBody", value: c.text, purpose: "editing" },
      target: targets.map((t) =>
        t.kind === "source"
          ? { "stem:kind": "source", source: t.source, selector: t.selector }
          : {
              source: t.source,
              selector: t.selector,
              "stem:kind": t.kind,
              ...(t.figure ? { "stem:figure": t.figure } : {}),
              "stem:rects": t.rects,
              "stem:link": { word: t.word, word_index: t.word_index, method: t.method, unit: t.unit },
            },
      ),
      "stem:utterance": { id: r.utteranceId, text: r.text, session: r.sessionId ?? null },
    });
  });
  const extras: Record<string, unknown>[] = [];
  if (ctx.inbox) extras.push({ "stem:kind": "inbox", "stem:item": ctx.inbox.id, "stem:name": ctx.inbox.name });
  if (!annotations.length && r.text.trim()) {
    if (ctx.cursor) extras.push({ "stem:kind": "cursor", source: ctx.cursor.path, "stem:position": ctx.cursor.pos });
    annotations.push({
      "@context": "http://www.w3.org/ns/anno.jsonld",
      id: `urn:stem:${r.utteranceId}:0`,
      type: "Annotation",
      motivation: "editing",
      created: new Date().toISOString(),
      body: { type: "TextualBody", value: r.text, purpose: "editing" },
      target: extras,
      "stem:utterance": { id: r.utteranceId, text: r.text, session: r.sessionId ?? null },
    });
    return { annotations, targets: all, untargeted: [] };
  }
  for (const a of annotations) (a.target as unknown[]).push(...extras);
  return { annotations, targets: all, untargeted };
}
