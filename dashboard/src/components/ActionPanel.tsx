// The current item of the review queue, under the editor: one open proposal
// at a time (oldest first, the order the remarks were made), with its diff and
// the decision buttons. Notes (answers to questions) appear here too, to be
// dismissed. The next item comes up as soon as one is decided.

import { useEffect, useMemo, useState } from "react";
import type { Proposal } from "../api";
import { useEditor } from "../state";
import { usageText } from "../usage";
import Diff from "./Diff";
import ParaDiff, { isRegion, regionText } from "./ParaDiff";

const OPEN = new Set(["pending", "note"]);

export default function ActionPanel({ onGoTo }: { onGoTo: (p: Proposal) => void }) {
  const ed = useEditor();
  const [skip, setSkip] = useState(0);
  const [busy, setBusy] = useState(false);
  const queue = useMemo(
    () => ed.proposals.filter((p) => OPEN.has(p.status)).sort((a, b) => a.created - b.created),
    [ed.proposals],
  );
  const current = queue.length ? queue[skip % queue.length] : null;

  // a new item at the front of the queue, or the queue shrinking, resets the skip
  useEffect(() => {
    if (skip >= queue.length) setSkip(0);
  }, [queue.length, skip]);

  const decide = async (fn: (id: string) => Promise<void>) => {
    if (!current || busy) return;
    setBusy(true);
    try {
      await fn(current.id);
    } finally {
      setBusy(false);
    }
  };

  if (!current) {
    const failed = ed.proposals.filter((p) => p.status === "failed" || p.status === "error").length;
    return (
      <div className="action-panel empty-queue">
        <span className="muted">Nothing to decide.</span>
        {failed > 0 && <span className="muted small"> {failed} remark(s) could not be turned into edits; see Review.</span>}
      </div>
    );
  }

  const isNote = current.status === "note";
  return (
    <div className={`action-panel ${isNote ? "is-note" : ""}`}>
      <header>
        <span className="said">“{current.instruction}”</span>
        {current.file && (
          <button className="link" onClick={() => onGoTo(current)} title="show in the source and the PDF">
            {current.file}:{current.line_start}
          </button>
        )}
        <span className="muted small" title={usageText(current)}>
          {current.region ? regionText(current) : current.kind} · {current.model}
        </span>
        <span className="queue-pos muted small">
          {queue.length > 1 ? `${(skip % queue.length) + 1} of ${queue.length} open` : "1 open"}
        </span>
      </header>
      <div className="action-body">
        {(current.clauses?.length || 0) > 1 && (
          <ol className="clauses muted small">{current.clauses!.map((c, i) => <li key={i}>{c}</li>)}</ol>
        )}
        {!!current.warnings?.length && <div className="warn small">Check: {current.warnings.join("; ")}</div>}
        {current.note && <div className="note">{current.note}</div>}
        {current.diff && (isRegion(current) ? <ParaDiff proposal={current} /> : <Diff text={current.diff} compact />)}
      </div>
      <div className="actions">
        {isNote ? (
          <button className="primary" disabled={busy} onClick={() => decide(ed.reject)}>Dismiss</button>
        ) : (
          <>
            <button className="primary" disabled={busy} onClick={() => decide(ed.accept)}>{busy ? "Applying…" : "Accept"}</button>
            <button disabled={busy} onClick={() => decide(ed.reject)}>Reject</button>
          </>
        )}
        {queue.length > 1 && (
          <button disabled={busy} onClick={() => setSkip((s) => s + 1)}>Skip for now</button>
        )}
      </div>
    </div>
  );
}
