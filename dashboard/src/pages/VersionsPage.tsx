import { Paper } from "@blueskyproject/finch";
import { Fragment, useEffect, useState } from "react";
import { api, type Commit, type VersionView } from "../api";
import { useEditor } from "../state";

// The paper's history: every accepted edit, save point, undo and restore is a version.
// Rolling back never deletes history: an undo or a restore is a new version, and can itself be undone.
export default function VersionsPage() {
  const ed = useEditor();
  const [rows, setRows] = useState<Commit[]>([]);
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState<VersionView | null>(null);
  const [confirm, setConfirm] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => ed.project && api.history(ed.project.name).then(setRows);
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ed.project, ed.proposals, ed.changes]);
  if (!ed.project) return <div className="empty">No project open.</div>;
  const name = ed.project.name;

  const view = async (id: string) => {
    if (open?.id === id) return setOpen(null);
    try {
      setOpen(await api.version(name, id));
    } catch (e) {
      ed.say((e as Error).message);
    }
  };
  const run = async (how: { version?: string; restore?: string }) => {
    setBusy(true);
    setConfirm(null);
    setOpen(null);
    await ed.rollback(how);
    setBusy(false);
    load();
  };

  return (
    <Paper size="full" title="Versions">
      <p className="muted small">
        Undo reverses one version and keeps everything after it. Restore makes the whole paper as it was at that version.
        Both add a new version, so nothing is lost; unsaved typing is kept as a save point first.
      </p>
      <div className="form-row">
        <input value={msg} onChange={(e) => setMsg(e.target.value)} placeholder="Save point message" />
        <button onClick={async () => { if (await ed.save()) { await api.commit(name, msg || "Save point"); setMsg(""); load(); } }}>
          Save point
        </button>
      </div>
      <table className="projects versions">
        <tbody>
          {rows.map((r, i) => (
            <Fragment key={r.id}>
              <tr>
                <td><code>{r.id}</code></td>
                <td>{new Date(r.time).toLocaleString()}</td>
                <td>{r.message}</td>
                <td className="actions">
                  <button className="link" onClick={() => view(r.id)}>{open?.id === r.id ? "hide changes" : "changes"}</button>
                  {r.undoable && (
                    <button className="link" disabled={busy} onClick={() => run({ version: r.id })} title="reverse only this version">
                      undo
                    </button>
                  )}
                  {i > 0 && (
                    <button className="link" disabled={busy} onClick={() => setConfirm(r.id)} title="make the paper as it was here">
                      restore to here
                    </button>
                  )}
                </td>
              </tr>
              {confirm === r.id && (
                <tr className="confirm">
                  <td colSpan={4}>
                    Restore the paper to <code>{r.id}</code>? The {i} later version{i === 1 ? "" : "s"} will be rolled back in one new version
                    (which you can undo).{" "}
                    <button disabled={busy} onClick={() => run({ restore: r.id })}>Restore</button>{" "}
                    <button onClick={() => setConfirm(null)}>Cancel</button>
                  </td>
                </tr>
              )}
              {open?.id === r.id && (
                <tr className="diff-row">
                  <td colSpan={4}>
                    <div className="muted small">
                      {open.files.map((f) => `${f.path} (+${f.added} −${f.removed})`).join(" · ") || "no file changes"}
                    </div>
                    <pre className="diff">
                      {open.diff.split("\n").map((l, k) => (
                        <div key={k} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : ""}>
                          {l || " "}
                        </div>
                      ))}
                    </pre>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </Paper>
  );
}
