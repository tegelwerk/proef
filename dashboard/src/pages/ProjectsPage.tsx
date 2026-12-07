import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, type ProjectRow } from "../api";
import { useEditor } from "../state";

export default function ProjectsPage() {
  const ed = useEditor();
  const nav = useNavigate();
  const [rows, setRows] = useState<ProjectRow[]>([]);
  const [name, setName] = useState("");
  const [template, setTemplate] = useState("article");
  const [folder, setFolder] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const load = () => api.projects().then(setRows, (e: Error) => setErr(e.message));
  useEffect(() => {
    load();
  }, []);

  const open = async (n: string) => {
    try {
      await ed.openProject(n);
      nav("/write");
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const create = async () => {
    setErr(null);
    try {
      await api.create(name.trim(), template, folder.trim() || undefined);
      await open(name.trim());
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <Paper size="full" title="Projects">
      {err && <div className="error">{err}</div>}
      <table className="projects">
        <thead>
          <tr><th>Project</th><th>Main file</th><th>PDF</th><th>Changed</th><th /></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} className={ed.project?.name === r.name ? "active" : ""}>
              <td>{r.name}</td>
              <td>{r.main}</td>
              <td>{r.pdf ? "yes" : "—"}</td>
              <td>{new Date(r.modified * 1000).toLocaleString()}</td>
              <td><button onClick={() => open(r.name)}>Open</button></td>
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={5} className="muted">No projects yet.</td></tr>}
        </tbody>
      </table>
      <h3>New project</h3>
      <div className="form-row">
        <label>Name <input value={name} onChange={(e) => setName(e.target.value)} placeholder="petiole-paper" /></label>
        <label>
          Template
          <select value={template} onChange={(e) => setTemplate(e.target.value)} disabled={!!folder}>
            {(ed.config?.templates || ["article", "blank"]).map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <label className="wide">
          or copy a folder on the server
          <input value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="~/papers/my-paper (a folder of .tex sources)" />
        </label>
        <button className="primary" disabled={!name.trim()} onClick={create}>Create and open</button>
      </div>
      <p className="muted small">
        Projects live in {ed.config?.projects || "the server's projects folder"}. Each is a git repository: every accepted voice edit is a commit.
        To work on an Overleaf project, clone it with Overleaf's Git integration and copy that folder here.
      </p>
    </Paper>
  );
}
