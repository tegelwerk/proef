// A region rewrite, paragraph by paragraph: before on the left, after on the
// right, changed words marked; unchanged paragraphs folded away.

import { Fragment, useState, type ReactNode } from "react";
import type { Proposal } from "../api";
import { paraDiff, wordCount, type ParaRow } from "../paraDiff";
import { wordDiff, type Piece } from "../wordDiff";

function marks(pieces: Piece[], cls: string): ReactNode {
  return pieces.map((p, k) =>
    p.changed && p.text.trim() ? <mark key={k} className={cls}>{p.text}</mark> : <Fragment key={k}>{p.text}</Fragment>,
  );
}

function Change({ row }: { row: Extract<ParaRow, { kind: "change" }> }) {
  if (row.old !== null && row.new !== null) {
    const d = wordDiff(row.old, row.new);
    return (
      <>
        <div className="para old">{marks(d.old, "word-del")}</div>
        <div className="para new">{marks(d.new, "word-add")}</div>
      </>
    );
  }
  return (
    <>
      <div className={`para ${row.old !== null ? "old" : "empty"}`}>{row.old !== null ? <mark className="word-del">{row.old}</mark> : <span className="muted small">(new)</span>}</div>
      <div className={`para ${row.new !== null ? "new" : "empty"}`}>{row.new !== null ? <mark className="word-add">{row.new}</mark> : <span className="muted small">(removed)</span>}</div>
    </>
  );
}

function Same({ row }: { row: Extract<ParaRow, { kind: "same" }> }) {
  const [open, setOpen] = useState(false);
  if (open)
    return (
      <>
        {row.paras.map((p, k) => (
          <Fragment key={k}>
            <div className="para same">{p}</div>
            <div className="para same">{p}</div>
          </Fragment>
        ))}
      </>
    );
  return (
    <button className="fold" onClick={() => setOpen(true)}>
      ⋯ {row.paras.length} unchanged paragraph{row.paras.length > 1 ? "s" : ""} ({wordCount(row.paras.join(" "))} words)
    </button>
  );
}

export function EditParas({ old, now, inserted = false }: { old: string; now: string; inserted?: boolean }) {
  const rows = paraDiff(old, now);
  const added = wordCount(now) - wordCount(old);
  return (
    <div className="paradiff">
      <div className="para-head muted small">{inserted ? "Around it" : `Before · ${wordCount(old)} words`}</div>
      <div className="para-head muted small">{inserted ? `Inserted · ${added} words` : `After · ${wordCount(now)} words`}</div>
      {rows.map((r, k) => (r.kind === "same" ? <Same key={k} row={r} /> : <Change key={k} row={r} />))}
    </div>
  );
}

// "summarize · at the end of section 1 Introduction · from inbox 1"
export function regionText(p: Proposal): string {
  const at = p.where === "end" ? "at the end of " : p.where === "start" ? "at the start of " : "";
  return `${p.op} · ${at}${p.region}${p.material?.length ? ` · from ${p.material.join(", ")}` : ""}`;
}

// true when a proposal reads better paragraph by paragraph than as a line diff
export function isRegion(p: Proposal): boolean {
  return !!p.region || (p.edits || []).some((e) => e.old.length > 800 || e.new.length > 800);
}

export default function ParaDiff({ proposal }: { proposal: Proposal }) {
  const parts = proposal.parts?.length
    ? proposal.parts
    : [{ file: proposal.file || "", edits: proposal.edits || [], where: proposal.where || undefined }];
  return (
    <div className="paradiffs">
      {parts.map((pt, i) => (
        <div key={i}>
          {parts.length > 1 && <div className="muted small">{pt.file}</div>}
          {(pt.edits || []).map((e, k) => (
            <EditParas key={k} old={e.old} now={e.new} inserted={!!pt.where && pt.where !== "replace"} />
          ))}
        </div>
      ))}
    </div>
  );
}
