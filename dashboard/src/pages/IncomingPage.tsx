import { Paper } from "@blueskyproject/finch";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { api, type LedgerEntry, type NumberLedger, type Receipt, type ReviewChange, type ReviewRow, type ReviewView } from "../api";
import NumberGuard, { needsNumbers } from "../components/NumberGuard";
import Diff from "../components/Diff";
import { inline, md } from "../lib/markdown";
import { useEditor } from "../state";

// Review -> Incoming reviews: review/* branches that outside LLM sessions pushed under
// the AGENTS.md rules. Read the report, see each receipt checked against the source,
// take or leave each change, and finish with your own statement: the review folder and
// your decisions then come into the paper as one commit.

const GOOD = new Set(["found", "cited", "doi"]);

function Badge({ c }: { c?: Receipt["check"] }) {
  if (!c) return <span className="badge muted">not checked</span>;
  const cls = GOOD.has(c.status) ? "badge ok" : c.status === "by hand" ? "badge" : "badge bad";
  return (
    <span className={cls} title={c.note}>
      {c.status}
      {c.status === "found" && c.still_in_paper === false ? " (since changed)" : ""}
    </span>
  );
}

export default function IncomingPage() {
  const ed = useEditor();
  const nav = useNavigate();
  const name = ed.project?.name || "";
  const [rows, setRows] = useState<ReviewRow[]>([]);
  const [open, setOpen] = useState<ReviewView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [statement, setStatement] = useState("");
  const [why, setWhy] = useState<Record<string, string>>({});

  const load = useCallback(
    async (fetch = false) => {
      if (!name) return;
      setBusy(fetch ? "fetch" : null);
      try {
        const r = await api.reviews(name, fetch);
        setRows(r.reviews);
        if (r.fetch_error) setErr(`Could not fetch from GitHub: ${r.fetch_error}`);
        return r.reviews;
      } catch (e) {
        setErr((e as Error).message);
      } finally {
        setBusy(null);
      }
    },
    [name],
  );

  useEffect(() => {
    setOpen(null);
    load(true).then((r) => r?.[0] && api.review(name, r[0].id).then(setOpen, () => {}));
  }, [name, load]);

  if (!ed.project) return <div className="empty">No project open.</div>;

  // a change taken from a review rewrites files: save typing first, reload the open file after
  const act = async (label: string, fn: () => Promise<ReviewView>, touchesPaper = false) => {
    setErr(null);
    if (touchesPaper && ed.dirty && !(await ed.save())) return;
    setBusy(label);
    try {
      setOpen(await fn());
      load();
      if (touchesPaper) {
        await ed.refreshProject();
        if (ed.path) await ed.openFile(ed.path).catch(() => {});
      }
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Paper size="full" title={`Incoming reviews — ${ed.project.alias || name}`}>
      {err && <div className="error" onClick={() => setErr(null)}>{err}</div>}
      <div className="passes">
        <aside className="passes-side">
          <h3>Review branches</h3>
          <button onClick={() => load(true)} disabled={busy === "fetch"}>{busy === "fetch" ? "Fetching…" : "Fetch from GitHub"}</button>
          <ul className="pass-list">
            {rows.map((r) => (
              <li key={r.id} className={open?.id === r.id ? "active" : ""} onClick={() => api.review(name, r.id).then(setOpen, (e: Error) => setErr(e.message))}>
                <div><strong>{r.id}</strong></div>
                <div className="muted small">
                  {r.agent || "unknown session"} · {r.finished ? "finished" : `${r.decided}/${r.changes} decided`}
                </div>
              </li>
            ))}
            {!rows.length && <li className="muted small">No review branches. An outside session pushes one under the rules in AGENTS.md (Versions).</li>}
          </ul>
        </aside>
        <section className="pass-main">
          {!open && <div className="muted">Pick a review branch on the left.</div>}
          {open && (
            <ReviewDetail
              r={open}
              busy={busy}
              why={why}
              setWhy={setWhy}
              statement={statement}
              setStatement={setStatement}
              onTake={(c, ok) => act(c.sha, () => api.takeChange(name, open.id, c.sha, ok), true)}
              onLeave={(c) => act(c.sha, () => api.leaveChange(name, open.id, c.sha, why[c.sha] || ""))}
              onUndecide={(c) => act(c.sha, () => api.undecideChange(name, open.id, c.sha))}
              onFinish={() => act("finish", () => api.finishReview(name, open.id, statement), true)}
              onGo={async (file, line) => {
                await ed.jumpTo(file, line);
                nav("/write");
              }}
            />
          )}
        </section>
      </div>
    </Paper>
  );
}

function ReviewDetail({
  r, busy, why, setWhy, statement, setStatement, onTake, onLeave, onUndecide, onFinish, onGo,
}: {
  r: ReviewView;
  busy: string | null;
  why: Record<string, string>;
  setWhy: (f: (w: Record<string, string>) => Record<string, string>) => void;
  statement: string;
  setStatement: (s: string) => void;
  onTake: (c: ReviewChange, numbersChecked: boolean) => void;
  onLeave: (c: ReviewChange) => void;
  onUndecide: (c: ReviewChange) => void;
  onFinish: () => void;
  onGo: (file: string, line: number) => void;
}) {
  const report = useMemo(() => md(r.review.replace(/^## Action items[\s\S]*?(?=^## |(?![\s\S]))/im, "")), [r.review]);
  const transcript = useMemo(() => md(r.transcript), [r.transcript]);
  const changes = r.commits.filter((c) => c.kind === "paper");
  const open = changes.filter((c) => !c.decision).length;
  const byId = new Map(r.receipts.map((x) => [x.id, x]));
  const m = r.meta;
  const [checked, setChecked] = useState<Set<string>>(new Set()); // "numbers checked" per change
  const tick = (sha: string, v: boolean) =>
    setChecked((o) => {
      const x = new Set(o);
      if (v) x.add(sha);
      else x.delete(sha);
      return x;
    });
  return (
    <>
      <div className="review-bar">
        <strong>{r.id}</strong>
        <span className="muted small">
          {m.agent || "unknown session"}{m.author ? ` with ${m.author}` : ""} · started from {r.base?.slice(0, 8)}
          {m.compiled ? ` · ${m.compiled}` : ""}
        </span>
      </div>
      {r.problems.length > 0 && <div className="error">{r.problems.join(" · ")}</div>}
      {r.finished && (
        <div className="note">Finished: {r.finished.statement} <span className="muted small">(commit {r.finished.commit.slice(0, 8)})</span></div>
      )}

      {r.numbers && <Ledger n={r.numbers} onGo={onGo} />}

      <h3>Changes <span className="muted small">{changes.length - open} of {changes.length} decided</span></h3>
      {changes.map((c) => (
        <div key={c.sha} className={`change ${c.decision?.decision || ""}`}>
          <div className="review-bar">
            <strong>{c.finding || "—"}</strong> <span dangerouslySetInnerHTML={{ __html: inline(c.subject) }} />
            <span className="muted small">{c.author_decision || "no decision recorded in the session"}</span>
            <span className="spacer" />
            {!c.decision && !r.finished && (
              <>
                <input placeholder="why leave it (optional)" value={why[c.sha] || ""} onChange={(e) => setWhy((w) => ({ ...w, [c.sha]: e.target.value }))} />
                <button onClick={() => onLeave(c)} disabled={!!busy}>Leave</button>
                <button className="primary" onClick={() => onTake(c, checked.has(c.sha))}
                  disabled={!!busy || (needsNumbers(c.numbers) && !checked.has(c.sha))}
                  title={needsNumbers(c.numbers) && !checked.has(c.sha) ? "this change alters numbers: tick “numbers checked” first" : undefined}>
                  {busy === c.sha ? "Taking…" : "Take"}
                </button>
              </>
            )}
            {c.decision?.decision === "taken" && (
              <span className="badge ok">
                taken as {c.decision.landed_as?.slice(0, 8)}{c.decision.numbers_confirmed ? " · numbers confirmed" : ""}
              </span>
            )}
            {c.decision?.decision === "left" && (
              <>
                <span className="badge">left{c.decision.why ? `: ${c.decision.why}` : ""}</span>
                {!r.finished && <button className="link" onClick={() => onUndecide(c)}>undo</button>}
              </>
            )}
          </div>
          {!c.decision && !r.finished && <NumberGuard n={c.numbers} checked={checked.has(c.sha)} onChange={(v) => tick(c.sha, v)} />}
          <Diff text={c.diff} compact />
        </div>
      ))}

      <h3>Findings and receipts</h3>
      <table className="findings">
        <thead><tr><th>id</th><th>where</th><th>finding</th><th>receipts</th></tr></thead>
        <tbody>
          {r.findings.map((f) => {
            const w = /^(.+\.(?:tex|bib)):(\d+)/.exec(f.where || "");
            return (
              <tr key={f.id}>
                <td>{f.id} <span className="muted small">{f.severity}</span></td>
                <td>{w ? <button className="link where" onClick={() => onGo(w[1], Number(w[2]))}>{f.where}</button> : <span className="muted">{f.where}</span>}</td>
                <td>{f.finding}{f.suggestion && <div className="muted small">→ {f.suggestion}</div>}</td>
                <td>
                  {(f.receipts || []).map((id) => {
                    const x = byId.get(id);
                    return (
                      <div key={id} className="small" title={x?.quote || x?.what || ""}>
                        {id} {x?.kind} <Badge c={x?.check} /> <span className="muted">{x?.check?.note}</span>
                      </div>
                    );
                  })}
                  {!(f.receipts || []).length && <span className="badge">opinion: no receipt</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h3>Report</h3>
      <article className="pass-report" dangerouslySetInnerHTML={{ __html: report }} />
      <details>
        <summary><strong>Session transcript</strong> <span className="muted small">(summarized, as the session kept it)</span></summary>
        <article className="pass-report" dangerouslySetInnerHTML={{ __html: transcript }} />
      </details>

      {!r.finished && (
        <div className="finish">
          <h3>Finish this review</h3>
          <p className="muted small">
            The review folder (report, findings, receipts, transcript) and your decisions come into the paper as one commit,
            with your statement. {open ? `${open} change${open === 1 ? " is" : "s are"} not decided yet: they are recorded as such.` : ""}
          </p>
          <textarea rows={3} value={statement} onChange={(e) => setStatement(e.target.value)} placeholder="In your own words: what you read, what you kept, and why" />
          <button className="primary" onClick={onFinish} disabled={!statement.trim() || !!busy}>{busy === "finish" ? "Finishing…" : "Finish and record"}</button>
        </div>
      )}
    </>
  );
}

// The number ledger: every number in the LaTeX sources, on the branch against where it started.
function Ledger({ n, onGo }: { n: NumberLedger; onGo: (file: string, line: number) => void }) {
  const at = (e: LedgerEntry) => (
    <button className="link where" onClick={() => onGo(e.file, e.line)}>
      {e.file}:{e.line}
    </button>
  );
  const where = (e: LedgerEntry) => (e.in === "table" ? ` in table${e.label ? ` ${e.label}` : ""}` : e.in ? ` in ${e.in}` : "");
  return (
    <div className={`ledger ${n.clean ? "clean" : ""}`}>
      <h3>
        Numbers{" "}
        <span className="muted small">
          {n.counted.before} in the LaTeX sources where the branch started, {n.counted.after} on the branch
        </span>
      </h3>
      {n.clean && <div className="badge ok">no number changed, lost or added</div>}
      {n.lost.length > 0 && (
        <>
          <div><strong className="num-gone">Lost: {n.lost.length}</strong> <span className="muted small">(lines as they were where the branch started)</span></div>
          <ul>
            {n.lost.map((e, i) => (
              <li key={`l${i}`}>
                <span className="num-gone">{e.value}</span> {at(e)}
                {where(e)} <span className="muted small">{e.context}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {n.changed.length > 0 && (
        <>
          <div><strong>Changed: {n.changed.length}</strong></div>
          <ul>
            {n.changed.map((c, i) => (
              <li key={`c${i}`}>
                <span className="num-gone">{c.old.value}</span> → <span className="num-new">{c.new.value}</span> {at(c.new)}
                {where(c.new)} <span className="muted small">{c.new.context}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {n.added.length > 0 && (
        <details>
          <summary><strong className="num-new">New: {n.added.length}</strong> <span className="muted small">(lines on the branch)</span></summary>
          <ul>
            {n.added.map((e, i) => (
              <li key={`a${i}`}>
                <span className="num-new">{e.value}</span> {at(e)}
                {where(e)} <span className="muted small">{e.context}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
