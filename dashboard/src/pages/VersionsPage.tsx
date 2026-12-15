import { Paper } from "@blueskyproject/finch";
import { Fragment, useEffect, useState } from "react";
import { api, type AgentsState, type Commit, type RemoteState, type VersionView } from "../api";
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
  const [remote, setRemote] = useState<RemoteState | null>(null);
  const [remoteUrl, setRemoteUrl] = useState("");
  const [syncing, setSyncing] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentsState | null>(null);
  const load = () => {
    if (!ed.project) return;
    api.history(ed.project.name).then(setRows);
    api.remote(ed.project.name).then(setRemote, () => setRemote(null));
    api.agents(ed.project.name).then(setAgents, () => setAgents(null));
  };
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

  const sync = async (what: "push" | "pull" | "fetch" | "set") => {
    if (what !== "set" && what !== "fetch" && !(await ed.save())) return;
    setSyncing(what);
    try {
      const r =
        what === "push" ? await api.push(name)
        : what === "pull" ? await api.pull(name)
        : what === "set" ? await api.setRemote(name, remoteUrl.trim())
        : await api.remote(name, true);
      setRemote(r);
      if (what === "set") setRemoteUrl("");
      if (what === "pull" && r.pulled) await ed.openProject(name); // files and file list may have changed
      if (what === "pull")
        ed.say(
          r.pulled
            ? `Pulled ${r.pulled} version${r.pulled === 1 ? "" : "s"}` +
                (r.digest ? `: a digest of what came in is under Review → Changes on main` : "")
            : "Already up to date",
        );
      if (what === "push") ed.say("Pushed");
      if (r.error) ed.say(r.error);
    } catch (e) {
      ed.say((e as Error).message);
    } finally {
      setSyncing(null);
      load();
    }
  };
  const [exporting, setExporting] = useState(false);
  const exportProvenance = async () => {
    setExporting(true);
    try {
      const blob = await api.provenanceZip(name);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${name}-provenance.zip`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      ed.say((e as Error).message);
    } finally {
      setExporting(false);
    }
  };
  const writeAgents = async () => {
    try {
      const r = await api.writeAgents(name);
      setAgents(r);
      ed.say(r.changed?.length ? `Wrote ${r.changed.join(" and ")} (a new version)` : "AGENTS.md is up to date");
      load();
    } catch (e) {
      ed.say((e as Error).message);
    }
  };
  const where = remote?.url?.replace(/^https:\/\/github\.com\//, "").replace(/^git@github\.com:/, "").replace(/\.git$/, "");

  return (
    <Paper size="full" title="Versions">
      <div className="form-row remote">
        {remote?.url ? (
          <>
            <span>
              GitHub: <code>{where}</code> ({remote.branch})
              {remote.ahead != null && (
                <span className="muted small">
                  {" "}· {remote.ahead} to push · {remote.behind} to pull
                </span>
              )}
              {remote.ahead == null && <span className="muted small"> · not pushed yet</span>}
            </span>
            <button disabled={!!syncing} onClick={() => sync("pull")}>{syncing === "pull" ? "Pulling…" : "Pull"}</button>
            <button className="primary" disabled={!!syncing} onClick={() => sync("push")}>{syncing === "push" ? "Pushing…" : "Push"}</button>
            <button className="link" disabled={!!syncing} onClick={() => sync("fetch")} title="look for new versions on GitHub">check</button>
          </>
        ) : (
          <>
            <input value={remoteUrl} onChange={(e) => setRemoteUrl(e.target.value)} placeholder="GitHub repository address, to push this paper to" />
            <button disabled={!remoteUrl.trim() || !!syncing} onClick={() => sync("set")}>Link</button>
          </>
        )}
      </div>
      <div className="form-row agents-row">
        <span>
          Rules for outside LLMs (<code>AGENTS.md</code>):{" "}
          {!agents ? "…" : !agents.present ? "not in this paper yet" : agents.current ? "up to date" : agents.ours ? "an older version" : "your own file, without proef's rules"}
        </span>
        {agents && !agents.current && (
          <button onClick={writeAgents}>{agents.present ? "Update" : "Add"}</button>
        )}
        <span className="muted small">
          A voice or coding session that clones this paper reads them: work on a review branch, leave a report, findings,
          receipts and a summarized transcript, one commit per finding, never touch main.
        </span>
      </div>
      <div className="form-row agents-row">
        <span>Provenance of the whole history:</span>
        <button onClick={exportProvenance} disabled={exporting}>{exporting ? "Building…" : "Export (RO-Crate .zip)"}</button>
        <span className="muted small">
          every version with who made it and why: remarks, proposals, outside reviews, receipts, and the changes with no
          recorded reason; a pygrits provenance graph inside an RO-Crate. Also from the command line: proef provenance {name}.
        </span>
      </div>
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
