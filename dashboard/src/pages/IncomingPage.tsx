import { Paper } from "@blueskyproject/finch";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, type FileChange, type LedgerEntry, type NumberLedger, type Receipt, type ReviewChange, type ReviewRow, type ReviewView } from "../api";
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
  // an error from an action on one change is shown on that change, where the click was
  const [cardErr, setCardErr] = useState<Record<string, string>>({});
  const act = async (label: string, fn: () => Promise<ReviewView>, touchesPaper = false) => {
    setErr(null);
    setCardErr((m) => {
      const x = { ...m };
      delete x[label];
      return x;
    });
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
      const msg = (e as Error).message;
      if (open?.commits.some((c) => c.sha === label)) {
        setCardErr((m) => ({ ...m, [label]: msg }));
        document.getElementById(`change-${label}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      } else setErr(msg);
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
              <li key={r.id} className={`${open?.id === r.id ? "active" : ""} ${r.finished ? "done" : ""}`}
                title={r.finished ? "finished: acted on" : undefined}
                onClick={() => api.review(name, r.id).then(setOpen, (e: Error) => setErr(e.message))}>
                <div><strong>{r.id}</strong>{r.finished ? <span className="badge">done</span> : null}</div>
                <div className="muted small">
                  {r.agent || "unknown session"} · {r.finished ? "finished" : `${r.decided}/${r.changes} decided`}
                  {r.open > 0 && <span className="badge open">{r.open} open</span>}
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
              onTake={(c, ok, withEarlier) => act(c.sha, () => api.takeChange(name, open.id, c.sha, ok, withEarlier), true)}
              onAlready={(c) => act(c.sha, () => api.alreadyChange(name, open.id, c.sha))}
              cardErr={cardErr}
              onLeave={(c) => act(c.sha, () => api.leaveChange(name, open.id, c.sha, why[c.sha] || ""))}
              onUndecide={(c) => act(c.sha, () => api.undecideChange(name, open.id, c.sha))}
              onFinish={(leaveOpen) => act("finish", () => api.finishReview(name, open.id, statement, leaveOpen), true)}
              onTakeAll={() => act("take-all", () => api.takeRemaining(name, open.id), true)}
              onLeaveAll={() =>
                act("leave-all", async () => {
                  let v = open;
                  for (const o of open.open) v = await api.leaveChange(name, open.id, o.sha, why[o.sha] || "left at finish");
                  return v;
                })
              }
              onReopen={() => act("reopen", () => api.reopenReview(name, open.id))}
              onFollowUp={() =>
                act("follow-up", async () => {
                  const v = await api.followUp(name, open.id);
                  await load();
                  return v;
                })
              }
              onOpenReview={(id) => api.review(name, id).then(setOpen, (e: Error) => setErr(e.message))}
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
  r, busy, why, setWhy, statement, setStatement, onTake, onLeave, onUndecide, onFinish, onTakeAll, onLeaveAll, onReopen,
  onFollowUp, onOpenReview, onGo, cardErr, onAlready,
}: {
  r: ReviewView;
  busy: string | null;
  why: Record<string, string>;
  setWhy: (f: (w: Record<string, string>) => Record<string, string>) => void;
  statement: string;
  setStatement: (s: string) => void;
  onTake: (c: ReviewChange, numbersChecked: boolean, withEarlier?: boolean) => void;
  onAlready: (c: ReviewChange) => void;
  cardErr: Record<string, string>;
  onLeave: (c: ReviewChange) => void;
  onUndecide: (c: ReviewChange) => void;
  onFinish: (leaveOpen: boolean) => void;
  onTakeAll: () => void;
  onLeaveAll: () => void;
  onReopen: () => void;
  onFollowUp: () => void;
  onOpenReview: (id: string) => void;
  onGo: (file: string, line: number) => void;
}) {
  const report = useMemo(() => md(r.review.replace(/^## Action items[\s\S]*?(?=^## |(?![\s\S]))/im, "")), [r.review]);
  const transcript = useMemo(() => md(r.transcript), [r.transcript]);
  const changes = r.commits.filter((c) => c.kind === "paper");
  const open = changes.filter((c) => !c.decision && !c.generated).length; // generated-only changes need no decision
  const decidable = changes.filter((c) => !c.generated);
  const bySha = new Map(changes.map((c) => [c.sha, c]));
  const [asking, setAsking] = useState(false); // the finish check: open changes listed, a choice needed
  useEffect(() => setAsking(false), [r.id, open]);
  const listRef = useRef<HTMLDivElement>(null);
  const goTo = (sha: string) => document.getElementById(`change-${sha}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  // the next open change below the top of the view, else the first one
  const nextOpen = () => {
    const els = r.open.map((o) => document.getElementById(`change-${o.sha}`)).filter(Boolean) as HTMLElement[];
    const el = els.find((e) => e.getBoundingClientRect().top > 80) || els[0];
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const notTaken = decidable.filter((c) => c.decision?.decision !== "taken");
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
    <div className={r.finished ? "review-done" : ""}>
      <div className="review-bar">
        <strong>{r.id}</strong>
        <span className="muted small">
          {m.agent || "unknown session"}{m.author ? ` with ${m.author}` : ""} · started from {r.base?.slice(0, 8)}
          {m.compiled ? ` · ${m.compiled}` : ""}
        </span>
      </div>
      {r.problems.length > 0 && !r.finished && <div className="error">{r.problems.join(" · ")}</div>}
      {r.finished && (
        <div className={`review-result ${notTaken.length ? "partial" : "complete"}`}>
          <div>
            <strong>Finished: took {r.counts.taken} of {r.counts.changes}</strong>{" "}
            <span className="muted small">(commit {r.finished.commit.slice(0, 8)}{r.finishes.length ? `, reopened ${r.finishes.length}×` : ""})</span>
          </div>
          <div className="small">{r.finished.statement}</div>
          {notTaken.length > 0 && (
            <>
              <div><strong>Not taken:</strong></div>
              <ul>
                {notTaken.map((c) => (
                  <li key={c.sha}>
                    <code>{c.sha.slice(0, 8)}</code> {c.subject}{" "}
                    <span className={c.decision ? "badge" : "badge open"}>{c.decision ? `left${c.decision.why ? `: ${c.decision.why}` : ""}` : "left open"}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
          <MainCheck r={r} />
          <div className="actions">
            <button onClick={onReopen} disabled={!!busy}>{busy === "reopen" ? "Reopening…" : "Reopen this review"}</button>
            {notTaken.length > 0 && (
              <button onClick={onFollowUp} disabled={!!busy}>
                {busy === "follow-up" ? "Making…" : `Follow-up with the ${notTaken.length} not taken`}
              </button>
            )}
            {r.followups.map((id) => (
              <button key={id} className="link" onClick={() => onOpenReview(id)}>open {id}</button>
            ))}
          </div>
        </div>
      )}
      {r.skipped && r.skipped.length > 0 && (
        <div className="error">
          Not offered in this follow-up (they no longer apply): {r.skipped.map((x) => `${x.sha.slice(0, 8)} ${x.subject}`).join("; ")}
        </div>
      )}

      {r.numbers && <Ledger n={r.numbers} onGo={onGo} />}

      <div className={`changes-head ${open ? "has-open" : ""}`}>
        <h3>
          Changes{" "}
          {open ? (
            <span className="open-count">{open} of {decidable.length} change{decidable.length === 1 ? "" : "s"} still open</span>
          ) : (
            <span className="muted small">all {decidable.length} decided</span>
          )}
        </h3>
        {r.generated_pending.length > 0 && !r.finished && (
          <span className="muted small">
            + {r.generated_pending.length} generated (taken at Finish, without asking)
          </span>
        )}
        {open > 0 && !r.finished && (
          <>
            <button onClick={nextOpen}>Next open ↓</button>
            <button className="primary" onClick={onTakeAll} disabled={!!busy}
              title="take every open change in branch order; stops at the first that does not apply or changes numbers">
              {busy === "take-all" ? "Taking…" : `Take all ${open} remaining`}
            </button>
          </>
        )}
      </div>
      {r.stopped && (
        <div className="error">
          Took {r.took_now?.length || 0}, then stopped at <button className="link" onClick={() => goTo(r.stopped!.sha)}>{r.stopped.sha.slice(0, 8)}</button>{" "}
          {r.stopped.subject}: {r.stopped.message}
        </div>
      )}
      <div ref={listRef}>
      {changes.map((c) => c.generated ? (
        <div key={c.sha} id={`change-${c.sha}`} className="change generated">
          <div className="review-bar">
            <span className="badge">generated</span>
            <code title={c.sha}>{c.sha.slice(0, 8)}</code>
            <span>{c.subject}</span>
            <span className="muted small">{c.generated_summary}</span>
            <span className="spacer" />
            <span className={c.decision ? "badge ok" : "badge"}>
              {c.decision ? (c.decision.already ? "in the paper already" : `taken at Finish as ${c.decision.landed_as?.slice(0, 8)}`) : "comes in at Finish"}
            </span>
          </div>
          <details>
            <summary className="small muted">the change ({c.generated_files.join(", ")})</summary>
            <Diff text={c.diff} compact />
          </details>
        </div>
      ) : (
        <div key={c.sha} id={`change-${c.sha}`} className={`change ${c.decision?.decision || "undecided"}`}>
          <div className="review-bar">
            {!c.decision && <span className="badge open">open</span>}
            <code title={c.sha}>{c.sha.slice(0, 8)}</code>
            <strong>{c.finding ? `${c.finding}${c.finding_part ? ` (${c.finding_part.n} of ${c.finding_part.of})` : ""}` : "—"}</strong>{" "}
            <span dangerouslySetInnerHTML={{ __html: inline(c.subject) }} />
            <span className="muted small">{c.author_decision || "no decision recorded in the session"}</span>
            <span className="spacer" />
            {!c.decision && !r.finished && (
              <>
                <input placeholder="why leave it (optional)" value={why[c.sha] || ""} onChange={(e) => setWhy((w) => ({ ...w, [c.sha]: e.target.value }))} />
                <button onClick={() => onLeave(c)} disabled={!!busy}>Leave</button>
                {(c.in_paper || c.superseded_by) && (
                  <button className="primary" onClick={() => onAlready(c)} disabled={!!busy}
                    title="record it as in the paper: nothing is applied">
                    Mark as in the paper
                  </button>
                )}
                {!c.in_paper && !c.superseded_by && (<>
                <button className={c.needs.length ? "" : "primary"} onClick={() => onTake(c, checked.has(c.sha))}
                  disabled={!!busy || (needsNumbers(c.numbers) && !checked.has(c.sha))}
                  title={needsNumbers(c.numbers) && !checked.has(c.sha) ? "this change alters numbers: tick “numbers checked” first" : undefined}>
                  {busy === c.sha ? "Taking…" : c.needs.length ? "Take alone" : "Take"}
                </button>
                {c.needs.length > 0 && (
                  <button className="primary" onClick={() => onTake(c, checked.has(c.sha), true)} disabled={!!busy}
                    title="one commit with this change and the earlier ones it builds on: the branch's final text">
                    Take with the {c.needs.length} earlier
                  </button>
                )}
                </>)}
              </>
            )}
            {c.decision?.decision === "taken" && c.decision.already && (
              <span className="badge ok">
                in the paper already{c.decision.superseded_by ? ` (overwritten by ${c.decision.superseded_by.slice(0, 8)})` : ""}
              </span>
            )}
            {c.decision?.decision === "taken" && !c.decision.already && (
              <span className="badge ok">
                taken as {c.decision.landed_as?.slice(0, 8)}
                {c.decision.with ? ` with ${c.decision.with.slice(0, 8)}` : ""}
                {c.decision.together_with ? ` with ${c.decision.together_with.length} earlier` : ""}
                {c.decision.numbers_confirmed ? " · numbers confirmed" : ""}
              </span>
            )}
            {c.decision?.decision === "left" && (
              <>
                <span className="badge">left{c.decision.why ? `: ${c.decision.why}` : ""}</span>
                {!r.finished && <button className="link" onClick={() => onUndecide(c)}>undo</button>}
              </>
            )}
          </div>
          {cardErr[c.sha] && (
            <div className="error card-error">
              {cardErr[c.sha]}
              {/touches numbers/.test(cardErr[c.sha]) && (
                <div>
                  <button className="primary" disabled={!!busy}
                    onClick={() => onTake(c, true, /written on top of|together/.test(cardErr[c.sha]) || c.needs.length > 0)}>
                    I checked these numbers: take
                  </button>
                </div>
              )}
            </div>
          )}
          {!c.decision && c.in_paper && (
            <div className="small needs">The paper already has this change (taken before, or made on main): nothing to take.</div>
          )}
          {!c.decision && c.superseded_by && (
            <div className="small needs">
              Overwritten later by <button className="link" onClick={() => goTo(c.superseded_by!)}>{c.superseded_by.slice(0, 8)}</button>,
              which the paper has: this intermediate version does not apply, and there is nothing to take.
            </div>
          )}
          {!c.decision && !c.applies && !c.superseded_by && !c.in_paper && (
            <div className="small needs">
              The paper's text of these files has changed since the review was written: this change does not apply as it stands.
            </div>
          )}
          {!c.decision && c.needs.length > 0 && (
            <div className="small needs">
              Written on top of {c.needs.length} earlier change{c.needs.length > 1 ? "s" : ""} the paper does not have:{" "}
              {c.needs.map((e, i) => (
                <span key={e.sha}>
                  {i > 0 ? ", " : ""}
                  <button className="link" onClick={() => goTo(e.sha)}>{e.sha.slice(0, 8)}</button>
                  <span className="muted"> ({e.decision || "open"})</span>
                </span>
              ))}
              . Taken alone it may not apply; “Take with the {c.needs.length} earlier” brings the branch's final text.
            </div>
          )}
          {c.builds_on.length > 0 && (
            <div className="small builds-on">
              builds on{" "}
              {c.builds_on.map((b, i) => {
                const e = bySha.get(b.sha);
                const st = e?.decision?.decision || "open";
                return (
                  <span key={b.sha}>
                    {i > 0 ? "; " : ""}
                    <button className="link" onClick={() => goTo(b.sha)}>{b.sha.slice(0, 8)}</button> <span className="muted">({st})</span>{" "}
                    via {b.files.map((x) => x.split("/").pop()).join(", ")}
                  </span>
                );
              })}{" "}
              — a further change, not a repeat
            </div>
          )}
          <Files r={r} c={c} />
          {!c.decision && !r.finished && <NumberGuard n={c.numbers} checked={checked.has(c.sha)} onChange={(v) => tick(c.sha, v)} />}
          <Diff text={c.diff} compact />
        </div>
      ))}
      </div>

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
            with your statement.
          </p>
          <textarea rows={3} value={statement} onChange={(e) => setStatement(e.target.value)} placeholder="In your own words: what you read, what you kept, and why" />
          {!asking && (
            <button className="primary" onClick={() => (open ? setAsking(true) : onFinish(false))} disabled={!statement.trim() || !!busy}>
              {busy === "finish" ? "Finishing…" : "Finish and record"}
            </button>
          )}
          {asking && (
            <div className="finish-check">
              <div>
                <strong className="open-count">{open} of {decidable.length} change{decidable.length === 1 ? " is" : "s are"} still open.</strong> Decide them first:
              </div>
              <ul>
                {r.open.map((o) => (
                  <li key={o.sha}>
                    <button className="link" onClick={() => goTo(o.sha)}><code>{o.sha.slice(0, 8)}</code></button> {o.subject}
                    {o.finding ? <span className="muted small"> ({o.finding})</span> : null}
                  </li>
                ))}
              </ul>
              <MainCheck r={r} />
              <div className="actions">
                <button className="primary" onClick={onTakeAll} disabled={!!busy}>Take all remaining</button>
                <button onClick={onLeaveAll} disabled={!!busy}>Leave all remaining</button>
                <button onClick={() => setAsking(false)}>Go back</button>
                <span className="spacer" />
                <button className="link danger" onClick={() => onFinish(true)} disabled={!!busy}
                  title="records them in decisions.json as left open at finish, by your choice">
                  finish anyway, with them open
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// The number ledger: every number in the LaTeX sources, on the branch against where it started.
export function Ledger({
  n, onGo, before = "where the branch started", after = "on the branch",
}: { n: NumberLedger; onGo: (file: string, line: number) => void; before?: string; after?: string }) {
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
          {n.counted.before} in the LaTeX sources {before}, {n.counted.after} {after}
        </span>
      </h3>
      {n.clean && <div className="badge ok">no number changed, lost or added</div>}
      {n.lost.length > 0 && (
        <>
          <div><strong className="num-gone">Lost: {n.lost.length}</strong> <span className="muted small">(lines as they were {before})</span></div>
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
          <summary><strong className="num-new">New: {n.added.length}</strong> <span className="muted small">(lines {after})</span></summary>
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

// The files a change touches: how, with line counts; images as before and after pictures.
function Files({ r, c }: { r: ReviewView; c: ReviewChange }) {
  if (!c.changes.length) return null;
  return (
    <div className="files small">
      {c.changes.map((f) => (
        <div key={f.path} className="file-row">
          <code>{f.path}</code> <span className="muted">{f.change}{f.binary ? ", binary" : f.lines ? `, +${f.lines.added} −${f.lines.removed}` : ""}</span>
          {f.generated && <span className="badge" title="written by a script: comes in at Finish, as the branch ends">generated, at Finish</span>}
          {f.image && <Thumbs r={r} c={c} f={f} />}
        </div>
      ))}
    </div>
  );
}

function Thumbs({ r, c, f }: { r: ReviewView; c: ReviewChange; f: FileChange }) {
  const ed = useEditor();
  const name = ed.project?.name || "";
  const [urls, setUrls] = useState<{ before: string | null; after: string | null }>({ before: null, after: null });
  useEffect(() => {
    let live = true;
    const made: string[] = [];
    Promise.all([
      f.change === "added" ? Promise.resolve(null) : api.reviewImage(name, r.id, c.sha, f.path, "before"),
      f.change === "deleted" ? Promise.resolve(null) : api.reviewImage(name, r.id, c.sha, f.path, "after"),
    ]).then(([before, after]) => {
      for (const u of [before, after]) if (u) made.push(u);
      if (live) setUrls({ before, after });
    });
    return () => {
      live = false;
      made.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [name, r.id, c.sha, f.path, f.change]);
  return (
    <div className="thumbs">
      <figure>
        {urls.before ? <a href={urls.before} target="_blank" rel="noreferrer"><img src={urls.before} alt="before" /></a> : <div className="muted">none</div>}
        <figcaption>before</figcaption>
      </figure>
      <figure>
        {urls.after ? <a href={urls.after} target="_blank" rel="noreferrer"><img src={urls.after} alt="after" /></a> : <div className="muted">none</div>}
        <figcaption>after {c.sha.slice(0, 8)}</figcaption>
      </figure>
    </div>
  );
}

// Files where the paper now differs from what the branch ends with.
function MainCheck({ r }: { r: ReviewView }) {
  if (!r.branch_vs_main.length) return null;
  return (
    <div className="warn small">
      {r.branch_vs_main.map((m) => (
        <div key={m.path}>
          main's <code>{m.path}</code> does not match the branch head
          {m.not_taken.length > 0 && <> (not taken: {m.not_taken.map((x) => x.sha.slice(0, 8)).join(", ")})</>}
        </div>
      ))}
    </div>
  );
}
