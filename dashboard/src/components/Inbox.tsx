// Outside material for the paper: paste text or drop files (text, Markdown,
// LaTeX, BibTeX, CSV, PDF). Items stay on this machine, in the project's
// .glossy-tex/inbox, never committed. Each has a spoken name ("inbox 1").
// Clicking an item makes it the material of the next remark: hold the talk key
// and say "summarize this into the introduction".

import { useCallback, useEffect, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { api, type InboxItem } from "../api";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const TEXT_TYPES = /\.(txt|md|markdown|tex|bib|csv|tsv|json|rst|org|html?)$/i;

async function pdfText(file: File): Promise<string> {
  const doc = await pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;
  const pages: string[] = [];
  for (let k = 1; k <= doc.numPages; k++) {
    const tc = await (await doc.getPage(k)).getTextContent();
    let line = "";
    const out: string[] = [];
    for (const it of tc.items as { str?: string; hasEOL?: boolean }[]) {
      line += it.str ?? "";
      if (it.hasEOL) {
        out.push(line);
        line = "";
      }
    }
    if (line) out.push(line);
    pages.push(out.join("\n"));
  }
  return pages.join("\n\n");
}

export async function fileText(file: File): Promise<string> {
  if (/\.pdf$/i.test(file.name) || file.type === "application/pdf") return pdfText(file);
  if (TEXT_TYPES.test(file.name) || file.type.startsWith("text/")) return file.text();
  throw new Error(`${file.name}: not a text or PDF file (for Word files, paste the text)`);
}

type Props = { project: string; active: string | null; onActive: (item: InboxItem | null) => void };

export default function Inbox({ project, active, onActive }: Props) {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [over, setOver] = useState(false);
  const [preview, setPreview] = useState<{ id: string; text: string } | null>(null);

  const load = useCallback(async () => setItems(await api.inbox(project)), [project]);
  useEffect(() => {
    load().catch((e: Error) => setErr(e.message));
  }, [load]);

  const add = async (text: string, title = "", origin = "pasted") => {
    setErr("");
    setBusy(title || "adding…");
    try {
      const it = await api.inboxAdd(project, text, title, origin);
      await load();
      onActive(it);
      setDraft("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  const drop = async (files: FileList) => {
    for (const f of Array.from(files)) {
      try {
        setBusy(`reading ${f.name}…`);
        await add(await fileText(f), f.name, f.name);
      } catch (e) {
        setErr((e as Error).message);
        setBusy("");
      }
    }
  };

  const remove = async (it: InboxItem) => {
    await api.inboxDelete(project, it.id);
    if (active === it.id) onActive(null);
    if (preview?.id === it.id) setPreview(null);
    await load();
  };

  const toggle = (it: InboxItem) => onActive(active === it.id ? null : it);
  const show = async (it: InboxItem) => {
    if (preview?.id === it.id) return setPreview(null);
    const full = await api.inboxGet(project, it.id);
    setPreview({ id: it.id, text: full.text.slice(0, 3000) + (full.text.length > 3000 ? "\n…" : "") });
  };

  return (
    <div
      className={`inbox ${over ? "over" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (e.dataTransfer.files.length) drop(e.dataTransfer.files);
      }}
    >
      <textarea
        placeholder="Paste text here, or drop files (txt, md, tex, PDF). Stays on this machine."
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={3}
      />
      <div className="inbox-bar">
        <button disabled={!draft.trim() || !!busy} onClick={() => add(draft)}>Add to inbox</button>
        <label className="file-pick">
          Files…
          <input type="file" multiple hidden onChange={(e) => e.target.files && drop(e.target.files)} />
        </label>
        {busy && <span className="muted small">{busy}</span>}
      </div>
      {err && <div className="error small">{err}</div>}
      <ul className="inbox-items">
        {items.slice().reverse().map((it) => (
          <li key={it.id} className={active === it.id ? "active" : ""}>
            <button className="pick" onClick={() => toggle(it)} title="use as material for the next remark">
              <strong>{it.name}</strong> <span className="title">{it.title}</span>
              <span className="muted small"> · {it.words.toLocaleString()} words</span>
            </button>
            <button className="link small" onClick={() => show(it)}>{preview?.id === it.id ? "hide" : "view"}</button>
            <button className="link small" onClick={() => remove(it)} title="delete from the inbox">×</button>
            {preview?.id === it.id && <pre className="inbox-preview">{preview.text}</pre>}
          </li>
        ))}
      </ul>
      {!items.length && (
        <div className="muted small">
          Say “summarize inbox 1 at the end of the introduction”, or click an item and say “draft a paragraph from this here” with the cursor in place.
        </div>
      )}
    </div>
  );
}
