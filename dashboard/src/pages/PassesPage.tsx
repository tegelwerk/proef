import { Paper } from "@blueskyproject/finch";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { api, type PassItem, type PassReport, type PassesView } from "../api";
import { useEditor } from "../state";

// Review -> Full-paper passes: the whole paper (and, if asked, its PDF) to the model with
// one focus; back comes a Markdown report with action items to tick off and jump to.

function md(text: string): string {
  return DOMPurify.sanitize(marked.parse(text, { async: false, gfm: true }) as string);
}

function inline(text: string): string {
  return DOMPurify.sanitize(marked.parseInline(text, { async: false }) as string);
}

const when = (t: number) => new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

export default function PassesPage() {
  const ed = useEditor();
  const nav = useNavigate();
  const name = ed.project?.name || "";
  const [view, setView] = useState<PassesView | null>(null);
  const [preset, setPreset] = useState("consistency");
  const [prompt, setPrompt] = useState("");
  const [withPdf, setWithPdf] = useState(false);
  const [modelAlias, setModelAlias] = useState("");
  const [open, setOpen] = useState<PassReport | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!name) return;
    try {
      const v = await api.passes(name);
      setView(v);
      return v;
    } catch (e) {
      setErr((e as Error).message);
    }
  }, [name]);

  useEffect(() => {
    setOpen(null);
    load().then((v) => {
      const first = v?.passes.find((x) => x.status !== "failed");
      if (first) api.pass(name, first.id).then(setOpen, () => {});
    });
  }, [name, load]);

  // the preset's prompt, to read and change before running
  useEffect(() => {
    const p = view?.presets.find((x) => x.key === preset);
    if (p) setPrompt(p.prompt);
  }, [preset, view?.presets]);

  // while a pass runs, look again every few seconds
  const runningId = view?.running || (open?.status === "running" ? open.id : null);
  useEffect(() => {
    if (!runningId) return;
    const t = setInterval(async () => {
      const v = await load();
      if (open && open.status === "running") {
        const r = await api.pass(name, open.id).catch(() => null);
        if (r) setOpen(r);
      } else if (v && !v.running) clearInterval(t);
    }, 3000);
    return () => clearInterval(t);
  }, [runningId, open, name, load]);

  if (!ed.project) return <div className="empty">No project open.</div>;

  const run = async () => {
    setErr(null);
    setBusy(true);
    try {
      const r = await api.startPass(name, { preset, prompt, with_pdf: withPdf, model: modelAlias || null });
      setOpen(r);
      await load();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const tick = async (it: PassItem) => {
    if (!open) return;
    setOpen({ ...open, items: open.items.map((x) => (x.n === it.n ? { ...x, done: !x.done } : x)) });
    try {
      setOpen(await api.markPassItem(name, open.id, it.n, !it.done));
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const go = async (it: PassItem) => {
    if (!it.file || !it.line) return;
    try {
      await ed.jumpTo(it.file, it.line);
      nav("/write");
    } catch (e) {
      setErr(`${it.file} is not a file of this paper (${(e as Error).message})`);
    }
  };

  const download = () => {
    if (!open) return;
    const stamp = new Date(open.created * 1000).toISOString().slice(0, 16).replace(/[-:T]/g, "");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([open.report], { type: "text/markdown" }));
    a.download = `${name}-${open.preset}-${stamp}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const remove = async () => {
    if (!open) return;
    await api.deletePass(name, open.id).catch((e: Error) => setErr(e.message));
    setOpen(null);
    load();
  };

  return (
    <Paper size="full" title={`Full-paper passes — ${ed.project.alias || name}`}>
      {err && <div className="error" onClick={() => setErr(null)}>{err}</div>}
      <div className="passes">
        <aside className="passes-side">
          <h3>New pass</h3>
          <div className="pass-presets">
            {(view?.presets || []).map((p) => (
              <label key={p.key}>
                <input type="radio" checked={preset === p.key} onChange={() => setPreset(p.key)} /> {p.label}
              </label>
            ))}
          </div>
          <textarea
            className="pass-prompt"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="What should this pass look at?"
            rows={8}
          />
          <label className="small">
            <input type="checkbox" checked={withPdf} disabled={!view?.pdf} onChange={(e) => setWithPdf(e.target.checked)} />{" "}
            attach the compiled PDF (figures and layout){!view?.pdf && " — compile first"}
          </label>
          {!!view?.models.length && (
            <label className="small">
              model{" "}
              <select value={modelAlias} onChange={(e) => setModelAlias(e.target.value)}>
                <option value="">default for passes</option>
                {view.models.map((m) => <option key={m}>{m}</option>)}
              </select>
            </label>
          )}
          <button className="primary" disabled={busy || !!view?.running || !prompt.trim()} onClick={run}>
            {view?.running ? "A pass is running…" : busy ? "Starting…" : "Run pass"}
          </button>
          <p className="muted small">
            The whole paper is sent, with line numbers, so each action item can point to its place. A pass takes a minute or
            more; reports stay with the paper on this machine{ed.config?.trail ? " and in Tiled" : ""}.
          </p>

          <h3>Reports</h3>
          <ul className="pass-list">
            {(view?.passes || []).map((p) => (
              <li
                key={p.id}
                className={open?.id === p.id ? "active" : ""}
                onClick={() => api.pass(name, p.id).then(setOpen, (e: Error) => setErr(e.message))}
              >
                <div><strong>{p.label}</strong> {p.with_pdf && <span className="muted small">+PDF</span>}</div>
                <div className="muted small">
                  {when(p.created)} ·{" "}
                  {p.status === "running" ? "running…" : p.status === "failed" ? "failed" : `${p.items_done}/${p.items_total} done`}
                </div>
              </li>
            ))}
            {!view?.passes.length && <li className="muted small">No passes yet.</li>}
          </ul>
        </aside>

        <section className="pass-main">
          {!open && <div className="muted">Run a pass, or pick a report on the left.</div>}
          {open && open.status === "running" && <Waiting pass={open} limit={view?.timeout_s || 900} />}
          {open && open.status === "failed" && <div className="error">The pass failed: {open.error}</div>}
          {open && open.status === "done" && (
            <ReportView report={open} onTick={tick} onGo={go} onDownload={download} onDelete={remove} />
          )}
        </section>
      </div>
    </Paper>
  );
}

function ReportView({
  report,
  onTick,
  onGo,
  onDownload,
  onDelete,
}: {
  report: PassReport;
  onTick: (it: PassItem) => void;
  onGo: (it: PassItem) => void;
  onDownload: () => void;
  onDelete: () => void;
}) {
  // the action items are the checklist above; the rendered report leaves them out
  const html = useMemo(
    () => md(report.items.length ? report.report.replace(/^## Action items[\s\S]*?(?=^## |(?![\s\S]))/im, "") : report.report),
    [report.report, report.items.length],
  );
  const left = report.items.filter((i) => !i.done).length;
  return (
    <>
      <div className="review-bar">
        <strong>{report.label}</strong>
        <span className="muted small">
          {when(report.created)} · {report.model || "default model"} · {report.seconds}s
          {report.commit ? ` · version ${report.commit.slice(0, 8)}` : ""}
          {report.left_out?.length ? ` · left out for length: ${report.left_out.join(", ")}` : ""}
        </span>
        <span className="spacer" />
        <button onClick={onDownload}>Download .md</button>
        <button className="link" onClick={onDelete}>delete</button>
      </div>
      {report.items.length > 0 && (
        <div className="pass-items">
          <h3>Action items <span className="muted small">{left} of {report.items.length} open</span></h3>
          <ul>
            {report.items.map((it) => (
              <li key={it.n} className={it.done ? "done" : ""}>
                <input type="checkbox" checked={it.done} onChange={() => onTick(it)} />
                {it.file && it.line ? (
                  <button className="link where" onClick={() => onGo(it)} title="open this place on the Write page">
                    {it.file}:{it.line}
                  </button>
                ) : (
                  it.where && <span className="where muted">{it.where}</span>
                )}
                <span dangerouslySetInnerHTML={{ __html: inline(it.text) }} />
              </li>
            ))}
          </ul>
        </div>
      )}
      <article className="pass-report" dangerouslySetInnerHTML={{ __html: html }} />
    </>
  );
}

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

// How long the model has had the paper, and when the pass gives up.
function Waiting({ pass, limit }: { pass: PassReport; limit: number }) {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, []);
  const waited = Math.max(0, now - pass.created);
  return (
    <div className="muted">
      <p>
        {pass.label} is running: {Math.round(pass.chars / 1000)}k characters of source
        {pass.with_pdf ? ` and a ${(pass.pdf_bytes / 1e6).toFixed(1)} MB PDF` : ""} sent to {pass.model || "the default model"}.
      </p>
      <p>
        Waiting for the answer: <strong>{mmss(waited)}</strong> of at most {mmss(limit)}
        {waited > limit + 30 && " (past the limit: the server will report the timeout shortly)"}. The call is logged under
        Paper → Model calls when it ends, answered or not.
      </p>
    </div>
  );
}
