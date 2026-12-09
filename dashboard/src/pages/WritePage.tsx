import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, type Commit, type InboxItem, type OutlineRow, type PdfBox, type Proposal } from "../api";
import { buildAnnotations, type PressContext } from "../annotate";
import ActionPanel, { laneOf, type ActionPanelHandle, type Lane } from "../components/ActionPanel";
import CompileProblems from "../components/CompileProblems";
import type { InlineSuggestion } from "../components/SourceEditor";
import type { PdfMarker } from "../components/PdfPane";
import Inbox from "../components/Inbox";
import CompileLog from "../components/CompileLog";
import PdfPane, { type PdfPaneHandle } from "../components/PdfPane";
import SourceEditor, { type SourceEditorHandle } from "../components/SourceEditor";
import { useEditor } from "../state";
import { VoiceSession, type Result } from "../voice";

type View = "both" | "tex" | "pdf";

// spoken one-word commands for the review queue
const COMMANDS: Record<string, "accept" | "dismiss" | "skip" | "why" | "undo"> = {
  undo: "undo", "undo that": "undo", "undo it": "undo", "take that back": "undo",
  next: "accept", accept: "accept", yes: "accept", done: "accept", "accept it": "accept",
  skip: "skip", later: "skip", "skip it": "skip",
  dismiss: "dismiss", no: "dismiss", reject: "dismiss", "dismiss it": "dismiss",
  why: "why", "why that": "why", "why this": "why",
};
const VIEW_KEY = "glossy-tex-view";

export default function WritePage() {
  const ed = useEditor();
  const nav = useNavigate();
  const source = useRef<SourceEditorHandle>(null);
  const pdf = useRef<PdfPaneHandle>(null);
  const talk = useRef<HTMLButtonElement>(null);
  const [voice, setVoice] = useState<VoiceSession | null>(null);
  const [voiceState, setVoiceState] = useState<"off" | "connecting" | "ready" | "recording" | "error">("off");
  const [voiceMsg, setVoiceMsg] = useState("");
  const [pdfStatus, setPdfStatus] = useState("");
  const [zoom, setZoom] = useState(1);
  const [boxes, setBoxes] = useState<PdfBox[]>([]);
  const [material, setMaterial] = useState<InboxItem | null>(null);
  const materialRef = useRef<InboxItem | null>(null);
  materialRef.current = material;
  const [side, setSide] = useState<"heard" | "inbox">("heard");
  const [outline, setOutline] = useState<OutlineRow[]>([]);
  const [showLog, setShowLog] = useState(false);
  // the newest version, for "Undo" (button and spoken)
  const [last, setLast] = useState<Commit | null>(null);
  useEffect(() => {
    if (!ed.project) return;
    api.history(ed.project.name).then((h) => setLast(h[0] && h[0].undoable ? h[0] : null), () => setLast(null));
  }, [ed.project, ed.proposals, ed.changes, ed.pdfVersion]);
  const lastRef = useRef<Commit | null>(null);
  lastRef.current = last;
  // the review queue, seen from the page: the current item (shown in place in the
  // source) and the open ones (dots in the PDF margin)
  const actions = useRef<ActionPanelHandle>(null);
  const [current, setCurrent] = useState<Proposal | null>(null);
  const [open, setOpen] = useState<Proposal[]>([]);
  const [places, setPlaces] = useState<Record<string, PdfBox | null>>({});
  // spoken remarks and suggestions are separate lanes; a new spoken edit brings its lane forward
  const [lane, setLane] = useState<Lane>("remarks");
  const openRemarks = ed.proposals.filter((p) => (p.status === "pending" || p.status === "note") && laneOf(p) === "remarks");
  const openSuggestions = ed.proposals.filter((p) => p.status === "pending" && laneOf(p) === "suggestions");
  const problemCount = (ed.lastCompile?.errors?.length || 0) + (ed.lastCompile?.warnings?.length || 0);
  const errorCount = ed.lastCompile?.errors?.length || 0;
  // a compile with errors brings the Compile lane forward, unless remarks are waiting
  useEffect(() => {
    if (ed.lastCompile && !ed.lastCompile.ok && errorCount && !openRemarks.length) setLane("compile");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ed.lastCompile]);
  const remarkCount = useRef(openRemarks.length);
  useEffect(() => {
    if (openRemarks.length > remarkCount.current) setLane("remarks");
    remarkCount.current = openRemarks.length;
  }, [openRemarks.length]);
  // source only, PDF only, or both side by side; remembered in this browser
  const [view, setViewState] = useState<View>(() => {
    try {
      const v = localStorage.getItem(VIEW_KEY);
      return v === "tex" || v === "pdf" ? v : "both";
    } catch {
      return "both";
    }
  });
  const viewRef = useRef<View>(view);
  viewRef.current = view;
  const setView = (v: View) => {
    setViewState(v);
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* private mode: not remembered */
    }
  };
  // a jump to the side that is hidden shows both
  const showSource = () => viewRef.current === "pdf" && setView("both");
  const showPdf = () => viewRef.current === "tex" && setView("both");
  const { project, settings } = ed;
  const edRef = useRef(ed);
  edRef.current = ed;

  // ---- voice -------------------------------------------------------------------------
  const onResult = useCallback(async (r: Result) => {
    const e = edRef.current;
    if (!e.project) return;
    // a one-word remark steers the review queue instead of asking for an edit
    const word = r.text.toLowerCase().replace(/[^a-z ]/g, "").trim();
    const command = COMMANDS[word];
    if (command === "undo") {
      const l = lastRef.current;
      const ok = l ? await e.rollback({ version: l.id }) : false;
      e.updateRemark(r.utteranceId, { text: r.text, status: l ? (ok ? `undone: ${l.message}` : "could not undo") : "nothing to undo" });
      return;
    }
    if (command && actions.current) {
      const a = actions.current;
      let said = "";
      if (command === "accept") said = a.accept() ? "accepted; next" : "nothing to accept";
      else if (command === "dismiss") said = a.dismiss() ? "dismissed; next" : "nothing to dismiss";
      else if (command === "skip") said = a.skip() ? "skipped" : "nothing else open";
      else said = a.why();
      e.updateRemark(r.utteranceId, { text: r.text, status: said });
      if (command === "why") e.say(said);
      return;
    }
    const built = buildAnnotations(r, pdf.current);
    built.targets.forEach((t) => pdf.current?.markLinked(t));
    if (!built.annotations.length) {
      e.updateRemark(r.utteranceId, { text: r.text, status: "nothing heard" });
      return;
    }
    e.updateRemark(r.utteranceId, { text: r.text, status: `${built.annotations.length} remark(s) → asking ${e.settings.model || e.config?.llm.default || "the model"}…` });
    try {
      const { proposals } = await api.annotate(e.project.name, built.annotations, e.settings.model || undefined);
      e.addProposals(proposals);
      const ok = proposals.filter((p) => p.status === "pending").length;
      const notes = proposals.filter((p) => p.status === "note").length;
      const bad = proposals.length - ok - notes;
      e.updateRemark(r.utteranceId, {
        proposals: proposals.map((p) => p.id),
        status: [ok && `${ok} edit(s) to review`, notes && `${notes} note(s)`, bad && `${bad} failed`].filter(Boolean).join(", ") || "no edits",
      });
    } catch (err) {
      e.updateRemark(r.utteranceId, { status: `proposal failed: ${(err as Error).message}` });
    }
  }, []);

  useEffect(() => {
    if (!project) return;
    let closed = false;
    const v = new VoiceSession({
      token: settings.glossyToken,
      key: settings.pushKey,
      project: project.name,
      onStart: () => setVoiceState("recording"),
      onClip: (id) => {
        setVoiceState("ready");
        edRef.current.addRemark({ id, text: "…", time: Date.now(), status: "transcribing", proposals: [] });
      },
      onTranscript: (id, text) => edRef.current.updateRemark(id, { text, status: "linking" }),
      onResult,
      onError: (m) => {
        setVoiceState("error");
        setVoiceMsg(m);
      },
      mockSpeech: () => edRef.current.settings.mockSpeech,
      pressContext: () => {
        const ctx: PressContext = {};
        // only what is on screen counts: a hidden pane's selection is not meant
        const path = edRef.current.path;
        if (viewRef.current !== "pdf") {
          const sel = source.current?.selection();
          if (sel && path) ctx.editor = { path, ...sel };
          const cur = source.current?.cursor();
          if (cur && path) ctx.cursor = { path, ...cur };
        }
        ctx.pdf = viewRef.current !== "tex" ? pdf.current?.selection() || null : null;
        const m = materialRef.current;
        ctx.inbox = m ? { id: m.id, name: m.name } : null;
        return ctx as Record<string, unknown>;
      },
    });
    setVoiceState("connecting");
    v.open().then(
      () => {
        if (closed) return v.close();
        setVoice(v);
        setVoiceState("ready");
        setVoiceMsg("");
        if (talk.current && v.bindButtonFn) v.bindButtonFn(talk.current);
      },
      (err: Error) => {
        setVoiceState("error");
        setVoiceMsg(`${err.message}. Is the GLOSSY server running (glossy serve) and proxied at /glossy?`);
      },
    );
    return () => {
      closed = true;
      v.close();
      setVoice(null);
    };
  }, [project, settings.glossyToken, settings.pushKey, onResult]);

  // ---- jumps between source and PDF ---------------------------------------------------
  useEffect(() => {
    if (!ed.jump || ed.jump.path !== ed.path) return;
    if (ed.jump.from !== undefined && ed.jump.to !== undefined) source.current?.select(ed.jump.from, ed.jump.to);
    else source.current?.goToLine(ed.jump.line);
  }, [ed.jump, ed.path]);

  // the current item, in place in the source when it is in the open file
  const suggestion = useMemo<InlineSuggestion | null>(() => {
    if (!current || !ed.path || current.status !== "pending") return null;
    const part = (current.parts || []).find((pt) => pt.file === ed.path) || (current.file === ed.path ? { edits: current.edits } : null);
    if (!part) return null;
    if (current.kind === "flag") {
      const at = current.span ? ed.text.indexOf(current.span) : -1;
      return at >= 0 && ed.text.indexOf(current.span!, at + 1) < 0 ? { from: at, to: at + current.span!.length, insert: null, flag: true } : null;
    }
    const e0 = part.edits?.[0];
    if (!e0) return null;
    const base = ed.text.indexOf(e0.old);
    if (base < 0 || ed.text.indexOf(e0.old, base + 1) >= 0) return null;
    let pre = 0;
    while (pre < e0.old.length && pre < e0.new.length && e0.old[pre] === e0.new[pre]) pre++;
    let suf = 0;
    while (suf < e0.old.length - pre && suf < e0.new.length - pre && e0.old[e0.old.length - 1 - suf] === e0.new[e0.new.length - 1 - suf]) suf++;
    return { from: base + pre, to: base + e0.old.length - suf, insert: e0.new.slice(pre, e0.new.length - suf) };
  }, [current, ed.path, ed.text]);

  // where the open items are in the PDF (one SyncTeX call for all of them)
  const placeKey = open.filter((p) => p.file).map((p) => `${p.id}:${p.file}:${p.line_start}`).join("|");
  useEffect(() => {
    if (!project || !ed.pdfVersion || !placeKey) {
      setPlaces({});
      return;
    }
    const points = open.filter((p) => p.file).map((p) => ({ id: p.id, path: p.file!, line: p.line_start || 1 }));
    const t = setTimeout(() => api.pdfPlaces(project.name, points).then(setPlaces, () => setPlaces({})), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, ed.pdfVersion, placeKey]);
  const markers = useMemo<PdfMarker[]>(
    () =>
      open.flatMap((p) => {
        const b = places[p.id];
        return b
          ? [{ id: p.id, page: b.page, y: b.y + b.h / 2, kind: p.kind === "flag" ? "flag" : "edit", title: p.instruction, current: p.id === current?.id } as PdfMarker]
          : [];
      }),
    [open, places, current],
  );

  // a failed compile opens its log
  useEffect(() => {
    if (ed.lastCompile && !ed.lastCompile.ok) setShowLog(true);
  }, [ed.lastCompile]);

  // a pane that was hidden measures itself again when shown
  useEffect(() => {
    if (view !== "pdf") source.current?.refresh();
  }, [view]);

  // the parts of the paper (sections, abstract): click to select one whole
  useEffect(() => {
    if (!project) return;
    api.outline(project.name).then(setOutline, () => setOutline([]));
  }, [project, ed.version, ed.pdfVersion]);

  const toSource = async (page: number, x: number, y: number) => {
    if (!project) return;
    const hits = await api.toSource(project.name, page, x, y);
    if (hits[0]) {
      showSource();
      await ed.jumpTo(hits[0].path, hits[0].line);
    }
    else ed.say("SyncTeX found no source line there");
  };
  const toPdf = async (line: number) => {
    if (!project || !ed.path) return;
    const b = await api.toPdf(project.name, ed.path, line);
    if (b.length) {
      showPdf();
      setBoxes(b);
    }
    else ed.say("SyncTeX found no place in the PDF for that line (compile first?)");
  };

  const goToProposal = async (p: Proposal) => {
    if (!project || !p.file) return;
    showSource();
    await ed.jumpTo(p.file, p.line_start || 1);
    const b = await api.toPdf(project.name, p.file, p.line_start || 1).catch(() => []);
    if (b.length) setBoxes(b);
  };

  if (!project) {
    return (
      <div className="empty">
        No project open. <button onClick={() => nav("/")}>Choose a project</button>
      </div>
    );
  }

  const keyName = settings.pushKey === "Alt" ? "Option/Alt" : settings.pushKey === " " ? "Space" : settings.pushKey;
  const textFiles = project.files.filter((f) => f.kind === "text");
  const figures = project.files.filter((f) => f.kind === "figure");
  return (
    <div className="write">
      <div className="toolbar">
        <strong>{project.name}</strong>
        <span className="muted">{ed.path}{ed.dirty ? " •" : ""}</span>
        <button onClick={() => ed.save()} disabled={!ed.dirty}>Save</button>
        <button onClick={() => ed.compile()} disabled={ed.compiling}>{ed.compiling ? "Compiling…" : "Compile"}</button>
        <button
          disabled={!last}
          title={last ? `Undo the last change: ${last.message} (or say "undo"); Versions has the whole history` : "nothing to undo"}
          onClick={() => last && ed.rollback({ version: last.id })}
        >
          Undo
        </button>
        {ed.lastCompile && (
          <button
            className={`log-button ${ed.lastCompile.ok ? "" : "bad"}`}
            title="the compile log"
            onClick={() => setShowLog(!showLog)}
          >
            {ed.lastCompile.ok ? "Log" : `Log · ${ed.lastCompile.errors?.length || "!"} error${ed.lastCompile.errors?.length === 1 ? "" : "s"}`}
            {!!ed.lastCompile.warnings?.length && ` · ${ed.lastCompile.warnings.length} warning${ed.lastCompile.warnings.length === 1 ? "" : "s"}`}
          </button>
        )}
        <span className="sep" />
        <button ref={talk} className={`talk ${voiceState}`} disabled={voiceState !== "ready" && voiceState !== "recording"} title={`hold to talk, or hold ${keyName}`}>
          {voiceState === "recording" ? "Listening…" : voiceState === "connecting" ? "Connecting…" : voiceState === "error" ? "Voice off" : `Hold to talk (${keyName})`}
        </button>
        <span className="sep" />
        <div className="view-switch" role="radiogroup" aria-label="view">
          {(["tex", "both", "pdf"] as View[]).map((v) => (
            <button key={v} role="radio" aria-checked={view === v} className={view === v ? "active" : ""} onClick={() => setView(v)}>
              {v === "tex" ? "TeX" : v === "pdf" ? "PDF" : "Both"}
            </button>
          ))}
        </div>
        {view !== "tex" && (
          <>
            <button onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.15).toFixed(2)))}>−</button>
            <span className="muted">{Math.round(zoom * 100)}%</span>
            <button onClick={() => setZoom((z) => Math.min(2.5, +(z + 0.15).toFixed(2)))}>+</button>
          </>
        )}
        {ed.message && <span className="message" onClick={() => ed.say(null)}>{ed.message}</span>}
      </div>
      {voiceMsg && <div className="voice-error">{voiceMsg}</div>}
      <div className={`panes view-${view}`}>
        <aside className="files">
          {textFiles.map((f) => (
            <button key={f.path} className={f.path === ed.path ? "active" : ""} onClick={async () => { if (await ed.save()) await ed.openFile(f.path); }}>
              {f.path}{f.main ? " ★" : ""}
            </button>
          ))}
          {outline.length > 0 && <div className="muted small side-head">sections</div>}
          {outline.map((o) => (
            <button
              key={`${o.file}:${o.start}`}
              className="outline-row"
              title={`select ${o.label} (${o.words} words), then talk: “summarize this”`}
              onClick={async () => {
                if (o.file !== ed.path && !(await ed.save())) return;
                showSource();
                await ed.jumpTo(o.file, o.line_start, { from: o.start, to: o.end });
              }}
            >
              {o.key === "abstract" ? "Abstract" : o.label.replace(/^section /, "")}
            </button>
          ))}
          {figures.length > 0 && <div className="muted small side-head">figures</div>}
          {figures.map((f) => <div key={f.path} className="muted small">{f.path}</div>)}
        </aside>
        <section className="source">
          <SourceEditor
            ref={source}
            path={ed.path}
            text={ed.text}
            onChange={ed.setText}
            onSave={() => ed.save()}
            onCompile={() => ed.compile()}
            onShowInPdf={toPdf}
            suggestion={suggestion}
          />
        </section>
        <section className="pdf">
          {ed.pdfVersion ? (
            <PdfPane
              ref={pdf}
              url={api.pdfUrl(project.name, ed.pdfVersion)}
              source={`glossy-tex:${project.name}/${project.main.replace(/\.tex$/, ".pdf")}`}
              logger={voice?.logger as never}
              zoom={zoom}
              boxes={boxes}
              markers={markers}
              onMarker={(id) => actions.current?.focus(id)}
              onJump={toSource}
              onStatus={setPdfStatus}
            />
          ) : (
            <div className="empty">Not compiled yet. <button onClick={() => ed.compile()}>Compile</button></div>
          )}
          <div className="pdf-status muted small">{pdfStatus}</div>
        </section>
      </div>
      {showLog && <CompileLog onClose={() => setShowLog(false)} />}
      <div className="bottom">
        <div className="lane-wrap">
          <div className="lane-tabs" role="tablist">
            <button role="tab" aria-selected={lane === "remarks"} className={lane === "remarks" ? "active" : ""} onClick={() => setLane("remarks")}>
              Your remarks{openRemarks.length ? ` (${openRemarks.length})` : ""}
            </button>
            <button role="tab" aria-selected={lane === "suggestions"} className={lane === "suggestions" ? "active" : ""} onClick={() => setLane("suggestions")}>
              Suggestions{openSuggestions.length ? ` (${openSuggestions.length})` : ""}
            </button>
            <button role="tab" aria-selected={lane === "compile"} className={`${lane === "compile" ? "active" : ""} ${errorCount ? "bad" : ""}`} onClick={() => setLane("compile")}>
              Compile{problemCount ? ` (${errorCount ? `${errorCount} error${errorCount === 1 ? "" : "s"}, ` : ""}${problemCount - errorCount} warning${problemCount - errorCount === 1 ? "" : "s"})` : ""}
            </button>
          </div>
          <div className={lane === "compile" ? "compile-lane" : "one-lane"}>
          {lane === "compile" && <CompileProblems onFixed={() => setLane("compile")} />}
        <ActionPanel
          ref={actions}
          lane={lane}
          onGoTo={goToProposal}
          onCurrent={(p, q) => {
            setCurrent(p);
            setOpen(q);
          }}
        />
          </div>
        </div>
        <div className="side-panel">
          <div className="tabs">
            <button className={side === "heard" ? "active" : ""} onClick={() => setSide("heard")}>Heard</button>
            <button className={side === "inbox" ? "active" : ""} onClick={() => setSide("inbox")}>
              Inbox{material ? ` · ${material.name}` : ""}
            </button>
            {material && (
              <button className="link small" title="stop using this material" onClick={() => setMaterial(null)}>
                ×
              </button>
            )}
          </div>
          {side === "inbox" ? (
            <Inbox project={project.name} active={material?.id || null} onActive={setMaterial} />
          ) : (
            <div className="remarks">
              {ed.remarks.slice(0, 6).map((r) => (
                <div key={r.id} className="remark">
                  <span className="said">“{r.text}”</span> <span className="muted">{r.status}</span>
                </div>
              ))}
              {!ed.remarks.length && (
                <div className="muted small">
                  Select text (in the PDF or the source) or point at it, hold {keyName} and say what should change. Shift-drag draws a box on a figure.
                  Bigger: name it (“summarize section 2”, “condense the abstract to 150 words”) or click a section on the left first.
                  Material from elsewhere goes in the Inbox. Double-click the PDF to jump to the source; ⌘/Ctrl-J shows the cursor line in the PDF.
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
