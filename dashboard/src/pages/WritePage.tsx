import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, type PdfBox, type Proposal } from "../api";
import { buildAnnotations, type PressContext } from "../annotate";
import ActionPanel from "../components/ActionPanel";
import PdfPane, { type PdfPaneHandle } from "../components/PdfPane";
import SourceEditor, { type SourceEditorHandle } from "../components/SourceEditor";
import { useEditor } from "../state";
import { VoiceSession, type Result } from "../voice";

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
  const { project, settings } = ed;
  const edRef = useRef(ed);
  edRef.current = ed;

  // ---- voice -------------------------------------------------------------------------
  const onResult = useCallback(async (r: Result) => {
    const e = edRef.current;
    if (!e.project) return;
    const built = buildAnnotations(r, pdf.current);
    built.targets.forEach((t) => pdf.current?.markLinked(t));
    if (!built.annotations.length) {
      e.updateRemark(r.utteranceId, { text: r.text, status: "nothing selected or pointed at: select text, or say “this” while pointing" });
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
        const sel = source.current?.selection();
        const path = edRef.current.path;
        if (sel && path) ctx.editor = { path, ...sel };
        ctx.pdf = pdf.current?.selection() || null;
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
    if (ed.jump && ed.jump.path === ed.path) source.current?.goToLine(ed.jump.line);
  }, [ed.jump, ed.path]);

  const toSource = async (page: number, x: number, y: number) => {
    if (!project) return;
    const hits = await api.toSource(project.name, page, x, y);
    if (hits[0]) await ed.jumpTo(hits[0].path, hits[0].line);
    else ed.say("SyncTeX found no source line there");
  };
  const toPdf = async (line: number) => {
    if (!project || !ed.path) return;
    const b = await api.toPdf(project.name, ed.path, line);
    if (b.length) setBoxes(b);
    else ed.say("SyncTeX found no place in the PDF for that line (compile first?)");
  };

  const goToProposal = async (p: Proposal) => {
    if (!project || !p.file) return;
    await ed.jumpTo(p.file, p.line_start || 1);
    const b = await api.toPdf(project.name, p.file, p.line_start || 1).catch(() => []);
    if (b.length) setBoxes(b);
  };

  if (!project) {
    return (
      <div className="empty">
        No project open. <button onClick={() => nav("/projects")}>Choose a project</button>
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
        <span className="sep" />
        <button ref={talk} className={`talk ${voiceState}`} disabled={voiceState !== "ready" && voiceState !== "recording"} title={`hold to talk, or hold ${keyName}`}>
          {voiceState === "recording" ? "Listening…" : voiceState === "connecting" ? "Connecting…" : voiceState === "error" ? "Voice off" : `Hold to talk (${keyName})`}
        </button>
        <span className="sep" />
        <button onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.15).toFixed(2)))}>−</button>
        <span className="muted">{Math.round(zoom * 100)}%</span>
        <button onClick={() => setZoom((z) => Math.min(2.5, +(z + 0.15).toFixed(2)))}>+</button>
        {ed.message && <span className="message" onClick={() => ed.say(null)}>{ed.message}</span>}
      </div>
      {voiceMsg && <div className="voice-error">{voiceMsg}</div>}
      <div className="panes">
        <aside className="files">
          {textFiles.map((f) => (
            <button key={f.path} className={f.path === ed.path ? "active" : ""} onClick={async () => { if (await ed.save()) await ed.openFile(f.path); }}>
              {f.path}{f.main ? " ★" : ""}
            </button>
          ))}
          {figures.length > 0 && <div className="muted small">figures</div>}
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
              onJump={toSource}
              onStatus={setPdfStatus}
            />
          ) : (
            <div className="empty">Not compiled yet. <button onClick={() => ed.compile()}>Compile</button></div>
          )}
          <div className="pdf-status muted small">{pdfStatus}</div>
        </section>
      </div>
      <div className="bottom">
        <ActionPanel onGoTo={goToProposal} />
        <div className="remarks">
          <div className="muted small heard">Heard</div>
          {ed.remarks.slice(0, 6).map((r) => (
            <div key={r.id} className="remark">
              <span className="said">“{r.text}”</span> <span className="muted">{r.status}</span>
            </div>
          ))}
          {!ed.remarks.length && (
            <div className="muted small">
              Select text (in the PDF or the source) or point at it, hold {keyName} and say what should change. Shift-drag draws a box on a figure.
              Double-click the PDF to jump to the source; ⌘/Ctrl-J shows the cursor line in the PDF; ⌘/Ctrl-Enter compiles.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
