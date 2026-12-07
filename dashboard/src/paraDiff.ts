// Paragraph-level comparison, for rewrites of whole regions where a line diff
// is a wall of red and green. Paragraphs (blank-line separated) are aligned by
// a longest common subsequence on their text with whitespace normalised;
// unchanged ones collapse, and each run of changes pairs old and new
// paragraphs in order, side by side.

export type ParaRow =
  | { kind: "same"; paras: string[] }
  | { kind: "change"; old: string | null; new: string | null };

export function splitParas(t: string): string[] {
  return t
    .split(/\n[ \t]*\n/)
    .map((s) => s.replace(/^\n+|\s+$/g, ""))
    .filter((s) => s.trim());
}

const norm = (s: string) => s.replace(/\s+/g, " ").trim();

export function paraDiff(oldText: string, newText: string): ParaRow[] {
  const a = splitParas(oldText), b = splitParas(newText);
  const na = a.map(norm), nb = b.map(norm);
  const n = a.length, m = b.length;
  const L: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--) L[i][j] = na[i] === nb[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const rows: ParaRow[] = [];
  let dels: string[] = [], adds: string[] = [];
  const flush = () => {
    for (let k = 0; k < Math.max(dels.length, adds.length); k++)
      rows.push({ kind: "change", old: dels[k] ?? null, new: adds[k] ?? null });
    dels = [];
    adds = [];
  };
  const same = (p: string) => {
    flush();
    const last = rows[rows.length - 1];
    if (last && last.kind === "same") last.paras.push(p);
    else rows.push({ kind: "same", paras: [p] });
  };
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && na[i] === nb[j]) {
      same(b[j]);
      i++;
      j++;
    } else if (j < m && (i >= n || L[i][j + 1] >= L[i + 1][j])) adds.push(b[j++]);
    else dels.push(a[i++]);
  }
  flush();
  return rows;
}

export function wordCount(t: string): number {
  return t.split(/\s+/).filter(Boolean).length;
}
