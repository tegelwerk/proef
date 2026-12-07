import type { Proposal } from "./api";

// "4.1k tokens in (3.2k from cache), 120 out"
export function usageText(p: Proposal): string {
  const u = p.usage;
  if (!u || !u.prompt_tokens) return "";
  const k = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
  const cached = u.cached_tokens ? ` (${k(u.cached_tokens)} from cache)` : u.cache_write_tokens ? ` (${k(u.cache_write_tokens)} cached for next time)` : "";
  return `${k(u.prompt_tokens)} tokens in${cached}, ${k(u.completion_tokens || 0)} out`;
}
