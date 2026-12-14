// Markdown from a model or an outside session, made safe to show.
import DOMPurify from "dompurify";
import { marked } from "marked";

export function md(text: string): string {
  return DOMPurify.sanitize(marked.parse(text, { async: false, gfm: true }) as string);
}

export function inline(text: string): string {
  return DOMPurify.sanitize(marked.parseInline(text, { async: false }) as string);
}
