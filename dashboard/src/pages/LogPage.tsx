import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, type Commit, type ContextConfig, type ContextConfigView, type PaperContextView, type SummaryState } from "../api";
import { useEditor } from "../state";

export function CompileLog() {
  const ed = useEditor();
  const nav = useNavigate();
  const c = ed.lastCompile;
  if (!ed.project) return <div className="empty">No project open.</div>;
  if (!c) return <div className="empty">No compile yet in this session. <button onClick={() => ed.compile()}>Compile</button></div>;
  return (
    <Paper size="full" title={c.ok ? `Compiled in ${c.seconds}s` : "Compile problems"}>
      {c.error && <div className="error">{c.error}</div>}
      {!!c.errors?.length && (
        <>
          <h3>Errors</h3>
          {c.errors.map((e, i) => (
            <div key={i} className="logline error">
              <button className="link" onClick={async () => { if (e.file && e.line) { await ed.jumpTo(e.file, e.line); nav("/write"); } }}>
                {e.file}:{e.line}
              </button>{" "}
              {e.message} <span className="muted">{e.context}</span>
            </div>
          ))}
        </>
      )}
      {!!c.warnings?.length && (
        <>
          <h3>Warnings ({c.warnings.length})</h3>
          {c.warnings.map((w, i) => (
            <div key={i} className="logline">{w.message}{w.line ? <span className="muted"> (line {w.line})</span> : null}</div>
          ))}
        </>
      )}
      <h3>End of the log</h3>
      <pre className="log">{c.log_tail}</pre>
    </Paper>
  );
}

export function History() {
  const ed = useEditor();
  const [rows, setRows] = useState<Commit[]>([]);
  const [msg, setMsg] = useState("");
  const load = () => ed.project && api.history(ed.project.name).then(setRows);
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ed.project, ed.proposals]);
  if (!ed.project) return <div className="empty">No project open.</div>;
  return (
    <Paper size="full" title="Versions">
      <div className="form-row">
        <input value={msg} onChange={(e) => setMsg(e.target.value)} placeholder="Save point message" />
        <button onClick={async () => { if (await ed.save()) { await api.commit(ed.project!.name, msg || "Save point"); setMsg(""); load(); } }}>
          Save point
        </button>
      </div>
      <table className="projects">
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}><td><code>{r.id}</code></td><td>{new Date(r.time).toLocaleString()}</td><td>{r.message}</td></tr>
          ))}
        </tbody>
      </table>
    </Paper>
  );
}

export function ContextView() {
  const ed = useEditor();
  const nav = useNavigate();
  const [c, setC] = useState<PaperContextView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [n, setN] = useState(0); // bumped when the settings change
  useEffect(() => {
    if (ed.project) api.context(ed.project.name).then(setC, (e: Error) => setErr(e.message));
  }, [ed.project, ed.proposals, ed.pdfVersion, n]);
  if (!ed.project) return <div className="empty">No project open.</div>;
  if (err) return <div className="error">{err}</div>;
  if (!c) return <div className="empty">Loading…</div>;
  return (
    <Paper size="full" title="What the model is told">
      <p className="muted small">
        Sent with every remark, before the source window: about {Math.round(c.characters / 4).toLocaleString()} tokens.
        {c.prompt_caching
          ? " The style and the map are marked for prompt caching, so repeated requests reuse them."
          : " Prompt caching is off (the mock model, or prompt_caching: false in the router file)."}
      </p>
      <ContextSettings project={ed.project.name} onSaved={() => setN((k) => k + 1)} onEditFile={async (f) => { await ed.jumpTo(f, 1); nav("/write"); }} />
      <h3>
        House style{" "}
        {c.style_file ? (
          <button className="link" onClick={async () => { await ed.jumpTo(c.style_file!, 1); nav("/write"); }}>edit {c.style_file}</button>
        ) : (
          <span className="muted small">(default; create glossy-style.md in the project to change it)</span>
        )}
      </h3>
      <pre className="log">{c.style}</pre>
      <Summaries project={ed.project.name} initial={c.summaries} />
      <h3>Map of the paper</h3>
      <pre className="log">{c.map}</pre>
      <h3>Where this is <span className="muted small">(per request)</span></h3>
      <p className="muted small">
        Each request also names the section the passage is in and sends that section's text with the passage marked
        (or the paragraphs around it, for a long section), so a change fits what comes before and after.
      </p>
      <h3>Recent decisions</h3>
      <pre className="log">{c.decisions || "None yet: accepted and rejected edits appear here."}</pre>
    </Paper>
  );
}

const STATUS: Record<string, string> = { current: "", stale: "being updated: written for an earlier version", missing: "not written yet" };

function Summaries({ project, initial }: { project: string; initial: SummaryState }) {
  const [s, setS] = useState<SummaryState>(initial);
  const [err, setErr] = useState("");
  useEffect(() => setS(initial), [initial]);
  // while a refresh runs, follow it
  useEffect(() => {
    if (!s.running) return;
    const t = setTimeout(() => api.summaries(project).then(setS, () => {}), 2000);
    return () => clearTimeout(t);
  }, [s, project]);
  const refresh = async () => {
    setErr("");
    try {
      setS(await api.refreshSummaries(project));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <>
      <h3>
        Summaries{" "}
        <button className="link small" disabled={s.running} onClick={refresh}>
          {s.running ? "updating…" : "update now"}
        </button>
      </h3>
      <p className="muted small">
        Written by the router's summary model from the sources and kept on this machine. A section is summarized again only when its
        text changes; this happens by itself after a compile or an accepted edit.
      </p>
      {(err || s.error) && <div className="error small">{err || s.error}</div>}
      <div className="summaries">
        <div className="summary">
          <strong>The paper</strong> {s.paper_status !== "current" && <span className="warn small">{STATUS[s.paper_status]}</span>}
          <div>{s.paper || <span className="muted">—</span>}</div>
        </div>
        {s.sections.map((r) => (
          <div className="summary" key={r.label}>
            <strong>{r.label}</strong> {r.status !== "current" && <span className="warn small">{STATUS[r.status]}</span>}
            <div>{r.summary || <span className="muted">—</span>}</div>
          </div>
        ))}
      </div>
    </>
  );
}

// the fields of glossy-context.yaml, in the order and words of the form
const FIELDS: { group: string; title: string; help: string; keys: { key: string; label: string; unit?: string }[] }[] = [
  { group: "house_style", title: "House style", help: "send glossy-style.md", keys: [{ key: "enabled", label: "on" }] },
  { group: "map", title: "Map of the paper", help: "outline, figures, equations, macros, bibliography", keys: [{ key: "enabled", label: "on" }, { key: "max_chars", label: "at most", unit: "characters" }] },
  {
    group: "summaries",
    title: "Summaries",
    help: "of the paper and of each section",
    keys: [
      { key: "enabled", label: "on" },
      { key: "model", label: "written by" },
      { key: "section_words", label: "per section", unit: "words" },
      { key: "paper_words", label: "paper", unit: "words" },
    ],
  },
  { group: "focus", title: "Where this is", help: "the passage's section, passage marked; longer sections send nearby paragraphs", keys: [{ key: "enabled", label: "on" }, { key: "around_chars", label: "up to", unit: "characters" }] },
  { group: "source_window", title: "Source window", help: "numbered lines either side of a passage; edits come from these", keys: [{ key: "lines", label: "", unit: "lines" }] },
  { group: "regions", title: "Around a rewritten region", help: "text before and after a section or region being rewritten", keys: [{ key: "context_chars", label: "", unit: "characters each side" }] },
  { group: "decisions", title: "Recent decisions", help: "accepted or rejected edits the model sees", keys: [{ key: "count", label: "", unit: "edits" }] },
  { group: "inbox", title: "Inbox material", help: "longer material is condensed first", keys: [{ key: "material_chars", label: "whole up to", unit: "characters" }] },
];

function ContextSettings({ project, onSaved, onEditFile }: { project: string; onSaved: () => void; onEditFile: (f: string) => void }) {
  const [view, setView] = useState<ContextConfigView | null>(null);
  const [cfg, setCfg] = useState<ContextConfig | null>(null);
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState(false);
  const load = () =>
    api.contextConfig(project).then((v) => {
      setView(v);
      setCfg(v.config);
    });
  useEffect(() => {
    load().catch((e: Error) => setMsg(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);
  if (!view || !cfg) return null;
  const dirty = JSON.stringify(cfg) !== JSON.stringify(view.config);
  const set = (g: string, k: string, v: boolean | number | string) => setCfg({ ...cfg, [g]: { ...cfg[g], [k]: v } });
  const save = async () => {
    try {
      const r = await api.saveContextConfig(project, cfg);
      setMsg(r.problems.length ? r.problems.join("; ") : `Saved to ${view.file}.`);
      await load();
      onSaved();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <>
      <h3>
        Settings{" "}
        <button className="link small" onClick={() => setOpen(!open)}>{open ? "hide" : "show"}</button>{" "}
        <button className="link small" onClick={() => onEditFile(view.file)}>edit {view.file}</button>
      </h3>
      {!!view.problems.length && <div className="warn small">{view.file}: {view.problems.join("; ")}</div>}
      {open && (
        <div className="ctx-settings">
          {FIELDS.map((f) => (
            <div className="ctx-row" key={f.group}>
              <div>
                <strong>{f.title}</strong>
                <div className="muted small">{f.help}</div>
              </div>
              <div className="ctx-inputs">
                {f.keys.map(({ key, label, unit }) => {
                  const v = cfg[f.group]?.[key];
                  const d = view.defaults[f.group]?.[key];
                  const off = key !== "enabled" && cfg[f.group]?.enabled === false;
                  if (typeof d === "boolean")
                    return (
                      <label key={key}>
                        <input type="checkbox" checked={!!v} onChange={(e) => set(f.group, key, e.target.checked)} /> {label}
                      </label>
                    );
                  if (key === "model")
                    return (
                      <label key={key} className={off ? "muted" : ""}>
                        {label}{" "}
                        <select value={String(v)} disabled={off} onChange={(e) => set(f.group, key, e.target.value)}>
                          <option value="">router's choice</option>
                          {view.aliases.map((a) => <option key={a} value={a}>{a}</option>)}
                        </select>
                      </label>
                    );
                  const [lo, hi] = view.ranges[`${f.group}.${key}`] || [0, 1e9];
                  return (
                    <label key={key} className={off ? "muted" : ""}>
                      {label}{" "}
                      <input type="number" min={lo} max={hi} value={Number(v)} disabled={off} onChange={(e) => set(f.group, key, Number(e.target.value))} />{" "}
                      {unit}
                      {v !== d && <span className="muted small"> (default {String(d)})</span>}
                    </label>
                  );
                })}
              </div>
            </div>
          ))}
          <div className="ctx-actions">
            <button disabled={!dirty} onClick={save}>Save</button>
            <button disabled={!dirty} onClick={() => setCfg(view.config)}>Undo changes</button>
            <button onClick={() => setCfg(view.defaults)}>Defaults</button>
            {msg && <span className="muted small">{msg}</span>}
          </div>
        </div>
      )}
    </>
  );
}
