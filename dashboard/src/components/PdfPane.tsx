// The compiled PDF: pages with pdf.js text layers, figure boxes, hover
// feedback, shift-drag boxes, double-click to jump to the source.
//
// Item ids follow GLOSSY's text grounding: "p3/t:120-151" for a text span on
// page 3, "p2/fig:1" for Figure 1, "p2/box:x,y,w,h" for a drawn box (PDF points
// from the page's top left).

import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { SurfaceSet, TextSurface, parseItem } from "@glossy/clients/text.js";
import { findFigures, figureAt } from "@glossy/clients/pdffigures.js";
import type { PdfBox, SourceHit } from "../api";

export type PdfMarker = { id: string; page: number; y: number; kind: "edit" | "flag"; title: string; current: boolean };

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const RFC3778 = "http://tools.ietf.org/rfc/rfc3778";

type Figure = { id: string; number: string | null; caption: string | null; rect: { x: number; y: number; w: number; h: number }; el?: HTMLDivElement };
type PageInfo = { n: number; div: HTMLDivElement; figures: Figure[] };
type Logger = { log: (type: string, payload: Record<string, unknown>) => unknown; hitTest: unknown; bind: (el: HTMLElement) => () => void };

export type Link = { word: string; word_index: number; item: string; method: string; event_type?: string | null };
export type Target = Record<string, unknown> & { kind: string; label: string; page: number };
export type PdfSelection = { item: string; text: string; page: number };

export type PdfPaneHandle = {
  targetFor: (link: Link, words: { word: string }[]) => Target | null;
  selection: () => PdfSelection | null;
  markLinked: (t: Target) => void;
  source: () => string;
};

type Props = {
  url: string | null;
  source: string; // URI recorded as the annotation target's source
  logger: Logger | null;
  zoom: number;
  boxes: PdfBox[]; // synctex "show in PDF" boxes to flash
  markers?: PdfMarker[]; // open items of the review queue, as dots in the margin
  onMarker?: (id: string) => void;
  onJump: (page: number, x: number, y: number) => void;
  onStatus: (msg: string) => void;
};

const fmt = (v: number) => +v.toFixed(2);
const viewrect = (page: number, r: number[]) => ({ type: "FragmentSelector", conformsTo: RFC3778, value: `page=${page}&viewrect=${r.map(fmt).join(",")}` });
const figLabel = (f: Figure) => (f.number ? `Figure ${f.number}` : "figure");

const PdfPane = forwardRef<PdfPaneHandle, Props>(function PdfPane({ url, source, logger, zoom, boxes, markers, onMarker, onJump, onStatus }, ref) {
  const pagesEl = useRef<HTMLDivElement>(null);
  const set = useRef<InstanceType<typeof SurfaceSet> | null>(null);
  const pages = useRef(new Map<number, PageInfo>());
  const scale = useRef(1.4);
  const [loaded, setLoaded] = useState(0);
  const handlers = useRef({ onJump, onStatus });
  handlers.current = { onJump, onStatus };
  const hl = (globalThis as { CSS?: { highlights?: Map<string, unknown> } }).CSS?.highlights;

  const paint = (name: string, spans: { surface: string; start: number; end: number }[]) => {
    if (!hl || !set.current) return;
    const ranges = spans.map((s) => set.current!.surfaces.get(s.surface)?.rangeFor(s.start, s.end)).filter(Boolean);
    if (ranges.length) hl.set(name, new (globalThis as unknown as { Highlight: new (...r: unknown[]) => unknown }).Highlight(...ranges));
    else hl.delete(name);
  };

  // ---- render --------------------------------------------------------------------
  useEffect(() => {
    const host = pagesEl.current!;
    if (!url) {
      host.replaceChildren();
      return;
    }
    let cancelled = false;
    const scrollTop = host.scrollTop;
    (async () => {
      let doc: pdfjs.PDFDocumentProxy;
      try {
        doc = await pdfjs.getDocument({ url }).promise;
      } catch (e) {
        handlers.current.onStatus(`PDF not available: ${(e as Error).message}`);
        return;
      }
      if (cancelled) return;
      const frag = document.createElement("div");
      const newSet = new SurfaceSet(host);
      const newPages = new Map<number, PageInfo>();
      const first = await doc.getPage(1);
      const fit = (host.clientWidth - 28) / first.getViewport({ scale: 1 }).width;
      const s = Math.max(0.5, Math.min(3, fit * zoom));
      scale.current = s;
      const dpr = window.devicePixelRatio || 1;
      for (let n = 1; n <= doc.numPages; n++) {
        const page = n === 1 ? first : await doc.getPage(n);
        if (cancelled) return;
        const viewport = page.getViewport({ scale: s });
        const div = document.createElement("div");
        div.className = "pdf-page";
        div.style.width = `${Math.floor(viewport.width)}px`;
        div.style.height = `${Math.floor(viewport.height)}px`;
        div.style.setProperty("--total-scale-factor", String(s));
        div.style.setProperty("--scale-round-x", "1px");
        div.style.setProperty("--scale-round-y", "1px");
        div.dataset.page = String(n);
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width * dpr);
        canvas.height = Math.floor(viewport.height * dpr);
        canvas.style.width = div.style.width;
        canvas.style.height = div.style.height;
        const textDiv = document.createElement("div");
        textDiv.className = "textLayer";
        div.append(canvas, textDiv);
        frag.append(div);
        await page.render({ canvas, canvasContext: canvas.getContext("2d")!, viewport, transform: dpr === 1 ? undefined : [dpr, 0, 0, dpr, 0, 0] }).promise;
        await new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: textDiv, viewport }).render();
        newSet.add(new TextSurface(textDiv, { id: `p${n}`, page: n, source, separateElements: true }));
        const figures: Figure[] = findFigures(await page.getOperatorList(), pdfjs.OPS, page.view, (await page.getTextContent()).items);
        for (const f of figures) {
          const fb = document.createElement("div");
          fb.className = "figbox";
          Object.assign(fb.style, { left: `${f.rect.x * s}px`, top: `${f.rect.y * s}px`, width: `${f.rect.w * s}px`, height: `${f.rect.h * s}px` });
          fb.innerHTML = `<span>${figLabel(f)}</span>`;
          f.el = fb;
          div.append(fb);
        }
        newPages.set(n, { n, div, figures });
      }
      if (cancelled) return;
      host.replaceChildren(...frag.children);
      host.scrollTop = scrollTop;
      set.current = newSet;
      pages.current = newPages;
      setLoaded(Date.now());
      const nfig = [...newPages.values()].reduce((a, p) => a + p.figures.length, 0);
      handlers.current.onStatus(`${doc.numPages} pages, ${nfig} figures`);
    })();
    return () => {
      cancelled = true;
    };
  }, [url, zoom, source]);

  // ---- hit testing --------------------------------------------------------------------
  const pageAt = (cx: number, cy: number) => {
    for (const p of pages.current.values()) {
      const r = p.div.getBoundingClientRect();
      if (cx >= r.left && cx <= r.right && cy >= r.top && cy <= r.bottom) {
        return { page: p, x: (cx - r.left) / scale.current, y: (cy - r.top) / scale.current };
      }
    }
    return null;
  };
  const figureHit = (cx: number, cy: number) => {
    const at = pageAt(cx, cy);
    const f = at && figureAt(at.page.figures, at.x, at.y);
    return f ? { figure: f.figure as Figure, item: `p${at!.page.n}/${f.figure.id}` } : null;
  };

  // Bind the GLOSSY event logger: clicks and the pointer trace are reported
  // relative to the pages container, and resolved to words or figures.
  useEffect(() => {
    if (!logger || !loaded) return;
    const host = pagesEl.current!;
    logger.hitTest = (x: number, y: number) => {
      const w = set.current?.wordAt(x, y);
      if (w) return w.item;
      const c = host.getBoundingClientRect();
      return figureHit(c.left + x, c.top + y)?.item || null;
    };
    const unbind = [logger.bind(host), set.current!.bindSelection(logger)];
    return () => unbind.forEach((f: () => void) => f());
  }, [logger, loaded]);

  // Hover feedback, shift-drag boxes, double-click to source.
  useEffect(() => {
    const host = pagesEl.current!;
    let hoverFig: Figure | null = null;
    let drag: { at: NonNullable<ReturnType<typeof pageAt>>; el: HTMLDivElement; box?: { x: number; y: number; w: number; h: number } } | null = null;
    const move = (e: PointerEvent) => {
      if (drag) {
        const r = drag.at.page.div.getBoundingClientRect(), s = scale.current;
        const x = Math.min(Math.max(0, (e.clientX - r.left) / s), r.width / s), y = Math.min(Math.max(0, (e.clientY - r.top) / s), r.height / s);
        const b = { x: Math.min(x, drag.at.x), y: Math.min(y, drag.at.y), w: Math.abs(x - drag.at.x), h: Math.abs(y - drag.at.y) };
        Object.assign(drag.el.style, { left: `${b.x * s}px`, top: `${b.y * s}px`, width: `${b.w * s}px`, height: `${b.h * s}px` });
        drag.box = b;
        return;
      }
      if (!set.current) return;
      const c = host.getBoundingClientRect();
      const w = set.current.wordAt(e.clientX - c.left, e.clientY - c.top);
      paint("glossy-hover", w ? [{ surface: w.surface.id, start: w.start, end: w.end }] : []);
      const f = w ? null : figureHit(e.clientX, e.clientY)?.figure || null;
      if (f !== hoverFig) {
        hoverFig?.el?.classList.remove("hover");
        f?.el?.classList.add("hover");
        hoverFig = f;
      }
    };
    const leave = () => {
      paint("glossy-hover", []);
      hoverFig?.el?.classList.remove("hover");
      hoverFig = null;
    };
    const down = (e: PointerEvent) => {
      if (!e.shiftKey || !logger) return;
      const at = pageAt(e.clientX, e.clientY);
      if (!at) return;
      e.preventDefault();
      e.stopPropagation(); // no text selection, no click event
      const el = document.createElement("div");
      el.className = "boxdraw";
      at.page.div.append(el);
      drag = { at, el };
      host.setPointerCapture(e.pointerId);
    };
    const up = () => {
      if (!drag) return;
      const { at, box, el } = drag;
      drag = null;
      if (!box || box.w < 4 || box.h < 4) {
        el.remove();
        return;
      }
      el.classList.add("done");
      const r = [box.x, box.y, box.w, box.h].map((v) => +v.toFixed(1));
      const fig = figureAt(at.page.figures, box.x + box.w / 2, box.y + box.h / 2)?.figure || null;
      logger?.log("box", { item: `p${at.page.n}/box:${r.join(",")}`, page: at.page.n, rect: r, figure: fig?.id || null });
      setTimeout(() => el.remove(), 5000);
    };
    const dbl = (e: MouseEvent) => {
      const at = pageAt(e.clientX, e.clientY);
      if (at) handlers.current.onJump(at.page.n, at.x, at.y);
    };
    host.addEventListener("pointermove", move);
    host.addEventListener("pointerleave", leave);
    host.addEventListener("pointerdown", down, true);
    host.addEventListener("pointerup", up);
    host.addEventListener("dblclick", dbl);
    return () => {
      host.removeEventListener("pointermove", move);
      host.removeEventListener("pointerleave", leave);
      host.removeEventListener("pointerdown", down, true);
      host.removeEventListener("pointerup", up);
      host.removeEventListener("dblclick", dbl);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [logger, loaded]);

  // Margin dots for the open items: read the paper, click a dot to take up that item.
  const onMarkerRef = useRef(onMarker);
  onMarkerRef.current = onMarker;
  useEffect(() => {
    if (!loaded || !markers?.length) return;
    const els: HTMLDivElement[] = [];
    for (const m of markers) {
      const p = pages.current.get(m.page);
      if (!p) continue;
      const el = document.createElement("div");
      el.className = `pdf-marker ${m.kind}${m.current ? " current" : ""}`;
      el.title = m.title;
      el.style.top = `${m.y * scale.current - 5}px`;
      el.addEventListener("pointerdown", (e) => e.stopPropagation());
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        onMarkerRef.current?.(m.id);
      });
      p.div.append(el);
      els.push(el);
    }
    return () => els.forEach((e) => e.remove());
  }, [markers, loaded]);

  // Flash the boxes SyncTeX gives for a source line, and scroll to the first.
  useEffect(() => {
    if (!boxes.length || !loaded) return;
    const els: HTMLDivElement[] = [];
    for (const b of boxes) {
      const p = pages.current.get(b.page);
      if (!p) continue;
      const el = document.createElement("div");
      el.className = "synctex-flash";
      const s = scale.current;
      Object.assign(el.style, { left: `${b.x * s - 3}px`, top: `${b.y * s - 2}px`, width: `${b.w * s + 6}px`, height: `${b.h * s + 4}px` });
      p.div.append(el);
      els.push(el);
    }
    els[0]?.scrollIntoView({ block: "center", behavior: "smooth" });
    const t = setTimeout(() => els.forEach((e) => e.remove()), 2500);
    return () => clearTimeout(t);
  }, [boxes, loaded]);

  // ---- what the voice step needs ------------------------------------------------------
  useImperativeHandle(ref, () => ({
    source: () => source,
    selection() {
      for (const s of set.current?.surfaces.values() || []) {
        const sel = s.selection();
        if (sel) return { item: sel.item, text: sel.text, page: s.page };
      }
      return null;
    },
    markLinked(t: Target) {
      if (t.kind === "figure") (t.fig as Figure | undefined)?.el?.classList.add("linked");
      if (t.kind === "text") paint("glossy-link", [{ surface: t.surface as string, start: t.start as number, end: t.end as number }]);
    },
    targetFor(l: Link, words: { word: string }[]) {
      if (!set.current) return null;
      if (parseItem(l.item)) {
        const t = set.current.linkTarget(l, words);
        if (!t) return null;
        const surface = parseItem(l.item).surface as string;
        const surf = set.current.surfaces.get(surface);
        const box = surf.root.getBoundingClientRect(), s = scale.current;
        const rects = [...(surf.rangeFor(t.start, t.end)?.getClientRects() || [])]
          .filter((r: DOMRect) => r.width > 0)
          .map((r: DOMRect) => [(r.left - box.left) / s, (r.top - box.top) / s, r.width / s, r.height / s].map(fmt));
        if (rects.length) t.selector.push(viewrect(t.page, rects[0]));
        return { ...t, kind: "text", rects, surface, label: t.exact } as Target;
      }
      let m = /^p(\d+)\/(fig[:@][^/]+)$/.exec(l.item || "");
      if (m) {
        const page = +m[1];
        const f = pages.current.get(page)?.figures.find((x) => x.id === m![2]);
        if (!f) return null;
        const r = [f.rect.x, f.rect.y, f.rect.w, f.rect.h];
        return { kind: "figure", page, source, figure: { id: f.id, number: f.number, caption: f.caption }, rects: [r], selector: [viewrect(page, r)], label: figLabel(f), unit: "figure", fig: f };
      }
      m = /^p(\d+)\/box:([\d.]+),([\d.]+),([\d.]+),([\d.]+)$/.exec(l.item || "");
      if (m) {
        const page = +m[1];
        const r = m.slice(2).map(Number);
        const f = figureAt(pages.current.get(page)?.figures || [], r[0] + r[2] / 2, r[1] + r[3] / 2)?.figure as Figure | undefined;
        return {
          kind: "region", page, source, figure: f ? { id: f.id, number: f.number, caption: f.caption } : null,
          rects: [r], selector: [viewrect(page, r)], label: `region${f ? " of " + figLabel(f) : ""} on p${page}`, unit: "region",
        };
      }
      return null;
    },
  }));

  return <div className="pdf-pages" ref={pagesEl} />;
});

export default PdfPane;
export type { SourceHit };
