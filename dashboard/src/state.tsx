// Shared editor state: the open project and file, compile results, proposals,
// what was said, and settings (kept in this browser).

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, setApiToken, type CompileResult, type Config, type ProjectInfo, type Proposal } from "./api";

export type Settings = {
  stemToken: string; // bearer token for the stem server
  pushKey: string; // held to talk: "Alt" (Option on a Mac), "F8", ...
  model: string; // router alias; "" = the server's default
  apiToken: string; // editor API token, if the server requires one
  autoCompile: boolean; // compile after accepting a proposal
  mockSpeech: string; // if set, "say" this instead of using the microphone (stem --mock)
};

export type Remark = { id: string; text: string; time: number; status: string; proposals: string[] };

const DEFAULTS: Settings = { stemToken: "dev", pushKey: "Alt", model: "", apiToken: "", autoCompile: true, mockSpeech: "" };

function loadSettings(): Settings {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem("proef-settings") || "{}") };
  } catch {
    return DEFAULTS;
  }
}

type Editor = {
  config: Config | null;
  configError: string | null;
  settings: Settings;
  setSettings: (s: Partial<Settings>) => void;
  project: ProjectInfo | null;
  openProject: (name: string) => Promise<void>;
  refreshProject: () => Promise<void>;
  path: string | null;
  text: string;
  version: string | null;
  dirty: boolean;
  openFile: (path: string) => Promise<void>;
  setText: (t: string) => void;
  save: () => Promise<boolean>;
  compile: () => Promise<CompileResult | null>;
  compiling: boolean;
  lastCompile: CompileResult | null;
  pdfVersion: number;
  proposals: Proposal[];
  refreshProposals: () => Promise<void>;
  addProposals: (p: Proposal[]) => void;
  accept: (id: string, confirmNumbers?: boolean) => Promise<void>;
  reject: (id: string) => Promise<void>;
  acceptGroup: (group: string, confirmNumbers?: boolean) => Promise<void>;
  // roll back: one version's change (or an accepted edit's), or the paper to a version
  rollback: (how: { version?: string; proposal?: string; restore?: string }) => Promise<boolean>;
  changes: number; // bumped after anything that adds a version
  rejectGroup: (group: string) => Promise<void>;
  watchSuggestions: () => void; // follow a background job until its suggestions are in
  remarks: Remark[];
  addRemark: (r: Remark) => void;
  updateRemark: (id: string, r: Partial<Remark>) => void;
  message: string | null;
  say: (m: string | null) => void;
  jump: { path: string; line: number; n: number; from?: number; to?: number } | null;
  jumpTo: (path: string, line: number, range?: { from: number; to: number }) => Promise<void>;
};

const Ctx = createContext<Editor | null>(null);

export function useEditor(): Editor {
  const e = useContext(Ctx);
  if (!e) throw new Error("useEditor outside EditorProvider");
  return e;
}

export function EditorProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<Config | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [settings, setSettingsState] = useState<Settings>(loadSettings);
  const [project, setProject] = useState<ProjectInfo | null>(null);
  const [path, setPath] = useState<string | null>(null);
  const [text, setTextState] = useState("");
  const [version, setVersion] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [compiling, setCompiling] = useState(false);
  const [lastCompile, setLastCompileState] = useState<CompileResult | null>(null);
  const setLastCompile = useCallback((r: CompileResult | null) => setLastCompileState(r ? { time: Date.now() / 1000, ...r } : r), []);
  const [pdfVersion, setPdfVersion] = useState(0);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [remarks, setRemarks] = useState<Remark[]>([]);
  const [message, say] = useState<string | null>(null);
  const [jump, setJump] = useState<{ path: string; line: number; n: number; from?: number; to?: number } | null>(null);
  const textRef = useRef(text);
  textRef.current = text;

  const setSettings = useCallback((s: Partial<Settings>) => {
    setSettingsState((old) => {
      const next = { ...old, ...s };
      try {
        localStorage.setItem("proef-settings", JSON.stringify(next));
      } catch {
        /* storage may be unavailable */
      }
      return next;
    });
  }, []);

  useEffect(() => {
    setApiToken(settings.apiToken);
    api.config().then(setConfig, (e: Error) => setConfigError(e.message));
  }, [settings.apiToken]);

  // Reopen the last project after a reload.
  const reopened = useRef(false);
  useEffect(() => {
    if (reopened.current) return;
    reopened.current = true;
    let last: string | null = null;
    try {
      last = localStorage.getItem("proef-project");
    } catch {
      /* storage may be unavailable */
    }
    if (last) openProject(last).catch(() => undefined);
    // openProject is stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const refreshProject = useCallback(async () => {
    if (project) setProject(await api.project(project.name));
  }, [project]);

  const refreshProposals = useCallback(async () => {
    if (project) setProposals(await api.proposals(project.name));
  }, [project]);

  // suggestions are made in the background (repeats after an accept, a look over recent
  // changes): poll until the job is done, then once more
  const watching = useRef(false);
  const watchSuggestions = useCallback(() => {
    if (!project || watching.current) return;
    watching.current = true;
    const name = project.name;
    let n = 0;
    const tick = async () => {
      n += 1;
      const s = await api.suggestions(name).catch(() => ({ running: false }));
      setProposals(await api.proposals(name));
      if (s.running && n < 200) setTimeout(tick, 1500);
      else watching.current = false;
    };
    setTimeout(tick, 800);
  }, [project]);

  const openFile = useCallback(
    async (p: string, name?: string) => {
      const proj = name || project?.name;
      if (!proj) return;
      const f = await api.read(proj, p);
      setPath(p);
      setTextState(f.text);
      setVersion(f.version);
      setDirty(false);
    },
    [project],
  );

  const openProject = useCallback(async (name: string) => {
    const info = await api.project(name);
    try {
      localStorage.setItem("proef-project", name);
    } catch {
      /* storage may be unavailable */
    }
    setProject(info);
    setProposals(await api.proposals(name));
    // the last compile's problems, kept by the server across reloads
    const last = await api.lastCompile(name).catch(() => null);
    setLastCompile(last && !last.none ? last : null);
    setPdfVersion(info.pdf ? Date.now() : 0);
    const f = await api.read(name, info.main);
    setPath(info.main);
    setTextState(f.text);
    setVersion(f.version);
    setDirty(false);
  }, []);

  const setText = useCallback((t: string) => {
    setTextState(t);
    setDirty(true);
  }, []);

  const save = useCallback(async () => {
    if (!project || !path || !dirty) return true;
    try {
      const r = await api.write(project.name, path, textRef.current, version);
      setVersion(r.version);
      setDirty(false);
      return true;
    } catch (e) {
      const err = e as Error & { status?: number };
      say(err.status === 409 ? `${path} changed on the server; reload it before saving (your text is still here).` : err.message);
      return false;
    }
  }, [project, path, dirty, version]);

  const compile = useCallback(async () => {
    if (!project) return null;
    if (!(await save())) return null;
    setCompiling(true);
    try {
      const r = await api.compile(project.name);
      setLastCompile(r);
      // fixes for problems that are gone are resolved now, new flags may have arrived
      setProposals(await api.proposals(project.name));
      if (r.pdf) setPdfVersion(Date.now());
      say(r.ok ? `Compiled in ${r.seconds}s` : r.error || `${r.errors?.length || 0} error(s); see Log`);
      if (r.suggesting) watchSuggestions(); // house-style suggestions for the sections that changed
      return r;
    } finally {
      setCompiling(false);
    }
  }, [project, save, watchSuggestions]);

  const addProposals = useCallback((p: Proposal[]) => setProposals((old) => [...p, ...old]), []);

  const accept = useCallback(
    async (id: string, confirmNumbers = false) => {
      if (!project) return;
      const rec = proposals.find((p) => p.id === id);
      if (rec?.file && rec.file === path && dirty && !(await save())) return;
      try {
        const done = await api.accept(project.name, id, confirmNumbers);
        setProposals((old) => old.map((p) => (p.id === id ? done : p)));
        if (done.file && done.file === path) await openFile(done.file);
        say(`Applied to ${done.file}${done.commit ? ` (commit ${done.commit})` : ""}${done.suggesting ? "; looking for the same change elsewhere…" : ""}`);
        if (done.suggesting) watchSuggestions();
        // a compile fix is confirmed by compiling, whatever the auto-compile setting
        if (settings.autoCompile || done.kind === "compile-fix") await compile();
      } catch (e) {
        say((e as Error).message);
        // refused by the number guard: fetch the proposal with its numbers, to tick them
        if (/touches numbers/.test((e as Error).message)) await refreshProposals();
      }
    },
    [project, proposals, path, dirty, save, openFile, settings.autoCompile, compile, watchSuggestions, refreshProposals],
  );

  const reject = useCallback(
    async (id: string) => {
      if (!project) return;
      const done = await api.reject(project.name, id);
      setProposals((old) => old.map((p) => (p.id === id ? done : p)));
    },
    [project],
  );

  const [changes, setChanges] = useState(0);
  const rollback = useCallback(
    async (how: { version?: string; proposal?: string; restore?: string }) => {
      if (!project) return false;
      if (dirty && !(await save())) return false;
      try {
        let said = "";
        if (how.proposal) {
          const r = await api.undoProposal(project.name, how.proposal);
          said = `Undone${r.commit ? ` (commit ${r.commit})` : ""}`;
        } else if (how.version) {
          const r = await api.undoVersion(project.name, how.version);
          said = `Undone${r.commit ? ` (commit ${r.commit})` : ""}`;
        } else if (how.restore) {
          const r = await api.restoreVersion(project.name, how.restore);
          said = r.commit ? `Restored to ${how.restore}: ${r.rolled_back} later version${r.rolled_back === 1 ? "" : "s"} rolled back (commit ${r.commit})` : "Nothing to restore: the paper is already like that";
        }
        await refreshProposals();
        if (path) await openFile(path).catch(() => openFile(project.main));
        setChanges((n) => n + 1);
        say(said);
        if (settings.autoCompile) await compile();
        return true;
      } catch (e) {
        say((e as Error).message);
        return false;
      }
    },
    [project, dirty, save, refreshProposals, path, openFile, settings.autoCompile, compile],
  );

  const acceptGroup = useCallback(
    async (group: string, confirmNumbers = false) => {
      if (!project) return;
      if (dirty && !(await save())) return;
      try {
        const r = await api.acceptGroup(project.name, group, confirmNumbers);
        await refreshProposals();
        if (path) await openFile(path);
        say(`Applied in ${r.accepted} place${r.accepted === 1 ? "" : "s"}${r.left ? `; ${r.left} no longer apply` : ""}${r.commit ? ` (commit ${r.commit})` : ""}`);
        if (settings.autoCompile) await compile();
      } catch (e) {
        say((e as Error).message);
      }
    },
    [project, dirty, save, refreshProposals, path, openFile, settings.autoCompile, compile],
  );

  const rejectGroup = useCallback(
    async (group: string) => {
      if (!project) return;
      await api.rejectGroup(project.name, group);
      await refreshProposals();
    },
    [project, refreshProposals],
  );

  const addRemark = useCallback((r: Remark) => setRemarks((old) => [r, ...old].slice(0, 100)), []);
  const updateRemark = useCallback(
    (id: string, r: Partial<Remark>) => setRemarks((old) => old.map((x) => (x.id === id ? { ...x, ...r } : x))),
    [],
  );

  const jumpTo = useCallback(
    async (p: string, line: number, range?: { from: number; to: number }) => {
      if (p !== path) {
        if (dirty && !(await save())) return;
        await openFile(p);
      }
      setJump({ path: p, line, n: Date.now(), ...(range || {}) });
    },
    [path, dirty, save, openFile],
  );

  const value = useMemo<Editor>(
    () => ({
      config, configError, settings, setSettings, project, openProject, refreshProject, path, text, version, dirty,
      openFile, setText, save, compile, compiling, lastCompile, pdfVersion, proposals, refreshProposals, addProposals,
      acceptGroup, rejectGroup, watchSuggestions, rollback, changes,
      accept, reject, remarks, addRemark, updateRemark, message, say, jump, jumpTo,
    }),
    [config, configError, settings, setSettings, project, openProject, refreshProject, path, text, version, dirty,
     openFile, setText, save, compile, compiling, lastCompile, pdfVersion, proposals, refreshProposals, addProposals,
     acceptGroup, rejectGroup, watchSuggestions, rollback, changes,
     accept, reject, remarks, addRemark, updateRemark, message, say, jump, jumpTo],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
