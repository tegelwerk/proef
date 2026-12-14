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
  const [gitUrl, setGitUrl] = useState("");
  const [cloning, setCloning] = useState(false);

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

  const clone = async () => {
    setErr(null);
    setCloning(true);
    try {
      const r = await api.clone(gitUrl.trim());
      setGitUrl("");
      await open(r.name);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setCloning(false);
    }
  };

  return (
    <Paper size="full" title="Projects">
      {err && <div className="error">{err}</div>}
      <table className="projects">
        <thead>
          <tr><th>Project</th><th>Short name</th><th>Main file</th><th>PDF</th><th>Changed</th><th /></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} className={ed.project?.name === r.name ? "active" : ""}>
              <td>{r.name}</td>
              <td>
                <AliasInput
                  row={r}
                  onSaved={async () => {
                    load();
                    if (ed.project?.name === r.name) await ed.openProject(r.name); // the header follows
                  }}
                  onError={setErr}
                />
              </td>
              <td>{r.main}</td>
              <td>{r.pdf ? "yes" : "—"}</td>
              <td>{new Date(r.modified * 1000).toLocaleString()}</td>
              <td><button onClick={() => open(r.name)}>Open</button></td>
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={6} className="muted">No projects yet.</td></tr>}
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
      <h3>Open from GitHub</h3>
      <div className="form-row">
        <label className="wide">
          Repository address
          <input value={gitUrl} onChange={(e) => setGitUrl(e.target.value)} placeholder="https://github.com/owner/paper.git or git@github.com:owner/paper.git" />
        </label>
        <button className="primary" disabled={!gitUrl.trim() || cloning} onClick={clone}>{cloning ? "Cloning…" : "Clone and open"}</button>
      </div>
      <p className="muted small">
        Projects live in {ed.config?.projects || "the server's projects folder"}. Each is a git repository: every accepted voice edit is a commit,
        and Versions pushes and pulls them. Only the paper goes to GitHub;{" "}
        {ed.config?.trail
          ? "what was said, proposed and decided goes to Tiled, and each commit names its record there."
          : "what was said, proposed and decided stays on this machine (start the editor with a Tiled server to keep it there)."}{" "}
        Overleaf projects clone the same way, with the project's git address.
      </p>
    </Paper>
  );
}

// A short name shown in the header while the paper is open; saved on Enter or leaving the field.
function AliasInput({ row, onSaved, onError }: { row: ProjectRow; onSaved: () => void; onError: (m: string) => void }) {
  const [v, setV] = useState(row.alias || "");
  useEffect(() => setV(row.alias || ""), [row.alias]);
  const save = async () => {
    if (v.trim() === (row.alias || "")) return;
    try {
      await api.setAlias(row.name, v.trim());
      onSaved();
    } catch (e) {
      onError((e as Error).message);
    }
  };
  return (
    <input
      className="alias"
      value={v}
      maxLength={32}
      placeholder={row.name}
      onChange={(e) => setV(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
    />
  );
}
