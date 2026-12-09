// Every model call of this paper, exactly: the messages as sent (each block, cache
// markers shown), the parameters, the reply as received (reasoning included), and
// the text the editor then read. Newest first; filter by what the call was for.

import { useEffect, useState } from "react";
import { api, type LlmCall, type LlmCallRow } from "../api";

function content(c: unknown): { text: string; cached: boolean }[] {
  if (Array.isArray(c))
    return c.map((b) => ({ text: String((b as { text?: unknown }).text ?? JSON.stringify(b)), cached: !!(b as { cache_control?: unknown }).cache_control }));
  return [{ text: String(c ?? ""), cached: false }];
}

function Copy({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="link small"
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setDone(true);
        setTimeout(() => setDone(false), 1200);
      }}
    >
      {done ? "copied" : "copy"}
    </button>
  );
}

function when(t: number) {
  return new Date(t * 1000).toLocaleTimeString();
}

function Detail({ e }: { e: LlmCall }) {
  const sent = JSON.stringify(e.sent, null, 1);
  return (
    <div className="call-detail">
      <div className="call-meta small">
        <strong>{e.purpose}</strong> · {e.alias || "default"}
        {e.served_by ? ` (served by ${e.served_by})` : ""} · {when(e.time)} · {e.seconds}s
        {e.usage?.prompt_tokens != null && ` · ${e.usage.prompt_tokens} tokens in (${e.usage.cached_tokens || 0} from cache), ${e.usage.completion_tokens} out`}
        {e.finish_reason && ` · finish: ${e.finish_reason}`}
      </div>
      <div className="small muted">parameters: {JSON.stringify(e.params)}</div>
      {e.error && <div className="error small">failed: {e.error}</div>}
      <h4>
        Sent <span className="muted small">({e.sent.length} message{e.sent.length === 1 ? "" : "s"})</span> <Copy text={sent} />
      </h4>
      {e.sent.map((m, k) => (
        <div key={k} className="call-msg">
          <div className="call-role">{m.role}</div>
          {content(m.content).map((b, j) => (
            <div key={j} className="call-block">
              <div className="muted small">
                {b.text.length.toLocaleString()} characters{b.cached ? " · cache_control: ephemeral (cached prefix ends here)" : ""}
              </div>
              <pre>{b.text}</pre>
            </div>
          ))}
        </div>
      ))}
      <h4>
        Received, raw <span className="muted small">({(e.raw || "").length.toLocaleString()} characters)</span> <Copy text={e.raw || ""} />
      </h4>
      <pre className="call-reply">{e.raw ?? "(nothing: the call failed)"}</pre>
      {e.reasoning && (
        <>
          <h4>Reasoning returned separately <Copy text={e.reasoning} /></h4>
          <pre className="call-reasoning">{e.reasoning}</pre>
        </>
      )}
      {e.used != null && e.used !== e.raw && (
        <>
          <h4>What the editor read <span className="muted small">(the raw reply with inline reasoning removed)</span></h4>
          <pre>{e.used}</pre>
        </>
      )}
    </div>
  );
}

export default function ModelCalls({ project }: { project: string }) {
  const [rows, setRows] = useState<LlmCallRow[]>([]);
  const [purposes, setPurposes] = useState<string[]>([]);
  const [purpose, setPurpose] = useState("");
  const [total, setTotal] = useState(0);
  const [pick, setPick] = useState<LlmCall | null>(null);
  const [live, setLive] = useState(true);
  const [err, setErr] = useState("");
  const load = () =>
    api.llmLog(project, purpose).then((r) => {
      setRows(r.calls);
      setPurposes(r.purposes);
      setTotal(r.total);
    }, (e: Error) => setErr(e.message));
  useEffect(() => {
    load();
    if (!live) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, purpose, live]);
  const open = async (id: string) => setPick(await api.llmCall(project, id));

  return (
    <div className="model-calls">
      <div className="calls-bar">
        <select value={purpose} onChange={(e) => setPurpose(e.target.value)}>
          <option value="">all calls ({total})</option>
          {purposes.map((x) => (
            <option key={x} value={x}>{x}</option>
          ))}
        </select>
        <label className="small"><input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> follow new calls</label>
        <button className="link small" onClick={async () => { await api.clearLlmLog(project); setPick(null); load(); }}>clear the log</button>
        <span className="muted small">kept on this machine only (.glossy-tex/llm-log.jsonl)</span>
      </div>
      {err && <div className="error small">{err}</div>}
      <div className="calls-split">
        <ul className="calls-list">
          {rows.map((r) => (
            <li key={r.id} className={`${pick?.id === r.id ? "active" : ""} ${r.error ? "failed" : ""}`} onClick={() => open(r.id)}>
              <div>
                <strong>{r.purpose}</strong> <span className="muted small">{when(r.time)} · {r.alias || "default"} · {r.seconds}s</span>
              </div>
              <div className="muted small">
                {r.error
                  ? `failed: ${r.error}`
                  : `${r.prompt_tokens ?? "?"} in${r.cached_tokens ? ` (${r.cached_tokens} cached)` : ""}, ${r.completion_tokens ?? "?"} out${r.finish_reason && r.finish_reason !== "stop" ? ` · ${r.finish_reason}` : ""}`}
              </div>
              <div className="small first-line">{r.first_line}</div>
            </li>
          ))}
          {!rows.length && <li className="muted small">No model calls yet.</li>}
        </ul>
        <div className="calls-detail">{pick ? <Detail e={pick} /> : <div className="muted small">Pick a call to see what was sent and received.</div>}</div>
      </div>
    </div>
  );
}
