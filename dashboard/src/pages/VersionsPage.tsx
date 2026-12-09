import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { api, type Commit } from "../api";
import { useEditor } from "../state";

// The paper's history: every accepted edit and save point is a commit.
export default function VersionsPage() {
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

