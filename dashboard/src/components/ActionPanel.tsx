// The current item of the review queue, under the editor: one open proposal
// at a time, with its diff and the decision buttons. Remarks come first, oldest
// first; then suggestions (repeats of a change, follow-ups), in document order.
// Notes (answers to questions) appear here too, to be dismissed.
//
// Keys, outside text fields: Tab accepts and goes to the next, Esc dismisses,
// Shift+Tab skips. After a key, the source and PDF jump to the next item.

import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import type { Proposal } from "../api";
import { useEditor } from "../state";
import { usageText } from "../usage";
import Diff from "./Diff";
import NumberGuard, { needsNumbers } from "./NumberGuard";
import ParaDiff, { isRegion, regionText } from "./ParaDiff";

const OPEN = new Set(["pending", "note"]);
const SUGGESTED = new Set(["repeat", "follow-up", "style-rule", "flag"]);
export const isSuggestion = (p: Proposal) => p.kind !== "compile-fix" && (!!p.source || SUGGESTED.has(p.kind || ""));
export type Lane = "remarks" | "suggestions" | "compile";
export const laneOf = (p: Proposal): Lane => (p.kind === "compile-fix" ? "compile" : isSuggestion(p) ? "suggestions" : "remarks");

function order(a: Proposal, b: Proposal): number {
  const sa = isSuggestion(a), sb = isSuggestion(b);
  if (sa !== sb) return sa ? 1 : -1;
  if (!sa) return a.created - b.created;
  return (a.file || "").localeCompare(b.file || "") || (a.line_start || 0) - (b.line_start || 0);
}

// what the page (voice commands, PDF markers) can do with the queue
export type ActionPanelHandle = {
  accept: () => boolean;
  dismiss: () => boolean;
  skip: () => boolean;
  why: () => string;
  focus: (id: string) => void;
};

type Props = { lane: Lane; onGoTo: (p: Proposal) => void; onCurrent?: (p: Proposal | null, open: Proposal[]) => void };

// One lane of the queue: the author's spoken remarks, or the suggestions nobody asked
// for. The two never mix, so suggestions cannot bury what was asked for.
const ActionPanel = forwardRef<ActionPanelHandle, Props>(function ActionPanel({ lane, onGoTo, onCurrent }, ref) {
  const ed = useEditor();
  const [skip, setSkip] = useState(0);
  const [busy, setBusy] = useState(false);
  const [numbersOk, setNumbersOk] = useState<Set<string>>(new Set()); // "numbers checked" ticks
  const queue = useMemo(
    () => ed.proposals.filter((p) => OPEN.has(p.status) && laneOf(p) === lane).sort(order),
    [ed.proposals, lane],
  );
  useEffect(() => setSkip(0), [lane]);
  const current = queue.length ? queue[skip % queue.length] : null;
  const group = current?.group ? queue.filter((p) => p.group === current.group && p.status === "pending") : [];
  const follow = useRef(false); // a key was used: show the next item in the source and PDF

  useEffect(() => {
    onCurrent?.(current, queue);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id, queue]);

  useEffect(() => {
    if (follow.current && current) {
      follow.current = false;
      onGoTo(current);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id]);

  // a new item at the front of the queue, or the queue shrinking, resets the skip
  useEffect(() => {
    if (skip >= queue.length) setSkip(0);
  }, [queue.length, skip]);

  // accepting an edit that changes numbers carries the author's tick (the server refuses it without)
  const acceptCur = (id: string) => ed.accept(id, numbersOk.has(id));
  const decide = async (fn: (id: string) => Promise<void>) => {
    if (!current || busy) return;
    setBusy(true);
    try {
      await fn(current.id);
    } finally {
      setBusy(false);
    }
  };

  // Tab, Esc, Shift+Tab, unless typing in a field (the source editor counts as a field
  // only while it has a selection, so Tab still leaves it otherwise)
  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e: KeyboardEvent) => {
    if (!current || busy || (e.key !== "Tab" && e.key !== "Escape")) return;
    const t = e.target as HTMLElement | null;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT")) return;
    if (t?.closest(".cm-editor") && (getSelection()?.toString() || "").length > 0) return;
    e.preventDefault();
    e.stopPropagation();
    follow.current = true;
    if (e.key === "Escape") decide(ed.reject);
    else if (e.shiftKey) setSkip((s) => s + 1);
    else if (current.status === "note") decide(ed.reject);
    else decide(acceptCur);
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", h, true);
    return () => window.removeEventListener("keydown", h, true);
  }, []);

  useImperativeHandle(ref, () => ({
    accept() {
      if (!current || busy) return false;
      follow.current = true;
      decide(current.status === "note" ? ed.reject : acceptCur); // a flag's accept is "done"
      return true;
    },
    dismiss() {
      if (!current || busy) return false;
      follow.current = true;
      decide(ed.reject);
      return true;
    },
    skip() {
      if (queue.length < 2) return false;
      follow.current = true;
      setSkip((s) => s + 1);
      return true;
    },
    why() {
      if (!current) return "nothing open";
      const parts = [current.note, current.warnings?.join("; "), current.source && `${current.source}, ${current.confidence || "medium"} confidence`];
      return parts.filter(Boolean).join(" — ") || current.instruction;
    },
    focus(id: string) {
      const k = queue.findIndex((p) => p.id === id);
      if (k < 0) return;
      follow.current = true;
      setSkip(k);
    },
  }));

  if (!current) {
    const failed = ed.proposals.filter((p) => p.status === "failed" || p.status === "error").length;
    return (
      <div className="action-panel empty-queue">
        <span className="muted">
          {lane === "remarks"
            ? "Nothing to decide. Select or point, hold the talk key and say what should change."
            : lane === "compile"
              ? "No fixes open. Tick problems on the left and ask for fixes."
              : "No suggestions open."}
        </span>
        {lane === "remarks" && failed > 0 && <span className="muted small"> {failed} remark(s) could not be turned into edits; see Review.</span>}
      </div>
    );
  }

  const isNote = current.status === "note";
  const isFlag = current.kind === "flag";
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
          {current.region ? regionText(current) : current.kind}
          {current.model ? ` · ${current.model}` : ""}
        </span>
        {current.source && (
          <span className={`badge conf-${current.confidence || "medium"}`} title="where this suggestion comes from, and how sure it is">
            {current.source} · {current.confidence || "medium"}
          </span>
        )}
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
        {isFlag && current.span && <blockquote className="flag-quote">{current.span}</blockquote>}
        {current.diff && (isRegion(current) ? <ParaDiff proposal={current} /> : <Diff text={current.diff} compact />)}
        <NumberGuard
          n={current.numbers}
          checked={numbersOk.has(current.id)}
          onChange={(v) =>
            setNumbersOk((o) => {
              const x = new Set(o);
              if (v) x.add(current.id);
              else x.delete(current.id);
              return x;
            })
          }
        />
      </div>
      <div className="actions">
        {isNote ? (
          <button className="primary" disabled={busy} onClick={() => decide(ed.reject)}>Dismiss</button>
        ) : isFlag ? (
          <>
            <button className="primary" disabled={busy} onClick={() => decide(acceptCur)} title="looked at: counts as useful">Done</button>
            <button disabled={busy} onClick={() => decide(ed.reject)} title="not useful: counts against its rule">Dismiss</button>
          </>
        ) : (
          <>
            <button className="primary" disabled={busy || (needsNumbers(current.numbers) && !numbersOk.has(current.id))}
              onClick={() => decide(acceptCur)}>{busy ? "Applying…" : "Accept"}</button>
            <button disabled={busy} onClick={() => decide(ed.reject)}>Reject</button>
          </>
        )}
        {queue.length > 1 && (
          <button disabled={busy} onClick={() => setSkip((s) => s + 1)}>Skip for now</button>
        )}
        {group.length > 1 && (
          <>
            <span className="sep" />
            <button disabled={busy} onClick={() => { setBusy(true); ed.acceptGroup(current.group!).finally(() => setBusy(false)); }}>
              Accept all {group.length}
            </button>
            <button disabled={busy} onClick={() => { setBusy(true); ed.rejectGroup(current.group!).finally(() => setBusy(false)); }}>
              Dismiss all {group.length}
            </button>
          </>
        )}
        <span className="keys muted small">{isFlag ? "Tab done" : "Tab accept"} · Esc dismiss · Shift+Tab skip</span>
      </div>
    </div>
  );
});

export default ActionPanel;
