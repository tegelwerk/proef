// The last compile's errors and warnings, to pick from: tick the ones to fix and
// ask for fixes; each comes back as a proposal in the Compile lane (or a note when
// the fix lies outside the sources). Errors are ticked to begin with. A problem
// with a fix already open says so; the next compile drops the ones that are gone.

import { useEffect, useMemo, useState } from "react";
import { api, type LogLine } from "../api";
import { useEditor } from "../state";

function label(p: LogLine): string {
  if (p.kind === "box") return "box";
  if (p.key) return p.key_kind || "warning";
  return p.kind || "error";
}

export default function CompileProblems({ onFixed }: { onFixed: () => void }) {
  const ed = useEditor();
  const c = ed.lastCompile;
  const problems = useMemo<LogLine[]>(
    () => [...(c?.errors || []).map((e) => ({ ...e, kind: e.kind || ("error" as const) })), ...(c?.warnings || [])],
    [c],
  );
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const key = (p: LogLine, k: number) => p.id || `${k}`;
  useEffect(() => {
    // errors ticked to begin with
    setPicked(new Set(problems.flatMap((p, k) => (p.kind === "error" ? [key(p, k)] : []))));
  }, [problems]);
  const open = new Set(
    ed.proposals.filter((r) => r.kind === "compile-fix" && (r.status === "pending" || r.status === "note")).map((r) => r.problem_id),
  );
  // fixed since this compile: struck through until the next compile confirms it
  const since = c?.time || 0;
  const fixed = new Set(
    ed.proposals
      .filter((r) => r.kind === "compile-fix" && r.status === "accepted" && ((r as { accepted?: number }).accepted || 0) > since)
      .map((r) => r.problem_id),
  );
  const editedSince = ed.dirty || fixed.size > 0 || !!c?.stale;

  if (!ed.project) return null;
  if (!c) return <div className="problems muted small">Compile first: problems from the last compile are listed here.</div>;
  if (!problems.length)
    return (
      <div className="problems muted small">
        The last compile had no errors or warnings.
        {(c.stale || ed.dirty) && (
          <div className="stale-note small">
            The sources changed after it.{" "}
            <button className="link small" disabled={ed.compiling} onClick={() => ed.compile()}>
              {ed.compiling ? "compiling…" : "Compile again"}
            </button>
          </div>
        )}
      </div>
    );

  const toggle = (k: string) => setPicked((s) => {
    const n = new Set(s);
    if (n.has(k)) n.delete(k);
    else n.add(k);
    return n;
  });
  const pickKind = (kinds: string[] | null) =>
    setPicked(new Set(problems.flatMap((p, k) => (kinds === null || kinds.includes(label(p)) || kinds.includes(p.kind || "") ? [key(p, k)] : []))));
  const chosen = problems.filter((p, k) => picked.has(key(p, k)) && !(p.id && fixed.has(p.id)));

  const fix = async () => {
    setErr("");
    setBusy(`asking for ${chosen.length} fix${chosen.length === 1 ? "" : "es"}…`);
    try {
      await api.compileFixes(ed.project!.name, chosen, ed.settings.model || undefined);
      await ed.refreshProposals();
      onFixed();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  const errors = problems.filter((p) => p.kind === "error").length;
  return (
    <div className="problems">
      <div className="problems-bar">
        <strong>{errors} error{errors === 1 ? "" : "s"}, {problems.length - errors} warning{problems.length - errors === 1 ? "" : "s"}</strong>
        <span className="muted small">tick:</span>
        <button className="link small" onClick={() => pickKind(["error"])}>errors</button>
        <button className="link small" onClick={() => pickKind(["citation", "reference"])}>citations and references</button>
        <button className="link small" onClick={() => pickKind(null)}>all</button>
        <button className="link small" onClick={() => setPicked(new Set())}>none</button>
        <button className="primary" disabled={!chosen.length || !!busy} onClick={fix}>
          {busy || `Fix ${chosen.length} selected`}
        </button>
      </div>
      {editedSince && (
        <div className="stale-note small">
          {c?.stale && c.changed?.length
            ? `The sources changed after this compile (${c.changed.slice(0, 3).join(", ")}${c.changed.length > 3 ? "…" : ""}); this list may be out of date.`
            : "Edits since this compile: this list may be out of date."}{" "}
          <button className="link small" disabled={ed.compiling} onClick={() => ed.compile()}>
            {ed.compiling ? "compiling…" : "Compile again"}
          </button>
        </div>
      )}
      {err && <div className="error small">{err}</div>}
      <ul>
        {problems.map((p, k) => (
          <li key={key(p, k)} className={`problem ${p.kind} ${p.id && fixed.has(p.id) ? "fixed" : ""}`}>
            <input
              type="checkbox"
              disabled={!!(p.id && fixed.has(p.id))}
              checked={picked.has(key(p, k)) && !(p.id && fixed.has(p.id))}
              onChange={() => toggle(key(p, k))}
            />
            <span className={`badge kind-${p.kind}`}>{label(p)}</span>
            {p.file && p.line ? (
              <button className="link" onClick={() => ed.jumpTo(p.file!, p.line!)}>{p.file}:{p.line}</button>
            ) : (
              <span className="muted small">{p.file || "no place"}</span>
            )}
            <span className="msg">{p.message}</span>
            {p.id && fixed.has(p.id) ? (
              <span className="muted small"> · fixed, compile to confirm</span>
            ) : (
              p.id && open.has(p.id) && <span className="muted small"> · fix open</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
