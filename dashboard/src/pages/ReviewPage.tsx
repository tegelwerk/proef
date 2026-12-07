import { Paper } from "@blueskyproject/finch";
import { useState } from "react";
import { useNavigate } from "react-router";
import Diff from "../components/Diff";
import ParaDiff, { isRegion, regionText } from "../components/ParaDiff";
import { useEditor } from "../state";
import { usageText } from "../usage";

const SHOW = ["pending", "note", "error", "failed", "accepted", "rejected"] as const;

export default function ReviewPage() {
  const ed = useEditor();
  const nav = useNavigate();
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [touched, setTouched] = useState<Set<string>>(new Set()); // decided here: stay in view
  if (!ed.project) return <div className="empty">No project open.</div>;
  const rows = ed.proposals
    .filter((p) => filter === "all" || touched.has(p.id) || ["pending", "note", "error", "failed"].includes(p.status))
    .sort((a, b) => SHOW.indexOf(a.status) - SHOW.indexOf(b.status) || b.created - a.created);
  const pending = ed.proposals.filter((p) => p.status === "pending");

  return (
    <Paper size="full" title={`Proposals — ${ed.project.name}`}>
      <div className="review-bar">
        <label><input type="radio" checked={filter === "open"} onChange={() => setFilter("open")} /> open</label>
        <label><input type="radio" checked={filter === "all"} onChange={() => setFilter("all")} /> all</label>
        <button onClick={() => ed.refreshProposals()}>Refresh</button>
        {pending.length > 1 && (
          <button onClick={async () => { for (const p of pending) { setTouched((t) => new Set(t).add(p.id)); await ed.accept(p.id); } }}>Accept all {pending.length}</button>
        )}
      </div>
      {!rows.length && <div className="muted">Nothing to review. Talk while selecting text on the Write page.</div>}
      {rows.map((p) => (
        <article key={p.id} className={`proposal ${p.status}`}>
          <header>
            <span className="said">“{p.instruction}”</span>
            <span className={`badge ${p.status}`}>{p.status}</span>
          </header>
          {p.utterance && p.utterance.trim() !== p.instruction.trim() && <div className="muted small">from: “{p.utterance}”</div>}
          {p.file && (
            <div className="where">
              <button className="link" onClick={async () => { await ed.jumpTo(p.file!, p.line_start || 1); nav("/write"); }}>
                {p.file}:{p.line_start}{p.line_end && p.line_end !== p.line_start ? `–${p.line_end}` : ""}
              </button>
              <span className="muted small"> {p.region ? regionText(p) : `${p.kind} · found by ${p.method}`} · {p.model}{usageText(p) ? ` · ${usageText(p)}` : ""}</span>
            </div>
          )}
          {(p.clauses?.length || 0) > 1 && (
            <ol className="clauses muted small">{p.clauses!.map((c, i) => <li key={i}>{c}</li>)}</ol>
          )}
          {!!p.warnings?.length && <div className="warn small">Check: {p.warnings.join("; ")}</div>}
          {p.note && <div className="note">{p.note}</div>}
          {p.error && <div className="error">{p.error}</div>}
          {p.diff && (isRegion(p) ? <ParaDiff proposal={p} /> : <Diff text={p.diff} />)}
          {p.status === "pending" && (
            <div className="actions">
              <button className="primary" onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.accept(p.id); }}>Accept</button>
              <button onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.reject(p.id); }}>Reject</button>
            </div>
          )}
          {p.commit && <div className="muted small">commit {p.commit}</div>}
        </article>
      ))}
    </Paper>
  );
}
