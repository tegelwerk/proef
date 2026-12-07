// Word-level comparison of a removed block and the added block that replaces it.
//
// Text is split into words, whitespace runs and single LaTeX punctuation
// characters ({ } [ ] \ $ ~ % & and sentence punctuation), so "\emph{x}" ->
// "\textbf{x}" marks only the command name. A longest-common-subsequence
// alignment then labels each token same / removed / added.

export type Piece = { text: string; changed: boolean };

const W = "A-Za-z0-9\\u00C0-\\u024F\\u0370-\\u03FF\\u0400-\\u04FF";
// a word or one other character, with the whitespace that follows it
const TOKEN = new RegExp(`([${W}]+|[^\\s${W}])(\\s*)`, "g");

type Tok = { core: string; ws: string };

export function tokenize(s: string): Tok[] {
  const lead = /^\s*/.exec(s)![0];
  const toks: Tok[] = lead ? [{ core: "", ws: lead }] : [];
  for (const m of s.slice(lead.length).matchAll(TOKEN)) toks.push({ core: m[1], ws: m[2] });
  return toks;
}

// Pieces of the old text and of the new text, with changed tokens flagged.
// Alignment is on words and punctuation only (whitespace never anchors a
// match). Whitespace between two changed words joins the change, so a
// replaced phrase reads as one marked run.
export function wordDiff(oldText: string, newText: string): { old: Piece[]; new: Piece[] } {
  const a = tokenize(oldText), b = tokenize(newText);
  const n = a.length, m = b.length;
  // Very long blocks: fall back to marking everything (keeps the page fast).
  if (n * m > 4_000_000) return { old: [{ text: oldText, changed: true }], new: [{ text: newText, changed: true }] };
  const L: Uint32Array[] = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      L[i][j] = a[i].core === b[j].core ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    }
  }
  const oa: Piece[] = [], ob: Piece[] = [];
  const put = (out: Piece[], t: Tok, changed: boolean) => {
    if (t.core) out.push({ text: t.core, changed });
    if (t.ws) out.push({ text: t.ws, changed: false });
  };
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i].core === b[j].core) {
      put(oa, a[i++], false);
      put(ob, b[j++], false);
    } else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) {
      put(ob, b[j++], true);
    } else {
      put(oa, a[i++], true);
    }
  }
  return { old: merge(oa), new: merge(ob) };
}

function merge(pieces: Piece[]): Piece[] {
  // whitespace sitting between two changed pieces counts as changed
  for (let k = 1; k < pieces.length - 1; k++) {
    if (!pieces[k].changed && /^\s+$/.test(pieces[k].text) && pieces[k - 1].changed && pieces[k + 1].changed) {
      pieces[k] = { ...pieces[k], changed: true };
    }
  }
  const out: Piece[] = [];
  for (const p of pieces) {
    const last = out[out.length - 1];
    if (last && last.changed === p.changed) last.text += p.text;
    else out.push({ ...p });
  }
  return out;
}
