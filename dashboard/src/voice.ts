// Push-to-talk through a stem server (proxied at /stem): one session per
// open project. Each released clip is uploaded with the pointer events around
// it; stem transcribes it, links "this"/"these" to what was pointed at, and
// splits it into clauses. onResult gets all three.

import { ClockSync } from "@stem/clients/clock.js";
import { PushToTalk } from "@stem/clients/recorder.js";
import { Uploader, MemoryStorage } from "@stem/clients/uploader.js";
import { ResultStream } from "@stem/clients/stream.js";
import { EventLogger } from "@stem/clients/events.js";
import { mockMicrophone } from "@stem/clients/mock.js";

export type Word = { word: string; start_ms?: number; end_ms?: number };
export type Clause = { index: number; text: string; links: number[] };
export type Result = {
  utteranceId: string;
  sessionId?: string | null; // the stem session: where the audio and transcript are kept
  text: string;
  words: Word[];
  links: { word: string; word_index: number; item: string; method: string; event_type?: string | null }[];
  clauses: Clause[];
  context: Record<string, unknown>; // what the page recorded when the key went down
};

type Options = {
  token: string;
  key: string;
  project: string;
  onStart: () => void;
  onClip: (id: string) => void;
  onTranscript: (id: string, text: string) => void;
  onResult: (r: Result) => void;
  onError: (msg: string) => void;
  // called when the key goes down: snapshot selections etc.; may log events
  pressContext: () => Record<string, unknown>;
  // text to "say" instead of using the microphone (stem server started with --mock)
  mockSpeech?: () => string;
};

export class VoiceSession {
  logger: unknown = null;
  sessionId: string | null = null;
  private ptt: InstanceType<typeof PushToTalk> | null = null;
  private stream: InstanceType<typeof ResultStream> | null = null;
  private clock: InstanceType<typeof ClockSync> | null = null;
  private unbind: (() => void)[] = [];
  private contexts = new Map<string, Record<string, unknown>>();
  private transcripts = new Map<string, { text: string; words: Word[] }>();
  private pressAt = 0;
  private pending: Record<string, unknown> = {};

  constructor(private opt: Options) {}

  static base(): string {
    return `${location.origin}/stem`;
  }

  async open(): Promise<void> {
    const base = VoiceSession.base();
    const token = this.opt.token;
    const r = await fetch(`${base}/sessions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ name: `proef: ${this.opt.project}`, metadata: { app: "proef", project: this.opt.project } }),
    });
    if (!r.ok) throw new Error(`stem server: ${r.status} ${r.statusText}`);
    const session = await r.json();
    this.sessionId = session.session_id;
    const common = { baseUrl: base, sessionId: this.sessionId, token };
    this.clock = new ClockSync({ ...common, intervalMs: 60000 });
    await this.clock.measure();
    this.clock.start();
    const logger = new EventLogger({ clientId: "pointer", clock: this.clock, ...common }).start();
    this.logger = logger;
    const uploader = new Uploader({ ...common, clientId: "microphone", clock: this.clock, storage: new MemoryStorage(), minBackoffMs: 300 });
    this.stream = new ResultStream(common).connect();
    this.stream.on((m: Record<string, any>) => {
      if (m.type === "transcript") {
        const id = m.utterance.utterance_id;
        this.transcripts.set(id, { text: m.transcript.text, words: m.transcript.words || [] });
        this.opt.onTranscript(id, m.transcript.text);
      }
      if (m.type === "links") {
        const id = m.utterance_id;
        const t = this.transcripts.get(id) || { text: "", words: [] };
        const links = m.links.links || [];
        const clauses: Clause[] = m.links.clauses?.length ? m.links.clauses : [{ index: 0, text: t.text, links: links.map((_: unknown, j: number) => j) }];
        this.opt.onResult({ utteranceId: id, sessionId: this.sessionId, text: t.text, words: t.words, links, clauses, context: this.contexts.get(id) || {} });
      }
    });

    this.ptt = new PushToTalk({ key: this.opt.key, keepStream: true, blurOnPress: false });
    let mock: { stream: MediaStream; stop: () => void; script: { words: unknown[] } } | null = null;
    const press = () => {
      this.pressAt = logger.now();
      this.pending = this.opt.pressContext();
      const line = this.opt.mockSpeech?.().trim();
      if (!line) return {};
      mock = mockMicrophone(line);
      this.ptt!.stream = mock!.stream;
      return { mock_script: JSON.stringify({ text: line, words: mock!.script.words, mock: true }) };
    };
    this.ptt.on("start", () => this.opt.onStart());
    this.ptt.on("error", (e: { name?: string }) => this.opt.onError(`microphone: ${e.name || e}`));
    this.ptt.on("clip", (clip: { id: string }) => {
      if (mock) {
        const m = mock;
        setTimeout(() => m.stop(), 300);
        mock = null;
        this.ptt!.stream = null;
      }
      this.contexts.set(clip.id, this.pending);
      this.opt.onClip(clip.id);
      const t0 = this.pressAt - 1500, t1 = logger.now();
      setTimeout(() => uploader.add(clip, logger.window(t0, t1 + 600)), 650);
    });
    this.unbind.push(this.ptt.bindKey(window, press));
    this.bindButtonFn = (el: HTMLElement) => this.ptt!.bindButton(el, press);
  }

  bindButtonFn: ((el: HTMLElement) => () => void) | null = null;

  close(): void {
    this.unbind.forEach((f) => f());
    this.unbind = [];
    this.clock?.stop?.();
    (this.logger as { stop?: () => void } | null)?.stop?.();
    this.stream?.close?.();
  }
}
