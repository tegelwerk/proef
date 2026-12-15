import { Paper } from "@blueskyproject/finch";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { api, type Digest, type DigestCommit, type DigestRow, type FileChange } from "../api";
import Diff from "../components/Diff";
import { md } from "../lib/markdown";
import { useEditor } from "../state";
import { Ledger } from "./IncomingPage";

// Review -> Changes on main: coworkers change the paper on main directly (Overleaf's
// GitHub sync, by hand, any tool). Nothing waits for anyone: each pull that brings
// commits in leaves a digest here — who changed what, the files and pictures, the
// numbers that moved — and, on request, a summary in plain words. Mark it read.

const when = (t: number) => new Date(t * 1000).toLocaleString();

export default function MainPage() {
  const ed = useEditor();
  const nav = useNavigate();
  const name = ed.project?.name || "";
  const [rows, setRows] = useState<DigestRow[]>([]);
  const [open, setOpen] = useState<Digest | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [since, setSince] = useState("");

  const load = useCallback(async () => {
    if (!name) return [];
    const r = await api.digests(name).catch((e: Error) => {
      setErr(e.message);
      return null;
    });
    setRows(r?.digests || []);
    return r?.digests || [];
  }, [name]);

  useEffect(() => {
    setOpen(null);
    load().then((r) => r[0] && api.digest(name, r[0].id).then(setOpen, () => {}));
  }, [name, load]);

  if (!ed.project) return <div className="empty">No project open.</div>;

  const act = async (label: string, fn: () => Promise<Digest>) => {
    setErr(null);
    setBusy(label);
    try {
      setOpen(await fn());
      await load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const pull = async () => {
    setErr(null);
    setBusy("pull");
    try {
      const r = await api.pull(name);
      if (r.pulled) await ed.openProject(name);
      ed.say(r.pulled ? `Pulled ${r.pulled} version${r.pulled === 1 ? "" : "s"}` : "Already up to date");
      const list = await load();
      if (r.digest) setOpen(await api.digest(name, r.digest.id));
      else if (!open && list[0]) setOpen(await api.digest(name, list[0].id));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Paper size="full" title={`Changes on main — ${ed.project.alias || name}`}>
      {err && <div className="error" onClick={() => setErr(null)}>{err}</div>}
      <div className="passes">
        <aside className="passes-side">
          <button className="primary" onClick={pull} disabled={!!busy}>{busy === "pull" ? "Pulling…" : "Pull from GitHub"}</button>
          <p className="muted small">
            Coworkers may change main directly (Overleaf, by hand). Nothing is held back: each pull that brings changes in leaves a
            digest here.
          </p>
          <ul className="pass-list">
            {rows.map((r) => (
              <li key={r.id} className={`${open?.id === r.id ? "active" : ""} ${r.read ? "done" : ""}`} onClick={() => api.digest(name, r.id).then(setOpen, (e: Error) => setErr(e.message))}>
                <div>
                  <strong>{when(r.created)}</strong> {!r.read && <span className="badge open">unread</span>}
                </div>
                <div className="muted small">
                  {r.counts.commits} commit{r.counts.commits === 1 ? "" : "s"}
                  {r.counts.outside !== r.counts.commits ? ` (${r.counts.outside} from outside proef)` : ""} · {r.authors.join(", ") || "made in proef"}
                  {r.numbers_clean === false && <span className="badge">numbers moved</span>}
                </div>
              </li>
            ))}
            {!rows.length && <li className="muted small">No digests yet. Pull, or make one between two versions below.</li>}
          </ul>
          <div className="small">
            <input placeholder="since version (sha)" value={since} onChange={(e) => setSince(e.target.value.trim())} />
            <button disabled={!since || !!busy} onClick={() => act("make", () => api.makeDigest(name, since))}>Digest since</button>
          </div>
        </aside>
        <section className="pass-main">
          {!open && <div className="muted">Pick a digest on the left.</div>}
          {open && (
            <DigestView
              d={open}
              busy={busy}
              onSummarise={() => act("summary", () => api.summariseDigest(name, open.id))}
              onRead={(v) => act("read", () => api.readDigest(name, open.id, v))}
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

function DigestView({
  d, busy, onSummarise, onRead, onGo,
}: {
  d: Digest;
  busy: string | null;
  onSummarise: () => void;
  onRead: (read: boolean) => void;
  onGo: (file: string, line: number) => void;
}) {
  const summary = useMemo(() => (d.summary ? md(d.summary.text) : ""), [d.summary]);
  return (
    <>
      <div className="review-bar">
        <strong>
          {d.counts.commits} commit{d.counts.commits === 1 ? "" : "s"}, {d.counts.files} file{d.counts.files === 1 ? "" : "s"}
        </strong>
        <span className="muted small">
          {d.before.slice(0, 8)} → {d.after.slice(0, 8)} · {d.why === "pull" ? "came in with a pull" : "asked for"} · {d.authors.join(", ") || "made in proef"}
        </span>
        <span className="spacer" />
        <button onClick={onSummarise} disabled={!!busy}>{busy === "summary" ? "Summarising…" : d.summary ? "Summarise again" : "Summarise"}</button>
        {d.read ? (
          <>
            <span className="badge ok">read by {d.read.by.split(" <")[0]}</span>
            <button className="link" onClick={() => onRead(false)}>mark unread</button>
          </>
        ) : (
          <button className="primary" onClick={() => onRead(true)} disabled={!!busy}>Mark read</button>
        )}
      </div>
      {d.summary && (
        <>
          <article className="pass-report" dangerouslySetInnerHTML={{ __html: summary }} />
          <div className="muted small">
            Written by a model from the diff{d.summary.truncated ? " (the diff was long: only its first part was read)" : ""}. Check it against
            the commits below.
          </div>
        </>
      )}
      <Ledger n={d.numbers} onGo={onGo} before={`before (${d.before.slice(0, 8)})`} after={`after (${d.after.slice(0, 8)})`} />
      <h3>Commits</h3>
      {d.commits.map((c) => (
        <Commit key={c.sha} d={d} c={c} />
      ))}
    </>
  );
}

function Commit({ d, c }: { d: Digest; c: DigestCommit }) {
  const moved = c.numbers.changed;
  return (
    <div className="change">
      <div className="review-bar">
        <code title={c.sha}>{c.sha.slice(0, 8)}</code>
        <strong>{c.subject}</strong>
        <span className="muted small">
          {c.author.split(" <")[0]} · {new Date(c.time).toLocaleString()}
        </span>
        <span className={c.via === "outside" ? "badge" : "badge ok"}>{c.via === "outside" ? "made outside proef" : "made in proef"}</span>
        {moved && <span className="badge open">numbers: {[...c.numbers.removed.map((x) => `−${x.value}`), ...c.numbers.added.map((x) => `+${x.value}`)].slice(0, 6).join(" ")}</span>}
      </div>
      <div className="files small">
        {c.changes.map((f) => (
          <div key={f.path} className="file-row">
            <code>{f.path}</code>{" "}
            <span className="muted">{f.change}{f.binary ? ", binary" : f.lines ? `, +${f.lines.added} −${f.lines.removed}` : ""}</span>
            {f.image && <Pics d={d} c={c} f={f} />}
          </div>
        ))}
      </div>
      {c.diff && (
        <details>
          <summary className="small">the change</summary>
          <Diff text={c.diff} compact />
        </details>
      )}
    </div>
  );
}

function Pics({ d, c, f }: { d: Digest; c: DigestCommit; f: FileChange }) {
  const ed = useEditor();
  const name = ed.project?.name || "";
  const [urls, setUrls] = useState<{ before: string | null; after: string | null }>({ before: null, after: null });
  useEffect(() => {
    let live = true;
    const made: string[] = [];
    Promise.all([
      f.change === "added" ? Promise.resolve(null) : api.digestImage(name, d.id, c.sha, f.path, "before"),
      f.change === "deleted" ? Promise.resolve(null) : api.digestImage(name, d.id, c.sha, f.path, "after"),
    ]).then(([before, after]) => {
      for (const u of [before, after]) if (u) made.push(u);
      if (live) setUrls({ before, after });
    });
    return () => {
      live = false;
      made.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [name, d.id, c.sha, f.path, f.change]);
  return (
    <div className="thumbs">
      <figure>
        {urls.before ? <img src={urls.before} alt="before" /> : <div className="muted">none</div>}
        <figcaption>before</figcaption>
      </figure>
      <figure>
        {urls.after ? <img src={urls.after} alt="after" /> : <div className="muted">none</div>}
        <figcaption>after {c.sha.slice(0, 8)}</figcaption>
      </figure>
    </div>
  );
}
