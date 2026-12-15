import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { api, type NumberChange, type RulesView, type SweepStatus, type SuggestionState } from "../api";
import { laneOf, type Lane } from "../components/ActionPanel";
import { useNavigate } from "react-router";
import Diff from "../components/Diff";
import NumberGuard, { mergeNumbers, needsNumbers } from "../components/NumberGuard";
import ParaDiff, { isRegion, regionText } from "../components/ParaDiff";
import { useEditor } from "../state";
import { usageText } from "../usage";

const SHOW = ["pending", "note", "error", "failed", "accepted", "rejected", "resolved", "undone"] as const;

export default function ReviewPage({ lane }: { lane: Lane }) {
  const ed = useEditor();
  const nav = useNavigate();
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [touched, setTouched] = useState<Set<string>>(new Set()); // decided here: stay in view
  const [checked, setChecked] = useState<Set<string>>(new Set()); // "numbers checked" ticks
  const tick = (id: string, v: boolean) =>
    setChecked((c) => {
      const n = new Set(c);
      if (v) n.add(id);
      else n.delete(id);
      return n;
    });
  if (!ed.project) return <div className="empty">No project open.</div>;
  const mine = ed.proposals.filter((p) => laneOf(p) === lane);
  const rows = mine
    .filter((p) => filter === "all" || touched.has(p.id) || ["pending", "note", "error", "failed"].includes(p.status))
    .sort((a, b) => SHOW.indexOf(a.status) - SHOW.indexOf(b.status) || b.created - a.created);
  const pending = mine.filter((p) => p.status === "pending");
  const groups = new Map<string, { label: string; source: string; n: number; numbers: NumberChange }>();
  for (const p of pending) {
    if (!p.group) continue;
    const g = groups.get(p.group) || { label: p.group_label || p.group, source: p.source || "", n: 0, numbers: mergeNumbers([]) };
    g.n += 1;
    g.numbers = mergeNumbers([g.numbers, p.numbers]);
    groups.set(p.group, g);
  }

  return (
    <Paper size="full" title={`${lane === "remarks" ? "Your remarks" : lane === "compile" ? "Compile fixes" : "Suggestions"} — ${ed.project.name}`}>
      <div className="review-bar">
        <label><input type="radio" checked={filter === "open"} onChange={() => setFilter("open")} /> open</label>
        <label><input type="radio" checked={filter === "all"} onChange={() => setFilter("all")} /> all</label>
        <button onClick={() => ed.refreshProposals()}>Refresh</button>
        {pending.length > 1 && (
          <button title="edits that change numbers are skipped unless their numbers are ticked"
            onClick={async () => { for (const p of pending) { if (needsNumbers(p.numbers) && !checked.has(p.id)) continue; setTouched((t) => new Set(t).add(p.id)); await ed.accept(p.id, checked.has(p.id)); } }}>Accept all {pending.length}</button>
        )}
      </div>
      {lane === "suggestions" && (
        <>
          <LookOver project={ed.project.name} onStarted={() => ed.watchSuggestions()} proposals={ed.proposals.length} />
          <StyleCheck project={ed.project.name} onStarted={() => ed.watchSuggestions()} proposals={ed.proposals.length} />
          <Consistency project={ed.project.name} onStarted={() => ed.watchSuggestions()} />
        </>
      )}
      {[...groups].filter(([, g]) => g.n > 1).map(([id, g]) => (
        <div key={id} className="group-bar">
          <span><strong>{g.label}</strong> <span className="muted small">{g.source} · {g.n} places</span></span>
          <button className="primary" disabled={g.numbers.changed && !checked.has(`g:${id}`)} onClick={() => ed.acceptGroup(id, checked.has(`g:${id}`))}>Accept all {g.n}</button>
          <button onClick={() => ed.rejectGroup(id)}>Dismiss all</button>
          <NumberGuard n={g.numbers} checked={checked.has(`g:${id}`)} onChange={(v) => tick(`g:${id}`, v)} />
        </div>
      ))}
      {!rows.length && (
        <div className="muted">
          {lane === "remarks"
            ? "Nothing to review. Talk while selecting text on the Write page."
            : lane === "compile"
              ? "No compile fixes. On Write, the Compile tab lists the problems of the last compile to pick from."
              : "No suggestions open."}
        </div>
      )}
      {rows.map((p) => (
        <article key={p.id} className={`proposal ${p.status}`}>
          <header>
            <span className="said">“{p.instruction}”</span>
            {p.source && <span className={`badge conf-${p.confidence || "medium"}`}>{p.source} · {p.confidence || "medium"}</span>}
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
          {p.kind === "flag" && p.span && <blockquote className="flag-quote">{p.span}</blockquote>}
          {p.diff && (isRegion(p) ? <ParaDiff proposal={p} /> : <Diff text={p.diff} />)}
          {p.status === "pending" && <NumberGuard n={p.numbers} checked={checked.has(p.id)} onChange={(v) => tick(p.id, v)} />}
          {p.status === "pending" && p.kind === "flag" && (
            <div className="actions">
              <button className="primary" onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.accept(p.id); }}>Done</button>
              <button onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.reject(p.id); }}>Dismiss</button>
            </div>
          )}
          {p.status === "pending" && p.kind !== "flag" && (
            <div className="actions">
              <button className="primary" disabled={needsNumbers(p.numbers) && !checked.has(p.id)}
                title={needsNumbers(p.numbers) && !checked.has(p.id) ? "this edit changes numbers: tick “numbers checked” first" : undefined}
                onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.accept(p.id, checked.has(p.id)); }}>Accept</button>
              <button onClick={() => { setTouched((t) => new Set(t).add(p.id)); ed.reject(p.id); }}>Reject</button>
            </div>
          )}
          {p.commit && (
            <div className="muted small">
              commit {p.commit}
              {p.status === "accepted" && (
                <>
                  {" · "}
                  <button className="link small" onClick={() => ed.rollback({ proposal: p.id })} title="reverse this change; everything since stays">
                    undo this edit
                  </button>
                </>
              )}
            </div>
          )}
        </article>
      ))}
    </Paper>
  );
}

// Look over recent changes: follow-ups elsewhere and house-style rules, on request
// (and by itself every so many accepted edits, as proef-context.yaml says)
function LookOver({ project, onStarted, proposals }: { project: string; onStarted: () => void; proposals: number }) {
  const [s, setS] = useState<SweepStatus | null>(null);
  const [stats, setStats] = useState<SuggestionState["stats"]>({});
  const [fu, setFu] = useState(true);
  const [rules, setRules] = useState(true);
  const [err, setErr] = useState("");
  const load = () => {
    api.sweepStatus(project).then(setS, (e: Error) => setErr(e.message));
    api.suggestions(project).then((x) => setStats(x.stats), () => {});
  };
  useEffect(load, [project, proposals]);
  useEffect(() => {
    if (!s?.running) return;
    const t = setTimeout(load, 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s]);
  if (!s) return null;
  const since = s.since ? new Date(s.since * 1000).toLocaleString() : "the start";
  const last = s.last;
  return (
    <div className="lookover">
      <div>
        <strong>Look over recent changes</strong>{" "}
        <span className="muted small">
          since {since}: {s.accepted_since} accepted edit{s.accepted_since === 1 ? "" : "s"}, {s.changed_lines} changed line{s.changed_lines === 1 ? "" : "s"}
          {s.changed_files.length ? ` in ${s.changed_files.join(", ")}` : ""}
        </span>
      </div>
      <div className="lookover-row">
        <label><input type="checkbox" checked={fu} onChange={(e) => setFu(e.target.checked)} /> follow-ups elsewhere</label>
        <label><input type="checkbox" checked={rules} onChange={(e) => setRules(e.target.checked)} /> house-style rules</label>
        <button
          className="primary"
          disabled={s.running || !s.changed_lines || (!fu && !rules)}
          onClick={async () => {
            setErr("");
            try {
              setS(await api.sweep(project, fu, rules));
              onStarted();
            } catch (e) {
              setErr((e as Error).message);
            }
          }}
        >
          {s.running ? "Looking…" : "Look now"}
        </button>
        {last && !s.running && (
          <span className="muted small">
            last look: {last.error || `${last.follow_ups} follow-up${last.follow_ups === 1 ? "" : "s"}, ${last.rules} rule${last.rules === 1 ? "" : "s"}${last.note ? ` — ${last.note}` : ""}`}
          </span>
        )}
      </div>
      <Learning project={project} s={s} onChange={load} />
      {!!Object.keys(stats).length && (
        <div className="muted small">
          Kept so far:{" "}
          {Object.entries(stats).map(([src, v]) => `${src} ${v.accepted} of ${v.accepted + v.dismissed}`).join(" · ")}
        </div>
      )}
      {err && <div className="error small">{err}</div>}
    </div>
  );
}

// House style over the sections that changed (by itself after a compile, if on)
function StyleCheck({ project, onStarted, proposals }: { project: string; onStarted: () => void; proposals: number }) {
  const [v, setV] = useState<RulesView | null>(null);
  const [err, setErr] = useState("");
  const load = () => api.rules(project).then(setV, (e: Error) => setErr(e.message));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, proposals]);
  useEffect(() => {
    if (!v?.running) return;
    const t = setTimeout(load, 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v]);
  if (!v) return null;
  const on = v.rules.filter((r) => !r.muted).length;
  const start = async (everything: boolean) => {
    setErr("");
    try {
      await api.checkRules(project, everything);
      onStarted();
      setTimeout(load, 300);
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <div className="lookover">
      <div>
        <strong>House style</strong>{" "}
        <span className="muted small">
          {on} of {v.rules.length} rules on;{" "}
          {v.changed.length ? `changed since the last check: ${v.changed.join(", ")}` : "nothing changed since the last check"}
        </span>
      </div>
      <div className="lookover-row">
        <button className="primary" disabled={v.running || !v.changed.length} onClick={() => start(false)}>
          {v.running ? "Checking…" : "Check changed sections"}
        </button>
        <button disabled={v.running} onClick={() => start(true)}>Check everything</button>
        {v.last && !v.running && (
          <span className="muted small">
            last check: {v.last.error || `${v.last.fixes} fix${v.last.fixes === 1 ? "" : "es"}, ${v.last.flags} flag${v.last.flags === 1 ? "" : "s"}`}
          </span>
        )}
      </div>
      {err && <div className="error small">{err}</div>}
    </div>
  );
}

// Consistency across the paper: plain checks run after every compile; numbers and
// claims need the model and the whole source, so they run on request
function Consistency({ project, onStarted }: { project: string; onStarted: () => void }) {
  const [v, setV] = useState<Awaited<ReturnType<typeof api.consistency>> | null>(null);
  const [err, setErr] = useState("");
  const load = () => api.consistency(project).then(setV, (e: Error) => setErr(e.message));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);
  useEffect(() => {
    if (!v?.running) return;
    const t = setTimeout(load, 2000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v]);
  if (!v) return null;
  const last = v.last;
  return (
    <div className="lookover">
      <div>
        <strong>Consistency</strong>{" "}
        <span className="muted small">
          figures never referenced, missing labels and acronyms after every compile; numbers and claims on request
        </span>
      </div>
      <div className="lookover-row">
        <button
          className="primary"
          disabled={v.running}
          onClick={async () => {
            setErr("");
            try {
              setV({ ...v, running: (await api.checkConsistency(project)).running });
              onStarted();
            } catch (e) {
              setErr((e as Error).message);
            }
          }}
        >
          {v.running ? "Reading the paper…" : "Check numbers and claims"}
        </button>
        {last && !v.running && (
          <span className="muted small">
            last check: {last.error || `${last.flags} flag${last.flags === 1 ? "" : "s"} from the model, ${last.plain.flags} plain, ${last.plain.resolved} resolved`}
          </span>
        )}
      </div>
      {err && <div className="error small">{err}</div>}
    </div>
  );
}

// Where rule learning stands: it ends by itself (full, or settled after looks whose
// rules were not kept), or is frozen in the settings; "learn again" restarts it
function Learning({ project, s, onChange }: { project: string; s: SweepStatus; onChange: () => void }) {
  const l = s.learning;
  if (!l) return null;
  const text = {
    learning: `learning house-style rules (${l.learned} of at most ${l.max_learned}; settles after ${l.settle_after} looks with none kept, now ${l.quiet})`,
    settled: `rule learning has settled (${l.learned} learned): looks now bring follow-ups only`,
    full: `rule learning is complete: ${l.learned} rules learned, the most allowed`,
    frozen: "rule learning is off (Paper → Context)",
  }[l.state];
  return (
    <div className="muted small">
      {text}
      {(l.state === "settled" || l.state === "full") && (
        <>
          {" "}
          <button className="link small" onClick={async () => { await api.learnAgain(project); onChange(); }}>learn again</button>
        </>
      )}
      {" · "}
      {s.open_suggestions} suggestion{s.open_suggestions === 1 ? "" : "s"} open
      {s.open_suggestions >= s.max_open ? ` (the most allowed: background checks pause until some are decided)` : ` of at most ${s.max_open}`}
    </div>
  );
}
