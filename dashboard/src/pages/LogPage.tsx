import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, type Commit, type PaperContextView } from "../api";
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
  useEffect(() => {
    if (ed.project) api.context(ed.project.name).then(setC, (e: Error) => setErr(e.message));
  }, [ed.project, ed.proposals, ed.pdfVersion]);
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
      <h3>
        House style{" "}
        {c.style_file ? (
          <button className="link" onClick={async () => { await ed.jumpTo(c.style_file!, 1); nav("/write"); }}>edit {c.style_file}</button>
        ) : (
          <span className="muted small">(default; create glossy-style.md in the project to change it)</span>
        )}
      </h3>
      <pre className="log">{c.style}</pre>
      <h3>Map of the paper</h3>
      <pre className="log">{c.paper}</pre>
      <h3>Recent decisions</h3>
      <pre className="log">{c.decisions || "None yet: accepted and rejected edits appear here."}</pre>
    </Paper>
  );
}
