// LaTeX source pane (CodeMirror 6). The parent reads the selection through the
// ref when push-to-talk starts, so a selection here can be what a remark is about.

import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { basicSetup } from "codemirror";
import { EditorState, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, WidgetType, keymap, type DecorationSet } from "@codemirror/view";
import { StreamLanguage } from "@codemirror/language";
import { stex } from "@codemirror/legacy-modes/mode/stex";

export type SourceSelection = { from: number; to: number; text: string; line: number };

// The current suggestion of the review queue, shown in place: the text it removes
// struck through, the text it adds after it; a flag underlines its passage.
export type InlineSuggestion = { from: number; to: number; insert: string | null; flag?: boolean };

export type SourceEditorHandle = {
  selection: () => SourceSelection | null;
  cursor: () => { pos: number; line: number; focused: boolean } | null;
  select: (from: number, to: number) => void;
  refresh: () => void;
  goToLine: (line: number) => void;
  cursorLine: () => number;
  flash: (from: number, to: number) => void;
};

type Props = {
  path: string | null;
  text: string;
  onChange: (text: string) => void;
  onSave: () => void;
  onCompile: () => void;
  onShowInPdf: (line: number) => void;
  suggestion?: InlineSuggestion | null;
};

class AddedText extends WidgetType {
  constructor(readonly text: string) {
    super();
  }
  eq(o: AddedText) {
    return o.text === this.text;
  }
  toDOM() {
    const el = document.createElement("span");
    el.className = "cm-sugg-add";
    el.textContent = this.text;
    el.title = "suggested: Tab accepts, Esc dismisses";
    return el;
  }
}

const setSuggestion = StateEffect.define<InlineSuggestion | null>();
const suggestionField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(deco, tr) {
    deco = deco.map(tr.changes);
    for (const e of tr.effects) {
      if (!e.is(setSuggestion)) continue;
      const s = e.value;
      const n = tr.state.doc.length;
      if (!s || s.from < 0 || s.to > n || s.from > s.to) {
        deco = Decoration.none;
        continue;
      }
      const parts = [];
      if (s.to > s.from) parts.push(Decoration.mark({ class: s.flag ? "cm-sugg-flag" : "cm-sugg-del" }).range(s.from, s.to));
      if (!s.flag && s.insert) parts.push(Decoration.widget({ widget: new AddedText(s.insert), side: 1 }).range(s.to));
      deco = Decoration.set(parts, true);
    }
    return deco;
  },
  provide: (f) => EditorView.decorations.from(f),
});

// A short-lived highlight, for "this is the text the remark was about".
const setFlash = StateEffect.define<{ from: number; to: number } | null>();
const flashField = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update(deco, tr) {
    deco = deco.map(tr.changes);
    for (const e of tr.effects) {
      if (e.is(setFlash)) {
        deco = e.value && e.value.to > e.value.from
          ? Decoration.set([Decoration.mark({ class: "cm-glossy-flash" }).range(e.value.from, e.value.to)])
          : Decoration.none;
      }
    }
    return deco;
  },
  provide: (f) => EditorView.decorations.from(f),
});

const SourceEditor = forwardRef<SourceEditorHandle, Props>(function SourceEditor(
  { path, text, onChange, onSave, onCompile, onShowInPdf, suggestion },
  ref,
) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const handlers = useRef({ onChange, onSave, onCompile, onShowInPdf });
  handlers.current = { onChange, onSave, onCompile, onShowInPdf };
  const applying = useRef(false);

  useEffect(() => {
    const v = new EditorView({
      parent: host.current!,
      state: EditorState.create({
        doc: text,
        extensions: [
          basicSetup,
          StreamLanguage.define(stex),
          EditorView.lineWrapping,
          flashField,
          suggestionField,
          keymap.of([
            { key: "Mod-s", preventDefault: true, run: () => (handlers.current.onSave(), true) },
            { key: "Mod-Enter", preventDefault: true, run: () => (handlers.current.onCompile(), true) },
            {
              key: "Mod-j",
              preventDefault: true,
              run: (vw) => (handlers.current.onShowInPdf(vw.state.doc.lineAt(vw.state.selection.main.head).number), true),
            },
          ]),
          EditorView.updateListener.of((u) => {
            if (u.docChanged && !applying.current) handlers.current.onChange(u.state.doc.toString());
          }),
        ],
      }),
    });
    view.current = v;
    return () => v.destroy();
    // the editor is created once; text changes are pushed in below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Replace the document when a different file is opened or the file changes on the server.
  useEffect(() => {
    const v = view.current;
    if (!v || v.state.doc.toString() === text) return;
    applying.current = true;
    const head = Math.min(v.state.selection.main.head, text.length);
    v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: text }, selection: { anchor: head } });
    applying.current = false;
  }, [text, path]);

  // show the current suggestion in place (after the text above is in)
  useEffect(() => {
    const v = view.current;
    if (!v) return;
    v.dispatch({ effects: setSuggestion.of(suggestion || null) });
  }, [suggestion, text, path]);

  useImperativeHandle(ref, () => ({
    cursor() {
      const v = view.current;
      if (!v) return null;
      const head = v.state.selection.main.head;
      return { pos: head, line: v.state.doc.lineAt(head).number, focused: v.hasFocus };
    },
    refresh() {
      const v = view.current;
      if (!v) return;
      v.requestMeasure();
      v.dispatch({ effects: EditorView.scrollIntoView(v.state.selection.main.head, { y: "center" }) });
    },
    select(from: number, to: number) {
      const v = view.current;
      if (!v) return;
      const a = Math.max(0, Math.min(from, v.state.doc.length)), b = Math.max(a, Math.min(to, v.state.doc.length));
      v.dispatch({ selection: { anchor: a, head: b }, effects: EditorView.scrollIntoView(a, { y: "start" }) });
      v.focus();
    },
    selection() {
      const v = view.current;
      if (!v) return null;
      const s = v.state.selection.main;
      if (s.empty) return null;
      return { from: s.from, to: s.to, text: v.state.sliceDoc(s.from, s.to), line: v.state.doc.lineAt(s.from).number };
    },
    goToLine(line: number) {
      const v = view.current;
      if (!v) return;
      const l = v.state.doc.line(Math.max(1, Math.min(line, v.state.doc.lines)));
      v.dispatch({ selection: { anchor: l.from }, effects: [EditorView.scrollIntoView(l.from, { y: "center" }), setFlash.of({ from: l.from, to: l.to })] });
      v.focus();
      setTimeout(() => view.current?.dispatch({ effects: setFlash.of(null) }), 1800);
    },
    cursorLine() {
      const v = view.current;
      return v ? v.state.doc.lineAt(v.state.selection.main.head).number : 1;
    },
    flash(from: number, to: number) {
      const v = view.current;
      if (!v) return;
      v.dispatch({ effects: setFlash.of({ from, to: Math.min(to, v.state.doc.length) }) });
      setTimeout(() => view.current?.dispatch({ effects: setFlash.of(null) }), 2500);
    },
  }));

  return <div className="source-editor" ref={host} />;
});

export default SourceEditor;
