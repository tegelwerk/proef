import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { api } from "../api";
import { useEditor } from "../state";
import { VoiceSession } from "../voice";

const KEYS = [
  { value: "Alt", label: "Option / Alt" },
  { value: "F8", label: "F8" },
  { value: "Control", label: "Control" },
  { value: " ", label: "Space (only outside text fields)" },
];

export default function SettingsPage() {
  const ed = useEditor();
  const { settings: s, setSettings, config } = ed;
  const [glossy, setGlossy] = useState<string>("checking…");
  const [paperModel, setPaperModel] = useState<string | null>(null);
  useEffect(() => {
    if (ed.project) api.contextConfig(ed.project.name).then((v) => setPaperModel(String(v.config.model?.edits || "")), () => setPaperModel(null));
  }, [ed.project]);

  useEffect(() => {
    fetch(`${VoiceSession.base()}/health`).then(
      async (r) => setGlossy(r.ok ? `reachable (${JSON.stringify(await r.json().catch(() => ({})))})` : `answered ${r.status}`),
      () => setGlossy("not reachable"),
    );
  }, []);

  return (
    <Paper size="full" title="Settings for this browser">
      {ed.configError && <div className="error">Editor API not reachable at /api: {ed.configError}. Start it with <code>glossy-tex serve</code>.</div>}
      <section className="setup">
        <h3>Push-to-talk (GLOSSY)</h3>
        <div className="muted small">
          Served through this page at /glossy, proxied to {config?.glossy.url || "the GLOSSY server"} ({glossy}).
        </div>
        <label>
          Hold to talk
          <select value={s.pushKey} onChange={(e) => setSettings({ pushKey: e.target.value })}>
            {KEYS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </label>
        <label>
          GLOSSY token
          <input value={s.glossyToken} onChange={(e) => setSettings({ glossyToken: e.target.value })} />
        </label>

        <label>
          Mock speech (leave empty to use the microphone)
          <input value={s.mockSpeech} onChange={(e) => setSettings({ mockSpeech: e.target.value })} placeholder="this should say fibres" />
        </label>
        <div className="muted small">For trying the loop without a microphone: needs a GLOSSY server started with <code>--mock</code>.</div>

        <h3>Model</h3>
        <label>
          Edits in this browser
          <select value={s.model} onChange={(e) => setSettings({ model: e.target.value })}>
            <option value="">
              the paper's choice ({paperModel === null ? "open a paper to see it" : paperModel || `router default: ${config?.llm.default || "?"}`})
            </option>
            {[...new Set(config?.llm.aliases.map((a) => a.alias) || [])].map((a) => <option key={a}>{a}</option>)}
          </select>
        </label>
        <div className="muted small">Each paper names its model on its Paper page; pick another here to use it in this browser only.</div>
        <table className="kv">
          <tbody>
            {config?.llm.aliases.map((a, i) => (
              <tr key={i}><td>{a.alias}</td><td>{a.model}</td></tr>
            ))}
          </tbody>
        </table>
        {config?.llm.mock && (
          <div className="muted small">
            Mock model: remarks are linked and located, but no edits are proposed. Start the server with <code>--router router.yaml</code> for a real model.
          </div>
        )}
        <label className="check">
          <input type="checkbox" checked={s.autoCompile} onChange={(e) => setSettings({ autoCompile: e.target.checked })} />
          Compile after accepting an edit
        </label>

        <h3>Server</h3>
        <div className="muted small">Read-only: set when the servers are started (start_all.sh).</div>
        <h3>TeX</h3>
        <table className="kv">
          <tbody>
            {Object.entries(config?.tex || {}).map(([t, ok]) => (
              <tr key={t}><td>{t}</td><td className={ok ? "" : "error"}>{ok ? "found" : "missing"}</td></tr>
            ))}
          </tbody>
        </table>

        <h3>Editor API</h3>
        <label>
          Token (only if the server was started with --token)
          <input value={s.apiToken} onChange={(e) => setSettings({ apiToken: e.target.value })} />
        </label>
        <div className="muted small">Projects folder: {config?.projects}</div>
      </section>
    </Paper>
  );
}
