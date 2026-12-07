import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, type Commit } from "../api";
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
