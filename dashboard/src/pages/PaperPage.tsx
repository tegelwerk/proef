// Everything the model uses about this paper, kept with the paper: settings
// (proef-context.yaml), house style (proef-style.md), summaries, and a view of
// what is sent with each remark.

import { Paper } from "@blueskyproject/finch";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, type ContextConfig, type ContextConfigView, type PaperContextView, type RuleRow, type SummaryState } from "../api";
import { useEditor } from "../state";
import ModelCalls from "../components/ModelCalls";

function usePaperContext() {
  const ed = useEditor();
  const [c, setC] = useState<PaperContextView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (ed.project) api.context(ed.project.name).then(setC, (e: Error) => setErr(e.message));
  }, [ed.project, ed.proposals, ed.pdfVersion]);
  return { ed, c, err };
}

function useOpenFile() {
  const ed = useEditor();
  const nav = useNavigate();
  return async (f: string) => {
    if (!(await ed.save())) return;
    await ed.jumpTo(f, 1);
    nav("/write");
  };
}

export function PaperSettings() {
  const ed = useEditor();
  const open = useOpenFile();
  if (!ed.project) return <div className="empty">No project open.</div>;
  return (
    <Paper size="full" title="What the model gets for this paper">
      <ContextSettings project={ed.project.name} onEditFile={open} />
    </Paper>
  );
}

export function PaperStyle() {
  const { ed, c, err } = usePaperContext();
  const open = useOpenFile();
  if (!ed.project) return <div className="empty">No project open.</div>;
  if (err) return <div className="error">{err}</div>;
  if (!c) return <div className="empty">Loading…</div>;
  return (
    <Paper size="full" title="House style">
      <p className="muted small">
        The rules the model follows in every edit of this paper.{" "}
        {c.style_file ? (
          <button className="link" onClick={() => open(c.style_file!)}>Edit {c.style_file}</button>
        ) : (
          "These are the defaults: create proef-style.md in the project to change them."
        )}
      </p>
      <RuleList project={ed.project.name} />
      <h3>The file</h3>
      <pre className="log">{c.style}</pre>
    </Paper>
  );
}

// Each rule (bullet lines of the style file, and the plain checks) with how often its
// suggestions were kept; a rule mutes itself when mostly dismissed, or by hand here
function RuleList({ project }: { project: string }) {
  const [rows, setRows] = useState<RuleRow[]>([]);
  useEffect(() => {
    api.rules(project).then((v) => setRows(v.rules), () => setRows([]));
  }, [project]);
  const set = async (r: RuleRow, m: "true" | "false" | "auto") => setRows(await api.muteRule(project, r.id, m));
  if (!rows.length) return null;
  return (
    <>
      <h3>Rules checked over the paper</h3>
      <p className="muted small">
        Every bullet line of the style file, and two plain checks. A rule mutes itself once its suggestions are mostly dismissed
        (Paper → Context: rules.mute_after, mute_below_percent); set it here to override.
      </p>
      <table className="rules">
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={r.muted ? "muted-rule" : ""}>
              <td>
                {r.text}
                {r.kind === "check" && <span className="muted small"> (plain check)</span>}
                {r.kind === "consistency" && <span className="muted small"> (consistency)</span>}
              </td>
              <td className="muted small">
                {r.accepted + r.dismissed ? `kept ${r.accepted} of ${r.accepted + r.dismissed}` : "no suggestions yet"}
              </td>
              <td>
                <select
                  value={r.muted_by_hand === null ? "auto" : r.muted_by_hand ? "true" : "false"}
                  onChange={(e) => set(r, e.target.value as "true" | "false" | "auto")}
                >
                  <option value="auto">{r.muted ? "muted (by its record)" : "on (by its record)"}</option>
                  <option value="false">always on</option>
                  <option value="true">muted</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

export function PaperSummaries() {
  const { ed, c, err } = usePaperContext();
  if (!ed.project) return <div className="empty">No project open.</div>;
  if (err) return <div className="error">{err}</div>;
  if (!c) return <div className="empty">Loading…</div>;
  return (
    <Paper size="full" title="Summaries">
      <SummaryList project={ed.project.name} initial={c.summaries} />
    </Paper>
  );
}

export function PaperModelCalls() {
  const ed = useEditor();
  if (!ed.project) return <div className="empty">No project open.</div>;
  return (
    <Paper size="full" title="Model calls, exactly as sent and received">
      <ModelCalls project={ed.project.name} />
    </Paper>
  );
}

export function PaperSent() {
  const { ed, c, err } = usePaperContext();
  if (!ed.project) return <div className="empty">No project open.</div>;
  if (err) return <div className="error">{err}</div>;
  if (!c) return <div className="empty">Loading…</div>;
  return (
    <Paper size="full" title="What the model is told">
      <p className="muted small">
        Sent with every remark, before the passage: about {Math.round(c.characters / 4).toLocaleString()} tokens.
        {c.prompt_caching
          ? " The style, map and summaries are marked for prompt caching, so repeated requests reuse them."
          : " Prompt caching is off (the mock model, or prompt_caching: false in the router file)."}
      </p>
      <h3>Map of the paper</h3>
      <pre className="log">{c.map || "Off (see Context)."}</pre>
      <h3>Where this is <span className="muted small">(per request)</span></h3>
      <p className="muted small">
        Each request also names the section the passage is in and sends that section's text with the passage marked
        (or the paragraphs around it, for a long section), so a change fits what comes before and after.
      </p>
      <h3>Recent decisions</h3>
      <pre className="log">{c.decisions || "None yet: accepted and rejected edits appear here."}</pre>
    </Paper>
  );
}

const STATUS: Record<string, string> = { current: "", stale: "being updated: written for an earlier version", missing: "not written yet" };

function SummaryList({ project, initial }: { project: string; initial: SummaryState }) {
  const [s, setS] = useState<SummaryState>(initial);
  const [err, setErr] = useState("");
  useEffect(() => setS(initial), [initial]);
  // while a refresh runs, follow it
  useEffect(() => {
    if (!s.running) return;
    const t = setTimeout(() => api.summaries(project).then(setS, () => {}), 2000);
    return () => clearTimeout(t);
  }, [s, project]);
  const refresh = async () => {
    setErr("");
    try {
      setS(await api.refreshSummaries(project));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <>
      <div className="form-row">
        <button disabled={s.running} onClick={refresh}>{s.running ? "Updating…" : "Update now"}</button>
      </div>
      <p className="muted small">
        Written by the router's summary model from the sources and kept on this machine. A section is summarized again only when its
        text changes; this happens by itself after a compile or an accepted edit.
      </p>
      {(err || s.error) && <div className="error small">{err || s.error}</div>}
      <div className="summaries">
        <div className="summary">
          <strong>The paper</strong> {s.paper_status !== "current" && <span className="warn small">{STATUS[s.paper_status]}</span>}
          <div>{s.paper || <span className="muted">—</span>}</div>
        </div>
        {s.sections.map((r) => (
          <div className="summary" key={r.label}>
            <strong>{r.label}</strong> {r.status !== "current" && <span className="warn small">{STATUS[r.status]}</span>}
            <div>{r.summary || <span className="muted">—</span>}</div>
          </div>
        ))}
      </div>
    </>
  );
}

// the fields of proef-context.yaml, in the order and words of the form
const FIELDS: { group: string; title: string; help: string; keys: { key: string; label: string; unit?: string }[] }[] = [
  { group: "model", title: "Model", help: "proposes the edits; a browser can pick another in Settings", keys: [{ key: "edits", label: "edits by" }] },
  { group: "house_style", title: "House style", help: "send proef-style.md", keys: [{ key: "enabled", label: "on" }] },
  { group: "map", title: "Map of the paper", help: "outline, figures, equations, macros, bibliography", keys: [{ key: "enabled", label: "on" }, { key: "max_chars", label: "at most", unit: "characters" }] },
  {
    group: "summaries",
    title: "Summaries",
    help: "of the paper and of each section",
    keys: [
      { key: "enabled", label: "on" },
      { key: "model", label: "written by" },
      { key: "section_words", label: "per section", unit: "words" },
      { key: "paper_words", label: "paper", unit: "words" },
    ],
  },
  { group: "focus", title: "Where this is", help: "the passage's section, passage marked; longer sections send nearby paragraphs", keys: [{ key: "enabled", label: "on" }, { key: "around_chars", label: "up to", unit: "characters" }] },
  { group: "source_window", title: "Source window", help: "numbered lines either side of a passage; edits come from these", keys: [{ key: "lines", label: "", unit: "lines" }] },
  { group: "regions", title: "Around a rewritten region", help: "text before and after a section or region being rewritten", keys: [{ key: "context_chars", label: "", unit: "characters each side" }] },
  { group: "decisions", title: "Recent decisions", help: "accepted or rejected edits the model sees", keys: [{ key: "count", label: "", unit: "edits" }] },
  { group: "inbox", title: "Inbox material", help: "longer material is condensed first", keys: [{ key: "material_chars", label: "whole up to", unit: "characters" }] },
  {
    group: "suggestions",
    title: "Suggestion queue",
    help: "background checks pause while this many suggestions are open",
    keys: [{ key: "max_open", label: "at most", unit: "open" }],
  },
  {
    group: "repeats",
    title: "Repeated changes",
    help: "after an accepted edit, the same change elsewhere",
    keys: [
      { key: "enabled", label: "on" },
      { key: "check_with_model", label: "checked by a model" },
      { key: "model", label: "model" },
      { key: "max", label: "at most", unit: "per edit" },
    ],
  },
  {
    group: "rules",
    title: "House style over the paper",
    help: "rules and plain checks on sections that changed; a rule mutes itself when mostly dismissed",
    keys: [
      { key: "auto", label: "after each compile" },
      { key: "model", label: "model" },
      { key: "max_per_section", label: "at most", unit: "per section" },
      { key: "sentence_words", label: "long sentence over", unit: "words (0: off)" },
      { key: "echoes", label: "word echoes" },
      { key: "mute_after", label: "mute after", unit: "dismissals" },
      { key: "mute_below_percent", label: "if kept under", unit: "%" },
    ],
  },
  {
    group: "consistency",
    title: "Consistency",
    help: "plain checks after each compile; numbers and claims on request (Review)",
    keys: [
      { key: "plain", label: "after each compile" },
      { key: "model", label: "model" },
      { key: "max_flags", label: "at most", unit: "flags" },
      { key: "max_chars", label: "source up to", unit: "characters" },
    ],
  },
  {
    group: "sweep",
    title: "Look over recent changes",
    help: "follow-ups elsewhere and house-style rules learned from your edits",
    keys: [
      { key: "auto", label: "by itself every" },
      { key: "every", label: "", unit: "accepted edits" },
      { key: "follow_ups", label: "follow-ups" },
      { key: "rules", label: "rules" },
      { key: "model", label: "model" },
      { key: "max_follow_ups", label: "at most", unit: "follow-ups" },
      { key: "max_rules", label: "", unit: "rules per look" },
      { key: "max_learned", label: "learning stops at", unit: "rules" },
      { key: "settle_after", label: "or after", unit: "looks with none kept" },
      { key: "max_chars", label: "source up to", unit: "characters" },
    ],
  },
  {
    group: "passes",
    title: "Full-paper passes",
    help: "Review -> Full-paper passes: the whole paper, and the PDF if asked, in one call",
    keys: [
      { key: "model", label: "model" },
      { key: "timeout_s", label: "give up after", unit: "seconds" },
      { key: "retries", label: "retries", unit: "(each sends the paper again)" },
      { key: "max_chars", label: "source up to", unit: "characters" },
      { key: "max_pdf_mb", label: "PDF up to", unit: "MB" },
      { key: "max_output_tokens", label: "report up to", unit: "tokens" },
    ],
  },
];

function ContextSettings({ project, onEditFile }: { project: string; onEditFile: (f: string) => void }) {
  const [view, setView] = useState<ContextConfigView | null>(null);
  const [cfg, setCfg] = useState<ContextConfig | null>(null);
  const [msg, setMsg] = useState("");
  const load = () =>
    api.contextConfig(project).then((v) => {
      setView(v);
      setCfg(v.config);
    });
  useEffect(() => {
    load().catch((e: Error) => setMsg(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);
  if (!view || !cfg) return null;
  const dirty = JSON.stringify(cfg) !== JSON.stringify(view.config);
  const set = (g: string, k: string, v: boolean | number | string) => setCfg({ ...cfg, [g]: { ...cfg[g], [k]: v } });
  const save = async () => {
    try {
      const r = await api.saveContextConfig(project, cfg);
      setMsg(r.problems.length ? r.problems.join("; ") : `Saved to ${view.file}.`);
      await load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <>
      <p className="muted small">
        Kept in <button className="link" onClick={() => onEditFile(view.file)}>{view.file}</button>, a file of the paper: versioned with it and
        shared with anyone who works on it. Missing keys take their defaults.
      </p>
      {!!view.problems.length && <div className="warn small">{view.file}: {view.problems.join("; ")}</div>}
      {(
        <div className="ctx-settings">
          {FIELDS.map((f) => (
            <div className="ctx-row" key={f.group}>
              <div>
                <strong>{f.title}</strong>
                <div className="muted small">{f.help}</div>
              </div>
              <div className="ctx-inputs">
                {f.keys.map(({ key, label, unit }) => {
                  const v = cfg[f.group]?.[key];
                  const d = view.defaults[f.group]?.[key];
                  const off = key !== "enabled" && cfg[f.group]?.enabled === false;
                  if (typeof d === "boolean")
                    return (
                      <label key={key}>
                        <input type="checkbox" checked={!!v} onChange={(e) => set(f.group, key, e.target.checked)} /> {label}
                      </label>
                    );
                  if (key === "model" || key === "edits")
                    return (
                      <label key={key} className={off ? "muted" : ""}>
                        {label}{" "}
                        <select value={String(v)} disabled={off} onChange={(e) => set(f.group, key, e.target.value)}>
                          <option value="">{key === "edits" ? "the router's default" : f.group === "summaries" || f.group === "repeats" ? "the router's choice (fast)" : "the paper's edit model"}</option>
                          {view.aliases.map((a) => <option key={a} value={a}>{a}</option>)}
                        </select>
                      </label>
                    );
                  const [lo, hi] = view.ranges[`${f.group}.${key}`] || [0, 1e9];
                  return (
                    <label key={key} className={off ? "muted" : ""}>
                      {label}{" "}
                      <input type="number" min={lo} max={hi} value={Number(v)} disabled={off} onChange={(e) => set(f.group, key, Number(e.target.value))} />{" "}
                      {unit}
                      {v !== d && <span className="muted small"> (default {String(d)})</span>}
                    </label>
                  );
                })}
              </div>
            </div>
          ))}
          <div className="ctx-actions">
            <button disabled={!dirty} onClick={save}>Save</button>
            <button disabled={!dirty} onClick={() => setCfg(view.config)}>Undo changes</button>
            <button onClick={() => setCfg(view.defaults)}>Defaults</button>
            {msg && <span className="muted small">{msg}</span>}
          </div>
        </div>
      )}
    </>
  );
}
