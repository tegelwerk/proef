// The compile log, as a drawer of the Write page: errors and warnings, each one
// a link to its line.

import { useEditor } from "../state";

export default function CompileLog({ onClose }: { onClose: () => void }) {
  const ed = useEditor();
  const c = ed.lastCompile;
  if (!c) return <div className="compile-drawer muted small">No compile yet in this session. <button className="link" onClick={onClose}>close</button></div>;
  return (
    <div className="compile-drawer">
      <div className="drawer-head">
        <strong>{c.ok ? `Compiled in ${c.seconds}s` : "Compile problems"}</strong>
        <button className="link small" onClick={onClose}>close</button>
      </div>
      {c.error && <div className="error">{c.error}</div>}
      {!!c.errors?.length && (
        <>
          <h3>Errors</h3>
          {c.errors.map((e, i) => (
            <div key={i} className="logline error">
              <button className="link" onClick={async () => { if (e.file && e.line) { await ed.jumpTo(e.file, e.line); } }}>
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
      <details>
        <summary className="muted small">end of the log</summary>
        <pre className="log">{c.log_tail}</pre>
      </details>
    </div>
  );
}

