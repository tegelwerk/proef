// Calls to the editor's control API (proxied at /api by Vite).

export type FileEntry = { path: string; kind: "text" | "figure" | "other"; size: number; main: boolean };
export type Commit = { id: string; time: string; message: string; undoable?: boolean };
export type VersionView = { id: string; message: string; files: { path: string; added: string; removed: string }[]; diff: string; undoable: boolean };
export type ProjectInfo = { name: string; alias?: string; main: string; files: FileEntry[]; pdf: boolean; history: Commit[] };
export type ProjectRow = { name: string; alias?: string; main: string; pdf: boolean; modified: number };
export type LogLine = {
  id?: string;
  kind?: "error" | "warning" | "box";
  file?: string | null;
  line: number | null;
  line_end?: number;
  message: string;
  context?: string;
  log?: string;
  key?: string;
  key_kind?: "citation" | "reference";
};
export type CompileResult = {
  ok: boolean;
  pdf?: boolean;
  seconds?: number;
  errors?: LogLine[];
  warnings?: LogLine[];
  log_tail?: string;
  error?: string;
  suggesting?: boolean; // a house-style check started on the sections that changed
  time?: number; // when it ran (seconds)
  stale?: boolean; // from /compile/last: a source changed after it
  changed?: string[];
  fixes_resolved?: number;
};
export type Proposal = {
  id: string;
  created: number;
  instruction: string;
  utterance: string;
  kind: string | null; // a remark's kind, or a suggestion's: repeat, follow-up, style-rule
  source?: string; // suggestions: "repeated change", "look-over"
  confidence?: "high" | "medium" | "low";
  group?: string; // suggestions that can be accepted together
  numbers?: NumberChange; // the number guard: numbers this edit adds or removes
  group_label?: string;
  rule_id?: string;
  rule_text?: string;
  problem_id?: string; // compile fixes: the problem they fix
  suggesting?: boolean; // on an accepted edit: repeats are being looked for
  model: string;
  status: "pending" | "note" | "accepted" | "rejected" | "failed" | "error";
  file?: string;
  line_start?: number;
  line_end?: number;
  span?: string;
  method?: string;
  edits?: { old: string; new: string }[];
  note?: string;
  diff?: string;
  error?: string | null;
  commit?: string | null;
  clauses?: string[]; // the parts of the remark, when it had several
  warnings?: string[]; // places not found, and what a region rewrite lost or invented
  parts?: {
    file: string;
    line_start: number;
    line_end: number;
    diff: string;
    error?: string | null;
    edits?: { old: string; new: string }[];
    region?: string;
    where?: "replace" | "start" | "end";
  }[];
  region?: string | null; // "section 2 Anatomy", "the abstract", "the marked text"
  op?: string | null; // summarize, expand, rewrite, draft, edit
  where?: "replace" | "start" | "end" | null;
  material?: string[]; // inbox items written from
  usage?: { prompt_tokens: number; completion_tokens: number; cached_tokens: number; cache_write_tokens: number } | null;
};
export type InboxItem = { id: string; n: number; name: string; title: string; origin: string; chars: number; words: number; created: number };
export type OutlineRow = { key: string; label: string; file: string; start: number; end: number; line_start: number; line_end: number; words: number };
export type SummaryState = {
  paper: string;
  paper_status: "current" | "stale" | "missing";
  sections: { label: string; summary: string; status: "current" | "stale" | "missing" }[];
  running: boolean;
  error: string | null;
  updated: number | null;
};
export type ContextConfig = Record<string, Record<string, boolean | number | string>>;
export type ContextConfigView = {
  file: string;
  exists: boolean;
  config: ContextConfig;
  defaults: ContextConfig;
  ranges: Record<string, [number, number]>;
  aliases: string[];
  problems: string[];
};
export type SweepStatus = {
  learning?: { state: "learning" | "settled" | "full" | "frozen"; learned: number; max_learned: number; quiet: number; settle_after: number };
  open_suggestions: number;
  max_open: number;
  since: number | null;
  accepted_since: number;
  changed_lines: number;
  changed_files: string[];
  running: boolean;
  last: { time: number; made: number; follow_ups: number; rules: number; note: string; error: string | null; dropped: string[] } | null;
};
export type RuleRow = { id: string; text: string; kind: "style" | "check" | "consistency"; accepted: number; dismissed: number; muted: boolean; muted_by_hand: boolean | null };
export type RulesView = {
  rules: RuleRow[];
  changed: string[];
  running: boolean;
  last: { time: number; checked: string[]; fixes: number; flags: number; dropped: string[]; error: string | null } | null;
};
export type LlmCallRow = {
  id: string;
  time: number;
  purpose: string;
  alias: string | null;
  seconds: number;
  error: string | null;
  sent_chars: number;
  reply_chars: number;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  cached_tokens: number | null;
  finish_reason: string | null;
  first_line: string;
};
export type LlmCall = {
  id: string;
  time: number;
  seconds: number;
  purpose: string;
  alias: string | null;
  served_by: string | null;
  params: Record<string, unknown>;
  sent: { role: string; content: unknown }[];
  raw: string | null;
  reasoning: string | null;
  used: string | null;
  finish_reason: string | null;
  usage: { prompt_tokens?: number; completion_tokens?: number; cached_tokens?: number } | null;
  error: string | null;
};
export type NumberSeen = { value: string; context: string };
export type NumberChange = { removed: NumberSeen[]; added: NumberSeen[]; changed: boolean; other_files?: string[] };
export type LedgerEntry = { value: string; file: string; line: number; context: string; in: string | null; label: string | null };
export type NumberLedger = {
  changed: { old: LedgerEntry; new: LedgerEntry }[];
  lost: LedgerEntry[];
  added: LedgerEntry[];
  counted: { before: number; after: number; tables_before: number };
  clean: boolean;
};

export type SuggestionState = { running: boolean; stats: Record<string, { accepted: number; dismissed: number }> };
export type PaperContextView = {
  style_file: string | null;
  style: string;
  paper: string; // map and summaries, as sent
  map: string;
  summaries: SummaryState;
  decisions: string;
  prompt_caching: boolean;
  characters: number;
};
export type Config = {
  projects: string;
  templates: string[];
  tex: Record<string, boolean>;
  llm: { mock: boolean; default: string; aliases: { alias: string; model: string }[] };
  stem: { url: string; token: string };
  trail: { uri: string; connected: boolean; written: number; waiting: number; error: string | null } | null;
};
export type ReviewRow = { id: string; ref: string; agent?: string; started?: string; changes: number; decided: number; open: number; finished: unknown; time: string };
export type DigestCommit = {
  sha: string;
  subject: string;
  message: string;
  author: string;
  time: string;
  via: "outside" | "proef";
  changes: FileChange[];
  numbers: NumberChange;
  diff: string;
};
export type DigestRow = {
  id: string;
  why: "pull" | "asked";
  before: string;
  after: string;
  created: number;
  counts: { commits: number; outside: number; files: number };
  authors: string[];
  read: { by: string; at: number } | null;
  numbers_clean: boolean | null;
  summarised: boolean;
};
export type Digest = DigestRow & {
  commits: DigestCommit[];
  files: { path: string; commits: string[]; image: boolean }[];
  numbers: NumberLedger;
  summary: { text: string; at: number; truncated: boolean } | null;
};
export type FileChange = {
  path: string;
  change: "added" | "modified" | "deleted";
  binary: boolean;
  image: boolean;
  lines: { added: number; removed: number } | null;
  generated?: boolean; // written by a script (linguist-generated)
};
export type OpenChange = { sha: string; subject: string; finding: string | null };
export type ReceiptCheck = { status: string; note?: string; line?: number; still_in_paper?: boolean };
export type Receipt = { id: string; kind: string; file?: string; line?: number; quote?: string; cite?: string; where?: string; what?: string; how?: string; result?: string; check?: ReceiptCheck };
export type Finding = { id: string; severity?: string; where?: string; quote?: string; finding?: string; suggestion?: string; status?: string; receipts?: string[] };
export type ReviewChange = {
  sha: string;
  subject: string;
  message: string;
  author: string;
  time: string;
  files: string[];
  kind: "paper" | "record";
  finding: string | null;
  author_decision: string | null;
  diff: string;
  decision: {
    decision: "taken" | "left";
    landed_as?: string;
    why?: string;
    numbers_confirmed?: NumberChange;
    with?: string; // taken as part of this later change
    already?: boolean; // nothing applied: the paper had it
    auto?: "generated"; // taken automatically at Finish
    superseded_by?: string | null;
    together_with?: string[]; // taken together with these earlier changes
    was?: string;
  } | null;
  numbers: NumberChange | null;
  changes: FileChange[]; // the files it changes (review folder left out)
  builds_on: { sha: string; files: string[] }[]; // earlier changes on the branch to the same files: this one follows them
  needs: { sha: string; subject: string; decision: "left" | null }[]; // of those, the ones the paper does not have
  in_paper: boolean; // the paper already holds what it makes
  generated: boolean; // touches only generated files: taken at Finish, without asking
  generated_files: string[];
  generated_summary: string | null;
  superseded_by: string | null; // overwritten later by this change, which the paper has
  applies: boolean;
  finding_part: { n: number; of: number } | null; // its place among the changes under one finding
};
export type ReviewView = {
  id: string;
  ref: string;
  head: string;
  base: string;
  meta: Record<string, string>;
  review: string;
  items: PassItem[];
  findings: Finding[];
  receipts: Receipt[];
  transcript: string;
  commits: ReviewChange[];
  problems: string[];
  finished: { at: number; commit: string; statement: string } | null;
  finishes: { at: number; commit: string; statement: string }[]; // earlier finishes, before a reopen
  open: OpenChange[]; // changes not yet taken or left, in branch order
  counts: { changes: number; open: number; taken: number; left: number };
  followups: string[];
  generated_pending: { sha: string; subject: string; summary: string | null }[];
  generated_files: string[];
  branch_vs_main: { path: string; not_taken: { sha: string; subject: string; decision: string | null }[] }[];
  numbers: NumberLedger | null; // every number in the LaTeX sources, the branch against where it started
  took_now?: string[]; // after "take all remaining"
  stopped?: { sha: string; subject: string; why: "numbers" | "conflict" | "error"; message: string } | null;
  skipped?: { sha: string; subject: string; why: string }[]; // a follow-up: changes that did not apply
};
export type AgentsState = { present: boolean; current: boolean; version: number | null; ours: boolean; changed?: string[]; commit?: string | null };
export type PassPreset = { key: string; label: string; prompt: string };
export type PassSummary = {
  id: string;
  created: number;
  preset: string;
  label: string;
  prompt: string;
  with_pdf: boolean;
  model: string;
  commit: string | null;
  status: "running" | "done" | "failed";
  error: string | null;
  seconds: number | null;
  chars: number;
  left_out: string[];
  pdf_bytes: number;
  items_total?: number;
  items_done?: number;
  received_chars?: number; // the answer so far, while it streams in
  late?: boolean; // the answer came after proef had given the pass up
};
export type PassItem = {
  n: number;
  text: string;
  where: string | null;
  file: string | null;
  line: number | null;
  done: boolean;
  fixes?: string[]; // proposals made from this item (Review -> Suggestions)
};
export type PassReport = PassSummary & { report: string; items: PassItem[] };
export type PassesView = {
  presets: PassPreset[];
  running: string | null;
  pdf: boolean;
  models: string[];
  timeout_s: number;
  passes: PassSummary[];
};
export type RemoteState = {
  url: string | null;
  branch?: string;
  ahead?: number | null;
  behind?: number | null;
  unsaved?: boolean;
  error?: string;
  pulled?: number;
  digest?: { id: string; counts: { commits: number; outside: number; files: number }; authors: string[] } | null;
};
export type SourceHit = { path: string; line: number; column: number };
export type PdfBox = { page: number; x: number; y: number; w: number; h: number };

let token = "";
export function setApiToken(t: string) {
  token = t;
}

async function call<T>(method: string, path: string, body?: unknown, params?: Record<string, string>): Promise<T> {
  const q = params ? "?" + new URLSearchParams(params).toString() : "";
  const r = await fetch(`/api${path}${q}`, {
    method,
    headers: {
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error((data as { detail?: string }).detail || r.statusText) as Error & { status: number };
    err.status = r.status;
    throw err;
  }
  return data as T;
}

const P = (name: string) => `/projects/${encodeURIComponent(name)}`;

export const api = {
  config: () => call<Config>("GET", "/config"),
  projects: () => call<ProjectRow[]>("GET", "/projects"),
  create: (name: string, template: string, source?: string) =>
    call<{ name: string }>("POST", "/projects", { name, template, source: source || null }),
  project: (name: string) => call<ProjectInfo>("GET", P(name)),
  read: (name: string, path: string) => call<{ text: string; version: string }>("GET", `${P(name)}/file`, undefined, { path }),
  write: (name: string, path: string, text: string, base: string | null) =>
    call<{ version: string }>("PUT", `${P(name)}/file`, { path, text, base }),
  compile: (name: string) => call<CompileResult>("POST", `${P(name)}/compile`),
  pdfUrl: (name: string, v: number) => `/api${P(name)}/pdf?v=${v}`,
  toSource: (name: string, page: number, x: number, y: number) =>
    call<SourceHit[]>("POST", `${P(name)}/synctex/edit`, { page, x, y }),
  toPdf: (name: string, path: string, line: number) => call<PdfBox[]>("POST", `${P(name)}/synctex/view`, { path, line }),
  pdfPlaces: (name: string, points: { id: string; path: string; line: number }[]) =>
    call<Record<string, PdfBox | null>>("POST", `${P(name)}/synctex/view-many`, { points }),
  annotate: (name: string, annotations: unknown[], model?: string) =>
    call<{ proposals: Proposal[] }>("POST", `${P(name)}/annotations`, { annotations, model: model || null }),
  proposals: (name: string) => call<Proposal[]>("GET", `${P(name)}/proposals`),
  context: (name: string) => call<PaperContextView>("GET", `${P(name)}/context`),
  summaries: (name: string) => call<SummaryState>("GET", `${P(name)}/summaries`),
  contextConfig: (name: string) => call<ContextConfigView>("GET", `${P(name)}/context-config`),
  saveContextConfig: (name: string, config: ContextConfig) =>
    call<{ config: ContextConfig; problems: string[] }>("PUT", `${P(name)}/context-config`, { config }),
  refreshSummaries: (name: string) => call<SummaryState>("POST", `${P(name)}/summaries/refresh`),
  accept: (name: string, id: string, confirmNumbers = false) =>
    call<Proposal>("POST", `${P(name)}/proposals/${id}/accept`, undefined, confirmNumbers ? { confirm_numbers: "true" } : undefined),
  reject: (name: string, id: string) => call<Proposal>("POST", `${P(name)}/proposals/${id}/reject`),
  acceptGroup: (name: string, g: string, confirmNumbers = false) =>
    call<{ accepted: number; left: number; commit: string | null }>(
      "POST", `${P(name)}/groups/${encodeURIComponent(g)}/accept`, undefined, confirmNumbers ? { confirm_numbers: "true" } : undefined),
  rejectGroup: (name: string, g: string) => call<{ dismissed: number }>("POST", `${P(name)}/groups/${encodeURIComponent(g)}/reject`),
  suggestions: (name: string) => call<SuggestionState>("GET", `${P(name)}/suggestions`),
  rules: (name: string) => call<RulesView>("GET", `${P(name)}/rules`),
  lastCompile: (name: string) => call<CompileResult & { none?: boolean }>("GET", `${P(name)}/compile/last`),
  llmLog: (name: string, purpose = "") =>
    call<{ calls: LlmCallRow[]; total: number; purposes: string[] }>("GET", `${P(name)}/llm-log${purpose ? `?purpose=${encodeURIComponent(purpose)}` : ""}`),
  llmCall: (name: string, id: string) => call<LlmCall>("GET", `${P(name)}/llm-log/${id}`),
  clearLlmLog: (name: string) => call<unknown>("DELETE", `${P(name)}/llm-log`),
  compileFixes: (name: string, problems: LogLine[], model?: string) =>
    call<{ proposals: Proposal[] }>("POST", `${P(name)}/compile-fixes`, { problems, model: model || null }),
  consistency: (name: string) =>
    call<{ running: boolean; last: { flags: number; plain: { flags: number; resolved: number }; dropped: string[]; error: string | null } | null }>(
      "GET",
      `${P(name)}/consistency`,
    ),
  checkConsistency: (name: string) => call<{ running: boolean }>("POST", `${P(name)}/consistency/check`),
  checkRules: (name: string, everything = false) =>
    call<{ running: boolean }>("POST", `${P(name)}/rules/check${everything ? "?everything=true" : ""}`),
  muteRule: (name: string, id: string, muted: "true" | "false" | "auto") =>
    call<RuleRow[]>("POST", `${P(name)}/rules/${encodeURIComponent(id)}/mute?muted=${muted}`),
  sweepStatus: (name: string) => call<SweepStatus>("GET", `${P(name)}/sweep`),
  learnAgain: (name: string) => call<unknown>("POST", `${P(name)}/sweep/learn-again`),
  sweep: (name: string, follow_ups = true, rules = true) => call<SweepStatus>("POST", `${P(name)}/sweep`, { follow_ups, rules }),
  history: (name: string) => call<Commit[]>("GET", `${P(name)}/history`),
  version: (name: string, id: string) => call<VersionView>("GET", `${P(name)}/versions/${id}`),
  undoVersion: (name: string, id: string) => call<{ commit: string | null; undone: string[] }>("POST", `${P(name)}/versions/${id}/undo`),
  restoreVersion: (name: string, id: string) =>
    call<{ commit: string | null; rolled_back: number; undone: string[] }>("POST", `${P(name)}/versions/${id}/restore`),
  undoProposal: (name: string, id: string) => call<{ commit: string | null; undone: string[] }>("POST", `${P(name)}/proposals/${id}/undo`),
  inbox: (name: string) => call<InboxItem[]>("GET", `${P(name)}/inbox`),
  inboxAdd: (name: string, text: string, title = "", origin = "pasted") =>
    call<InboxItem>("POST", `${P(name)}/inbox`, { text, title, origin }),
  inboxGet: (name: string, id: string) => call<InboxItem & { text: string }>("GET", `${P(name)}/inbox/${id}`),
  inboxDelete: (name: string, id: string) => call<{ deleted: string }>("DELETE", `${P(name)}/inbox/${id}`),
  outline: (name: string) => call<OutlineRow[]>("GET", `${P(name)}/outline`),
  clone: (url: string, name?: string, main?: string) =>
    call<{ name: string; main: string }>("POST", "/projects/clone", { url, name: name || null, main: main || null }),
  reviews: (name: string, fetch = false) =>
    call<{ fetch_error: string | null; reviews: ReviewRow[] }>("GET", `${P(name)}/reviews${fetch ? "?fetch=true" : ""}`),
  review: (name: string, id: string) => call<ReviewView>("GET", `${P(name)}/reviews/${encodeURIComponent(id)}`),
  takeChange: (name: string, id: string, sha: string, confirmNumbers = false, withEarlier = false) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/changes/${sha}/take`, undefined, {
      ...(confirmNumbers ? { confirm_numbers: "true" } : {}),
      ...(withEarlier ? { with_earlier: "true" } : {}),
    }),
  numbers: (name: string, old = "HEAD", neu?: string) =>
    call<NumberLedger>("GET", `${P(name)}/numbers`, undefined, { old, ...(neu ? { new: neu } : {}) }),
  leaveChange: (name: string, id: string, sha: string, why: string) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/changes/${sha}/leave`, { why }),
  undecideChange: (name: string, id: string, sha: string) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/changes/${sha}/undecide`),
  finishReview: (name: string, id: string, statement: string, leaveOpen = false) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/finish`, { statement, leave_open: leaveOpen }),
  digests: (name: string) => call<{ digests: DigestRow[]; unread: number }>("GET", `${P(name)}/digests`),
  digest: (name: string, id: string) => call<Digest>("GET", `${P(name)}/digests/${encodeURIComponent(id)}`),
  makeDigest: (name: string, since: string, to?: string) => call<Digest>("POST", `${P(name)}/digests`, { since, to: to || null }),
  readDigest: (name: string, id: string, read = true) =>
    call<Digest>("POST", `${P(name)}/digests/${encodeURIComponent(id)}/read`, undefined, { read: String(read) }),
  summariseDigest: (name: string, id: string) => call<Digest>("POST", `${P(name)}/digests/${encodeURIComponent(id)}/summary`),
  digestImage: async (name: string, id: string, sha: string, path: string, side: "before" | "after"): Promise<string | null> => {
    const q = new URLSearchParams({ sha, path, side }).toString();
    const r = await fetch(`/api${P(name)}/digests/${encodeURIComponent(id)}/image?${q}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    return r.ok ? URL.createObjectURL(await r.blob()) : null;
  },
  alreadyChange: (name: string, id: string, sha: string) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/changes/${sha}/already`),
  takeRemaining: (name: string, id: string) =>
    call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/take-remaining`),
  reopenReview: (name: string, id: string) => call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/reopen`),
  followUp: (name: string, id: string) => call<ReviewView>("POST", `${P(name)}/reviews/${encodeURIComponent(id)}/follow-up`),
  // an image a review change touches, before or after it, as an object URL (the request carries the token)
  reviewImage: async (name: string, id: string, sha: string, path: string, side: "before" | "after"): Promise<string | null> => {
    const q = new URLSearchParams({ path, side }).toString();
    const r = await fetch(`/api${P(name)}/reviews/${encodeURIComponent(id)}/changes/${sha}/image?${q}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    return r.ok ? URL.createObjectURL(await r.blob()) : null;
  },
  provenanceZip: async (name: string): Promise<Blob> => {
    const r = await fetch(`/api${P(name)}/provenance.zip`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    return r.blob();
  },
  agents: (name: string) => call<AgentsState>("GET", `${P(name)}/agents`),
  writeAgents: (name: string) => call<AgentsState>("POST", `${P(name)}/agents`),
  passes: (name: string) => call<PassesView>("GET", `${P(name)}/passes`),
  startPass: (name: string, b: { preset: string; prompt: string; with_pdf: boolean; model?: string | null }) =>
    call<PassReport>("POST", `${P(name)}/passes`, b),
  fixPassItem: (name: string, id: string, n: number) =>
    call<{ proposals: Proposal[]; pass: PassReport }>("POST", `${P(name)}/passes/${id}/items/${n}/fix`),
  cancelPass: (name: string, id: string) => call<PassReport>("POST", `${P(name)}/passes/${id}/cancel`),
  pass: (name: string, id: string) => call<PassReport>("GET", `${P(name)}/passes/${id}`),
  markPassItem: (name: string, id: string, n: number, done: boolean) =>
    call<PassReport>("PUT", `${P(name)}/passes/${id}/items/${n}`, { done }),
  deletePass: (name: string, id: string) => call<{ deleted: string }>("DELETE", `${P(name)}/passes/${id}`),
  setAlias: (name: string, alias: string) => call<{ alias: string }>("PUT", `${P(name)}/alias`, { alias }),
  remote: (name: string, fetch = false) => call<RemoteState>("GET", `${P(name)}/remote${fetch ? "?fetch=true" : ""}`),
  setRemote: (name: string, url: string) => call<RemoteState>("PUT", `${P(name)}/remote`, { url }),
  push: (name: string) => call<RemoteState>("POST", `${P(name)}/push`),
  pull: (name: string) => call<RemoteState>("POST", `${P(name)}/pull`),
  commit: (name: string, message: string) =>
    call<{ commit: string | null }>("POST", `${P(name)}/commit`, undefined, { message }),
};
